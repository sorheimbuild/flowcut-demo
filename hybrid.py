#!/usr/bin/env python3
"""Hybrid router experiment: low-motion ffmpeg blend, high-motion RIFE.

Classifies short windows by source motion. Homogeneous clips use one engine;
mixed clips use both candidates and select per window. No scene detection,
de-duplication, or PSNR triage yet.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True)


def probe(path: str) -> dict:
    p = run([
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,"
        "r_frame_rate,nb_read_frames,duration,pix_fmt,color_space,"
        "color_transfer,color_primaries",
        "-show_entries", "format=duration,size,bit_rate",
        "-of", "json", path,
    ])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip())
    return json.loads(p.stdout)


def fps_of(s: dict) -> float:
    num, den = s.get("avg_frame_rate", "0/1").split("/")
    return float(num) / float(den) if float(den) else 0.0


def motion_values(src: str) -> dict[int, float]:
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info",
        "-i", src,
        "-vf", "tblend=all_mode=difference,signalstats,metadata=print:file=-",
        "-f", "null", "-",
    ]
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:2000])
    vals: dict[int, float] = {}
    cur = None
    for line in p.stdout.splitlines():
        m = re.search(r"frame:(\d+)", line)
        if m:
            cur = int(m.group(1))
        m = re.search(r"YAVG=([0-9.]+)", line)
        if m and cur is not None:
            vals[cur] = float(m.group(1))
    if not vals:
        raise RuntimeError("no motion samples")
    return vals


def verify(path: str, expected_fps: float, expected_frames: int | None = None) -> dict:
    d = probe(path)
    v = next(s for s in d["streams"] if s.get("codec_type") == "video")
    a = [s for s in d["streams"] if s.get("codec_type") == "audio"]
    frames = int(v.get("nb_read_frames") or 0)
    duration = float(v.get("duration") or d["format"].get("duration") or 0)
    fps = fps_of(v)
    ok = frames > 0 and abs(fps - expected_fps) < 0.1
    if expected_frames is not None:
        ok = ok and frames == expected_frames
    return {
        "ok": ok,
        "path": path,
        "frames": frames,
        "expected_frames": expected_frames,
        "duration_s": round(duration, 6),
        "fps": fps,
        "width": v.get("width"),
        "height": v.get("height"),
        "audio_streams": len(a),
        "size_bytes": int(d["format"].get("size") or 0),
    }


def segment_bounds(n: int, seg_frames: int) -> list[tuple[int, int]]:
    bounds = sorted(set(list(range(0, n + 1, seg_frames)) + [n]))
    return list(zip(bounds[:-1], bounds[1:]))


def classify(bounds: list[tuple[int, int]], motion: dict[int, float],
             threshold: float) -> list[str]:
    choices = []
    max_frame = max(motion)
    for a, b in bounds:
        vals = [motion.get(i, 0.0) for i in range(a, min(b, max_frame + 1))]
        mean = sum(vals) / len(vals) if vals else 0.0
        choices.append("high" if mean > threshold else "low")
    return choices


def run_candidate(flowcut: Path, src: str, engine: str, dest: Path,
                  fps: float, rife_exe: str, preset: str, crf: int) -> float:
    engine_arg = "ffmpeg" if engine == "blend" else engine
    cmd = [
        sys.executable, str(flowcut), "run", src,
        "--fps", str(int(round(fps))), "--no-upscale",
        "--engine", engine_arg, "--out", str(dest),
        "--preset", preset, "--crf", str(crf),
        "--overwrite",
    ]
    if engine == "rife":
        cmd += ["--rife-exe", rife_exe]
    else:
        cmd += ["--ffmpeg-mi", "blend"]
    t = time.time()
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(f"{engine} candidate failed:\n{p.stderr[-3000:]}")
    return time.time() - t


def build_mixed(rife_path: Path, blend_path: Path, out: Path,
                bounds: list[tuple[int, int]], choices: list[str],
                preset: str, crf: int) -> float:
    parts = []
    labels = []
    for i, (a, b) in enumerate(bounds):
        inp = 0 if choices[i] == "high" else 1
        parts.append(
            f"[{inp}:v]trim=start_frame={a}:end_frame={b},"
            f"setpts=PTS-STARTPTS[s{i}]"
        )
        labels.append(f"[s{i}]")
    if len(labels) == 1:
        filter_complex = ";".join(parts) + f";{labels[0]}null[vout]"
    else:
        filter_complex = ";".join(parts) + ";" + "".join(labels) + (
            f"concat=n={len(labels)}:v=1:a=0[vout]"
        )
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(rife_path), "-i", str(blend_path),
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-c:a", "copy",
        "-movflags", "+faststart", str(out),
    ]
    t = time.time()
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(f"mixed concat failed:\n{p.stderr[-4000:]}")
    return time.time() - t


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--fps", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rife-exe", required=True)
    ap.add_argument("--segment", type=float, default=2.0)
    ap.add_argument("--motion-agree", type=float, default=3.0)
    ap.add_argument("--mode", choices=["auto", "rife", "blend", "mixed"], default="auto")
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--keep-candidates", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    src_info = probe(args.input)
    src_v = next(s for s in src_info["streams"] if s.get("codec_type") == "video")
    src_fps = fps_of(src_v)
    src_duration = float(src_v.get("duration") or src_info["format"].get("duration") or 0)
    src_frames = int(src_v.get("nb_read_frames") or 0)
    if src_frames <= 0:
        src_frames = int(round(src_duration * src_fps))
    motion = motion_values(args.input)
    flowcut = Path(__file__).with_name("flowcut.py")

    seg_frames_src = max(1, int(round(args.segment * src_fps)))
    bounds_src = segment_bounds(src_frames, seg_frames_src)
    choices = classify(bounds_src, motion, args.motion_agree)
    mode = args.mode
    if mode == "auto":
        low_frac = choices.count("low") / max(1, len(choices))
        if low_frac > 0.5:
            mode = "blend"
        elif low_frac < 0.5:
            mode = "rife"
        else:
            mode = "mixed"

    print(json.dumps({
        "mode": mode,
        "source_fps": src_fps,
        "source_frames": src_frames,
        "segments": len(choices),
        "choices": choices,
        "motion_agree": args.motion_agree,
    }, indent=2), flush=True)

    with tempfile.TemporaryDirectory(prefix="flowcut_hybrid_") as td:
        td = Path(td)
        rife_path = td / "rife.mp4"
        blend_path = td / "blend.mp4"
        final_path = Path(args.out)
        candidate_times: dict[str, float] = {}

        if mode == "rife":
            candidate_times["rife"] = run_candidate(
                flowcut, args.input, "rife", rife_path, args.fps,
                args.rife_exe, args.preset, args.crf,
            )
            chosen = rife_path
        elif mode == "blend":
            candidate_times["blend"] = run_candidate(
                flowcut, args.input, "blend", blend_path, args.fps,
                args.rife_exe, args.preset, args.crf,
            )
            chosen = blend_path
        else:
            pr = subprocess.Popen(
                [sys.executable, str(flowcut), "run", args.input,
                 "--fps", str(int(round(args.fps))), "--no-upscale", "--engine", "rife",
                 "--out", str(rife_path), "--preset", args.preset,
                 "--crf", str(args.crf), "--overwrite",
                 "--rife-exe", args.rife_exe],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            pb = subprocess.Popen(
                [sys.executable, str(flowcut), "run", args.input,
                 "--fps", str(int(round(args.fps))), "--no-upscale", "--engine", "ffmpeg",
                 "--ffmpeg-mi", "blend", "--out", str(blend_path),
                 "--preset", args.preset, "--crf", str(args.crf),
                 "--overwrite"],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            t_par = time.time()
            out_r, err_r = pr.communicate()
            out_b, err_b = pb.communicate()
            if pr.returncode != 0:
                raise RuntimeError(f"RIFE candidate failed:\n{err_r[-3000:]}")
            if pb.returncode != 0:
                raise RuntimeError(f"blend candidate failed:\n{err_b[-3000:]}")
            candidate_times["parallel"] = round(time.time() - t_par, 3)

            out_frames = int(round(src_duration * args.fps))
            seg_frames_out = max(1, int(round(args.segment * args.fps)))
            bounds_out = segment_bounds(out_frames, seg_frames_out)
            if len(choices) != len(bounds_out):
                # Map choices by output time if the last segment differs.
                choices = [
                    choices[min(len(choices) - 1, i // max(1, len(bounds_out) - 1))]
                    for i in range(len(bounds_out) - 1)
                ]
            build_mixed(rife_path, blend_path, Path(td / "mixed.mp4"),
                        bounds_out, choices, args.preset, args.crf)
            chosen = td / "mixed.mp4"
            # Replace the temp mixed file with the requested output before cleanup.
            shutil.move(str(chosen), str(final_path))
            chosen = final_path

        if mode in ("rife", "blend"):
            shutil.move(str(chosen), str(final_path))
            chosen = final_path

        result = verify(str(chosen), args.fps)
        result["mode"] = mode
        result["candidate_times_s"] = candidate_times
        result["total_seconds"] = round(time.time() - t0, 3)
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
