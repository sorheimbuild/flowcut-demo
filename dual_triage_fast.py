#!/usr/bin/env python3
"""Fast dual triage: ffmpeg metrics + filtergraph concat, no PNG round-trip.

Compares the two candidates with the psnr filter, estimates source motion with
tblend/signalstats, picks one candidate per segment, and assembles the result
with trim/setpts/concat. Avoids extracting and copying PNG frames.
"""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def run(cmd):
    p = subprocess.run(cmd, text=True, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(map(str, cmd))}\n{p.stderr[-4000:]}")
    return p


def probe(path):
    cmd = [
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries",
        "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_frames,duration,"
        "color_space,color_transfer,color_primaries"
        ":format=duration",
        "-of", "json", str(path),
    ]
    p = run(cmd)
    d = json.loads(p.stdout)
    v = d["streams"][0]
    num, den = v["avg_frame_rate"].split("/")
    return {
        "path": str(path),
        "width": int(v["width"]),
        "height": int(v["height"]),
        "fps": float(num) / float(den),
        "frames": int(v["nb_read_frames"]),
        "video_duration": float(v["duration"]),
        "format_duration": float(d["format"]["duration"]),
        "color_space": v.get("color_space"),
        "color_transfer": v.get("color_transfer"),
        "color_primaries": v.get("color_primaries"),
    }


def parse_psnr(text):
    vals = {}
    for line in text.splitlines():
        m = re.search(r"n:(\d+).*?psnr_avg:(inf|-?[0-9.]+)", line)
        if m:
            n = int(m.group(1))
            vals[n] = 999.0 if m.group(2) == "inf" else float(m.group(2))
    return vals


def parse_motion(text):
    vals = {}
    cur = None
    for line in text.splitlines():
        m = re.search(r"frame:(\d+)", line)
        if m:
            cur = int(m.group(1))
        m = re.search(r"YAVG=([0-9.]+)", line)
        if m and cur is not None:
            vals[cur] = float(m.group(1))
    return vals


def mean(vals):
    return sum(vals) / len(vals) if vals else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ffmpeg", required=True)
    ap.add_argument("--rife", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--segment", type=float, default=2.0)
    ap.add_argument("--psnr-agree", type=float, default=35.0)
    ap.add_argument("--motion-agree", type=float, default=3.0)
    ap.add_argument("--mae-agree", type=float, default=3.0,
                    help="accepted for CLI compatibility; fast triage uses PSNR + motion")
    ap.add_argument("--progress", action="store_true")
    ap.add_argument("--progress-every", type=int, default=10)
    args = ap.parse_args()

    t0 = time.time()
    ff = probe(args.ffmpeg)
    rf = probe(args.rife)
    src = probe(args.source)

    if (ff["width"], ff["height"], ff["fps"], ff["frames"]) != (rf["width"], rf["height"], rf["fps"], rf["frames"]):
        raise RuntimeError(f"candidate mismatch: ffmpeg={ff} rife={rf}")
    if abs(ff["video_duration"] - rf["video_duration"]) > 0.1:
        raise RuntimeError(f"candidate duration mismatch: {ff['video_duration']} vs {rf['video_duration']}")

    n = ff["frames"]
    fps = ff["fps"]
    print(f"fast triage: probing done in {time.time() - t0:.2f}s", file=sys.stderr, flush=True)

    psnr_cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-i", args.ffmpeg, "-i", args.rife,
        "-filter_complex", "[0:v][1:v]psnr=stats_file=-",
        "-f", "null", "-",
    ]
    psnr_text = run(psnr_cmd).stdout
    psnr = parse_psnr(psnr_text)
    if len(psnr) != n:
        raise RuntimeError(f"PSNR frames mismatch: got {len(psnr)} expected {n}")

    motion_cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info",
        "-i", args.source,
        "-vf", "tblend=all_mode=difference,signalstats,metadata=print:file=-",
        "-f", "null", "-",
    ]
    motion_text = run(motion_cmd).stdout
    motion = parse_motion(motion_text)
    if not motion:
        raise RuntimeError("no source motion samples")

    src_fps = src["fps"]
    motion_vals = []
    for i in range(n):
        j = min(len(motion) - 1, int((i / fps) * src_fps))
        motion_vals.append(motion.get(j, 0.0))

    seg_frames = max(1, int(round(args.segment * fps)))
    bounds = list(range(0, n, seg_frames)) + [n]
    total_segments = len(bounds) - 1
    every = max(1, args.progress_every)
    segments = []
    selected_counts = {"ffmpeg": 0, "rife": 0}
    for s in range(total_segments):
        a, b = bounds[s], bounds[s + 1]
        mp = mean([psnr.get(i, 0.0) for i in range(a, b)])
        mm = mean(motion_vals[a:b])
        agree = mp >= args.psnr_agree and mm <= args.motion_agree
        choice = "ffmpeg" if agree else "rife"
        selected_counts[choice] += (b - a)
        reason = "candidates agree and motion is low" if agree else "candidates disagree or motion is high; use RIFE"
        if args.progress and (s % every == 0 or s == total_segments - 1):
            print(f"segment {s + 1}/{total_segments} frames {a}-{b} "
                  f"psnr={mp:.2f} motion={mm:.4f} choice={choice}", file=sys.stderr, flush=True)
        segments.append({
            "index": s,
            "start_frame": a,
            "end_frame": b,
            "start_time": round(a / fps, 6),
            "end_time": round(b / fps, 6),
            "mean_psnr": mp,
            "mean_motion": round(mm, 6),
            "choice": choice,
            "reason": reason,
        })

    parts = []
    labels = []
    for s, seg in enumerate(segments):
        src_in = "[0:v]" if seg["choice"] == "ffmpeg" else "[1:v]"
        label = f"s{s}"
        parts.append(
            f"{src_in}trim=start_frame={seg['start_frame']}:end_frame={seg['end_frame']},"
            f"setpts=PTS-STARTPTS[{label}]"
        )
        labels.append(f"[{label}]")
    if len(labels) == 1:
        parts.append(f"{labels[0]}null[vout]")
    else:
        parts.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[vout]")
    filter_complex = ";".join(parts)

    color_tags = []
    if (src.get("color_space") in ("bt709", "bt470bg", "smpte170m") and
            src.get("color_primaries") in ("bt709", "bt470bg", "smpte170m") and
            src.get("color_transfer") in ("bt709", "bt470bg", "smpte170m")):
        color_tags = ["-colorspace", src["color_space"],
                      "-color_primaries", src["color_primaries"],
                      "-color_trc", src["color_transfer"]]

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", args.ffmpeg, "-i", args.rife, "-i", args.source,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "2:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        *color_tags,
        "-c:a", "copy", "-movflags", "+faststart",
        "-r", str(fps),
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
        "engine": "ffmpeg-metrics+concat",
        "inputs": {"ffmpeg": ff, "rife": rf, "source": src},
        "policy": {
            "segment_seconds": args.segment,
            "psnr_agree": args.psnr_agree,
            "motion_agree": args.motion_agree,
            "mae_agree_unused": args.mae_agree,
            "rule": "ffmpeg only when mean PSNR >= threshold and mean source motion <= threshold; otherwise RIFE",
        },
        "segments": segments,
        "selected_frames": selected_counts,
        "output": out_info,
        "elapsed_s": round(time.time() - t0, 3),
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
