#!/usr/bin/env python3
"""Ground-truth benchmark for 60->120 interpolation.

Input: a true 120fps clip and its 60fps decimated version. The 120fps clip is
the reference; the 60fps clip is what flowcut sees. This gives held-out
reference frames instead of candidate-agreement metrics.

Usage:
  python3 bench_groundtruth.py \
    --high60 bench_inputs/gt_high_60.mp4 --high120 bench_inputs/gt_high_120.mp4 \
    --low60 bench_inputs/gt_low_60.mp4 --low120 bench_inputs/gt_low_120.mp4 \
    --rife-exe C:/.../rife-ncnn-vulkan.exe --reps 3
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True)


def probe(path: str) -> dict:
    p = run([
        "ffprobe", "-v", "error", "-count_frames",
        "-select_streams", "v:0",
        "-show_entries", "stream=avg_frame_rate,nb_read_frames,duration,width,height",
        "-of", "json", path,
    ])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip())
    return json.loads(p.stdout)["streams"][0]


def fps_of(s: dict) -> float:
    num, den = s.get("avg_frame_rate", "0/1").split("/")
    return float(num) / float(den) if float(den) else 0.0


def metrics(ref: str, test: str) -> dict:
    p = run([
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "info",
        "-i", ref, "-i", test,
        "-lavfi", "[0:v][1:v]psnr=stats_file=-", "-f", "null", "-",
    ])
    if p.returncode != 0:
        raise RuntimeError(f"PSNR failed:\n{p.stderr[-2000:]}")
    m = re.search(r"average:([0-9.]+)", p.stderr)
    psnr = float(m.group(1)) if m else None
    if psnr is not None and psnr == float("inf"):
        psnr = 999.0

    p = run([
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "info",
        "-i", ref, "-i", test,
        "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-",
    ])
    if p.returncode != 0:
        raise RuntimeError(f"SSIM failed:\n{p.stderr[-2000:]}")
    m = re.search(r"All:([0-9.]+)", p.stderr)
    ssim = float(m.group(1)) if m else None
    return {"psnr": psnr, "ssim": ssim}


def run_candidate(flowcut: Path, src60: str, engine: str, out: Path,
                  rife_exe: str, preset: str, crf: int) -> float:
    engine_arg = "ffmpeg" if engine in ("blend", "mci") else engine
    cmd = [
        sys.executable, str(flowcut), "run", src60,
        "--fps", "120", "--no-upscale",
        "--engine", engine_arg, "--out", str(out),
        "--preset", preset, "--crf", str(crf),
        "--overwrite",
    ]
    if engine == "rife":
        cmd += ["--rife-exe", rife_exe]
    else:
        cmd += ["--ffmpeg-mi", "mci" if engine == "mci" else "blend"]
    t = time.time()
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(f"{engine} candidate failed:\n{p.stderr[-3000:]}")
    return time.time() - t


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--high60", required=True)
    ap.add_argument("--high120", required=True)
    ap.add_argument("--low60", required=True)
    ap.add_argument("--low120", required=True)
    ap.add_argument("--rife-exe", required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--engines", default="rife,blend",
                    help="comma-separated: rife,blend,mci")
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--out", default="bench_logs/groundtruth_results.json")
    args = ap.parse_args()

    flowcut = Path(__file__).with_name("flowcut.py")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    results = []
    clips = [("high", args.high60, args.high120), ("low", args.low60, args.low120)]

    for name, src60, ref120 in clips:
        ref_info = probe(ref120)
        expected_frames = int(float(ref_info["duration"]) * 120)
        for engine in engines:
            times = []
            for rep in range(1, args.reps + 1):
                out = Path(f"bench_outputs/gt_{name}_{engine}_r{rep}.mp4")
                t = run_candidate(
                    flowcut, src60, engine, out, args.rife_exe,
                    args.preset, args.crf,
                )
                info = probe(str(out))
                frames = int(info.get("nb_read_frames") or 0)
                fps = fps_of(info)
                if frames != expected_frames or abs(fps - 120) > 0.1:
                    raise RuntimeError(
                        f"{name} {engine} r{rep}: expected {expected_frames} frames "
                        f"@120, got {frames} @{fps}"
                    )
                m = metrics(ref120, str(out))
                times.append(t)
                results.append({
                    "clip": name, "engine": engine, "rep": rep,
                    "seconds": round(t, 3), "frames": frames, "fps": fps,
                    **m,
                })
                print(json.dumps(results[-1]), flush=True)

    summary = {}
    for name, _, _ in clips:
        summary[name] = {}
        for engine in engines:
            rows = [r for r in results if r["clip"] == name and r["engine"] == engine]
            summary[name][engine] = {
                "reps": len(rows),
                "median_seconds": round(sorted(r["seconds"] for r in rows)[len(rows) // 2], 3),
                "median_psnr": round(sorted(r["psnr"] for r in rows)[len(rows) // 2], 3),
                "median_ssim": round(sorted(r["ssim"] for r in rows)[len(rows) // 2], 6),
            }
    payload = {"results": results, "summary": summary}
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
