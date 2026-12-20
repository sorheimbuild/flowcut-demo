#!/usr/bin/env python3
"""Dual-engine frame triage prototype.

Assumes two candidate videos already share the same target resolution, fps,
frame count, and duration (e.g. ffmpeg minterpolate vs RIFE). It splits the
timeline into segments, compares the candidates, selects one candidate per
segment, and writes a single output. It does not know which frame is "true";
the policy is a triage heuristic, not ground truth.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(map(str, cmd))}\n{p.stderr[-4000:]}")
    return p


def probe(path):
    cmd = [
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_frames,duration",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ]
    p = run(cmd)
    d = json.loads(p.stdout)
    v = d["streams"][0]
    num, den = v["avg_frame_rate"].split("/")
    fps = float(num) / float(den)
    return {
        "path": str(path),
        "width": int(v["width"]),
        "height": int(v["height"]),
        "fps": fps,
        "frames": int(v["nb_read_frames"]),
        "video_duration": float(v["duration"]),
        "format_duration": float(d["format"]["duration"]),
        "color_space": v.get("color_space"),
        "color_transfer": v.get("color_transfer"),
        "color_primaries": v.get("color_primaries"),
    }


def extract(video, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("*.png"):
        old.unlink()
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(video),
           "-fps_mode", "passthrough", str(outdir / "%08d.png")]
    run(cmd)
    frames = sorted(outdir.glob("*.png"))
    if not frames:
        raise RuntimeError(f"no frames extracted from {video}")
    return frames


def load(path):
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32)


def psnr(a, b):
    mse = float(np.mean((a - b) ** 2))
    if mse == 0:
        return float("inf")
    return float(10.0 * np.log10((255.0 * 255.0) / mse))


def clean_value(x):
    if isinstance(x, float) and (x == float("inf") or x == float("-inf")):
        return None
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ffmpeg", required=True, help="candidate video from ffmpeg minterpolate")
    ap.add_argument("--rife", required=True, help="candidate video from RIFE")
    ap.add_argument("--source", required=True, help="source video, used for motion/audio")
    ap.add_argument("--out", required=True, help="output video")
    ap.add_argument("--segment", type=float, default=2.0, help="segment length in seconds")
    ap.add_argument("--psnr-agree", type=float, default=35.0,
                    help="mean per-segment PSNR above which candidates count as agreeing")
    ap.add_argument("--mae-agree", type=float, default=3.0,
                    help="mean per-segment MAE below which candidates count as agreeing")
    ap.add_argument("--motion-agree", type=float, default=3.0,
                    help="mean source motion below which low-motion/agreeing segments can use ffmpeg")
    ap.add_argument("--progress", action="store_true", help="print segment progress/ETA to stderr")
    ap.add_argument("--progress-every", type=int, default=10, help="print progress every N segments")
    args = ap.parse_args()

    ff = probe(args.ffmpeg)
    rf = probe(args.rife)
    src = probe(args.source)

    if (ff["width"], ff["height"], ff["fps"], ff["frames"]) != (rf["width"], rf["height"], rf["fps"], rf["frames"]):
        raise RuntimeError(f"candidate mismatch: ffmpeg={ff} rife={rf}")
    if abs(ff["video_duration"] - rf["video_duration"]) > 0.1:
        raise RuntimeError(f"candidate duration mismatch: {ff['video_duration']} vs {rf['video_duration']}")

    n = ff["frames"]
    fps = ff["fps"]
    with tempfile.TemporaryDirectory(prefix="dual_triage_") as td:
        td = Path(td)
        ffdir = td / "ffmpeg"
        rfdir = td / "rife"
        src_frames = extract(args.source, td / "source")
        ff_frames = extract(args.ffmpeg, ffdir)
        rf_frames = extract(args.rife, rfdir)

        if len(ff_frames) != n or len(rf_frames) != n:
            raise RuntimeError(f"frame extraction mismatch: ffmpeg={len(ff_frames)} rife={len(rf_frames)} expected={n}")

        # Source motion per target frame: mean abs difference between consecutive
        # source frames, sampled at the source time of each target frame.
        src_info = probe(args.source)
        src_fps = src_info["fps"]
        src_diffs = []
        prev = None
        for p in src_frames:
            a = load(p)
            if prev is not None:
                src_diffs.append(float(np.mean(np.abs(a - prev))))
            prev = a
        if not src_diffs:
            src_diffs = [0.0]

        psnr_vals = []
        mae_vals = []
        motion_vals = []
        for i in range(n):
            t = i / fps
            j = int(t * src_fps)
            j = max(0, min(j, len(src_diffs) - 1))
            motion_vals.append(src_diffs[j])

            a = load(ff_frames[i])
            b = load(rf_frames[i])
            psnr_vals.append(psnr(a, b))
            mae_vals.append(float(np.mean(np.abs(a - b))))

        seg_frames = max(1, int(round(args.segment * fps)))
        bounds = list(range(0, n, seg_frames)) + [n]
        total_segments = len(bounds) - 1
        every = max(1, args.progress_every)
        t0 = time.time()
        segments = []
        selected_counts = {"ffmpeg": 0, "rife": 0}
        selected_frames_dir = td / "selected"
        selected_frames_dir.mkdir()

        out_idx = 1
        for s in range(total_segments):
            a, b = bounds[s], bounds[s + 1]
            mp = float(np.mean(psnr_vals[a:b]))
            mm = float(np.mean(mae_vals[a:b]))
            mo = float(np.mean(motion_vals[a:b]))
            agree = (mp >= args.psnr_agree) and (mm <= args.mae_agree) and (mo <= args.motion_agree)
            choice = "ffmpeg" if agree else "rife"
            selected_counts[choice] += (b - a)
            reason = "candidates agree and motion is low" if agree else "candidates disagree or motion is high; use RIFE"
            if args.progress and (s % every == 0 or s == total_segments - 1):
                completed = b
                elapsed = time.time() - t0
                eta = (elapsed / completed * (n - completed)) if completed else 0.0
                print(f"[{datetime.now().strftime('%H:%M:%S')}] segment {s + 1}/{total_segments} "
                      f"frames {a}-{b} elapsed={elapsed:.1f}s eta_remaining={eta:.1f}s choice={choice}",
                      file=sys.stderr, flush=True)
            segments.append({
                "index": s,
                "start_frame": a,
                "end_frame": b,
                "start_time": round(a / fps, 6),
                "end_time": round(b / fps, 6),
                "mean_psnr": clean_value(mp),
                "mean_mae": round(mm, 4),
                "mean_motion": round(mo, 4),
                "choice": choice,
                "reason": reason,
            })

            chosen_frames = ff_frames if choice == "ffmpeg" else rf_frames
            for i in range(a, b):
                shutil.copyfile(chosen_frames[i], selected_frames_dir / f"{out_idx:08d}.png")
                out_idx += 1

        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        color_tags = []
        cv = src
        if (cv.get("color_space") in ("bt709", "bt470bg", "smpte170m") and
                cv.get("color_primaries") in ("bt709", "bt470bg", "smpte170m") and
                cv.get("color_transfer") in ("bt709", "bt470bg", "smpte170m")):
            color_tags = ["-colorspace", cv["color_space"],
                          "-color_primaries", cv["color_primaries"],
                          "-color_trc", cv["color_transfer"]]
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-framerate", str(fps), "-i", str(selected_frames_dir / "%08d.png"),
            "-i", str(args.source),
            "-map", "0:v:0", "-map", "1:a?",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            *color_tags,
            "-c:a", "copy", "-movflags", "+faststart",
            str(out),
        ]
        run(cmd)

        out_info = probe(out)
        checks = {
            "frame_count": out_info["frames"] == n,
            "video_duration": abs(out_info["video_duration"] - src["video_duration"]) <= max(0.1, src["video_duration"] * 0.01),
            "resolution": (out_info["width"], out_info["height"]) == (ff["width"], ff["height"]),
            "fps": abs(out_info["fps"] - fps) < 1e-6,
        }
        report = {
            "ok": all(checks.values()),
            "checks": checks,
            "inputs": {"ffmpeg": ff, "rife": rf, "source": src},
            "policy": {
                "segment_seconds": args.segment,
                "psnr_agree": args.psnr_agree,
                "mae_agree": args.mae_agree,
                "motion_agree": args.motion_agree,
                "rule": "ffmpeg only when candidates agree and motion is low; otherwise RIFE",
            },
            "segments": segments,
            "selected_frames": selected_counts,
            "output": out_info,
        }
        print(json.dumps(report, indent=2))
        if not all(checks.values()):
            raise RuntimeError(f"verification failed: {checks}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
