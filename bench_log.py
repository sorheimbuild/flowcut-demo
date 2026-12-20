#!/usr/bin/env python3
"""Run a flowcut job and log output bitrate/frames/time plus CPU/GPU samples."""

import argparse
import csv
import json
import math
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil


def run(cmd):
    return subprocess.run(cmd, text=True, capture_output=True)


def probe(path):
    cmd = [
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries",
        "stream=codec_name,width,height,avg_frame_rate,nb_read_frames,duration,pix_fmt,bit_rate:"
        "stream=codec_type,duration,codec_name:"
        "format=duration,size,bit_rate",
        "-of", "json", str(path),
    ]
    p = run(cmd)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "ffprobe failed")
    return json.loads(p.stdout)


def as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def gpu_sample():
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,power.draw,temperature.gpu",
             "--format=csv,noheader,nounits"],
            text=True, capture_output=True, timeout=5,
        )
        if p.returncode != 0 or not p.stdout.strip():
            return None
        parts = [x.strip() for x in p.stdout.splitlines()[0].split(",")]
        while len(parts) < 4:
            parts.append("N/A")
        return {
            "gpu_util_percent": as_float(parts[0], 0.0),
            "gpu_memory_mb": as_float(parts[1], 0.0),
            "gpu_power_w": as_float(parts[2], 0.0),
            "gpu_temp_c": as_float(parts[3], 0.0),
        }
    except Exception:
        return None


class Sampler(threading.Thread):
    def __init__(self, interval=1.0):
        super().__init__(daemon=True)
        self.interval = interval
        self.samples = []
        self.stop_event = threading.Event()

    def run(self):
        psutil.cpu_percent(None)
        while not self.stop_event.is_set():
            cpu = psutil.cpu_percent(None)
            ram = psutil.virtual_memory().percent
            row = {"t": round(time.time(), 3), "cpu_percent": cpu, "ram_percent": ram}
            row.update(gpu_sample() or {})
            self.samples.append(row)
            self.stop_event.wait(self.interval)

    def summary(self):
        def vals(key):
            return [s[key] for s in self.samples if key in s and isinstance(s[key], (int, float))]
        cpu = vals("cpu_percent")
        ram = vals("ram_percent")
        gpu = vals("gpu_util_percent")
        gmem = vals("gpu_memory_mb")
        power = vals("gpu_power_w")
        temp = vals("gpu_temp_c")
        return {
            "samples": len(self.samples),
            "cpu_percent_avg": round(sum(cpu) / len(cpu), 2) if cpu else None,
            "cpu_percent_peak": round(max(cpu), 2) if cpu else None,
            "ram_percent_avg": round(sum(ram) / len(ram), 2) if ram else None,
            "ram_percent_peak": round(max(ram), 2) if ram else None,
            "gpu_util_percent_avg": round(sum(gpu) / len(gpu), 2) if gpu else None,
            "gpu_util_percent_peak": round(max(gpu), 2) if gpu else None,
            "gpu_memory_mb_avg": round(sum(gmem) / len(gmem), 1) if gmem else None,
            "gpu_memory_mb_peak": round(max(gmem), 1) if gmem else None,
            "gpu_power_w_avg": round(sum(power) / len(power), 2) if power else None,
            "gpu_power_w_peak": round(max(power), 2) if power else None,
            "gpu_temp_c_max": round(max(temp), 1) if temp else None,
        }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--fps", type=int, required=True)
    ap.add_argument("--engine", choices=("ffmpeg", "rife", "dual"), required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rife-exe")
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--segment", type=float, default=2.0)
    ap.add_argument("--ffmpeg-mi", default="mci")
    ap.add_argument("--sequential", action="store_true", help="run dual candidates sequentially")
    ap.add_argument("--fast-triage", action="store_true", help="use fast ffmpeg-metrics/concat triage")
    ap.add_argument("--logdir", default="bench_logs")
    args = ap.parse_args()

    src = Path(args.input)
    out = Path(args.out)
    logdir = Path(args.logdir)
    run_id = time.strftime("%Y%m%d-%H%M%S") + f"_{args.engine}_{args.fps}"
    run_dir = logdir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    if args.engine == "dual":
        if not args.rife_exe:
            raise SystemExit("error: --rife-exe is required for dual")
        cmd = [
            sys.executable, str(Path(__file__).with_name("flowcut.py")),
            "dual", str(src),
            "--fps", str(args.fps),
            "--no-upscale",
            "--out", str(out),
            "--preset", args.preset,
            "--crf", str(args.crf),
            "--overwrite",
            "--rife-exe", args.rife_exe,
            "--segment", str(args.segment),
            "--ffmpeg-mi", args.ffmpeg_mi,
            *(["--sequential"] if args.sequential else []),
            *(["--fast-triage"] if args.fast_triage else []),
        ]
    else:
        cmd = [
            sys.executable, str(Path(__file__).with_name("flowcut.py")),
            "run", str(src),
            "--fps", str(args.fps),
            "--no-upscale",
            "--engine", args.engine,
            "--out", str(out),
            "--preset", args.preset,
            "--crf", str(args.crf),
            "--overwrite",
        ]
        if args.engine == "rife":
            if not args.rife_exe:
                raise SystemExit("error: --rife-exe is required for rife")
            cmd += ["--rife-exe", args.rife_exe]
        if args.engine == "ffmpeg":
            cmd += ["--ffmpeg-mi", args.ffmpeg_mi]

    source_info = probe(src)
    source_video = next(s for s in source_info["streams"] if s.get("codec_type") == "video")
    source_audio = [s for s in source_info["streams"] if s.get("codec_type") == "audio"]
    source_dur = as_float(source_video.get("duration")) or as_float(source_info["format"].get("duration"))
    source_frames = as_int(source_video.get("nb_read_frames")) or as_int(source_video.get("nb_frames"))
    source_fps = eval_fps(source_video.get("avg_frame_rate") or source_video.get("r_frame_rate"))
    source_bitrate = as_int(source_info["format"].get("bit_rate"))
    if not source_bitrate and source_dur > 0:
        source_bitrate = int(as_int(source_info["format"].get("size")) * 8 / source_dur)

    sampler = Sampler()
    sampler.start()
    t0 = time.time()
    with open(run_dir / "command.log", "w") as f:
        f.write(" ".join(cmd) + "\n")
    p = subprocess.run(cmd, text=True, capture_output=True)
    wall = time.time() - t0
    sampler.stop_event.set()
    sampler.join(timeout=5)

    (run_dir / "stdout.log").write_text(p.stdout or "")
    (run_dir / "stderr.log").write_text(p.stderr or "")

    record = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "run_id": run_id,
        "engine": args.engine,
        "target_fps": args.fps,
        "preset": args.preset,
        "crf": args.crf,
        "source": {
            "path": str(src),
            "width": as_int(source_video.get("width")),
            "height": as_int(source_video.get("height")),
            "fps": round(source_fps, 6),
            "frames": source_frames,
            "duration_s": round(source_dur, 6),
            "bitrate_bps": source_bitrate,
        },
        "command": cmd,
        "returncode": p.returncode,
        "wall_time_s": round(wall, 3),
        "samples": sampler.summary(),
        "stdout_tail": p.stdout[-4000:],
        "stderr_tail": p.stderr[-4000:],
    }

    if p.returncode == 0 and out.exists():
        out_info = probe(out)
        out_video = next(s for s in out_info["streams"] if s.get("codec_type") == "video")
        out_audio = [s for s in out_info["streams"] if s.get("codec_type") == "audio"]
        out_dur = as_float(out_video.get("duration")) or as_float(out_info["format"].get("duration"))
        out_frames = as_int(out_video.get("nb_read_frames")) or as_int(out_video.get("nb_frames"))
        out_bitrate = as_int(out_info["format"].get("bit_rate"))
        if not out_bitrate and out_dur > 0:
            out_bitrate = int(as_int(out_info["format"].get("size")) * 8 / out_dur)
        expected = math.ceil(source_dur * args.fps)
        checks = {
            "returncode_zero": p.returncode == 0,
            "frame_count": out_frames == expected,
            "video_duration": abs(out_dur - source_dur) <= max(0.2, source_dur * 0.01),
            "fps": abs(as_float(out_video.get("avg_frame_rate").split("/")[0]) / 
                      max(0.0001, as_float(out_video.get("avg_frame_rate").split("/")[1]) if "/" in (out_video.get("avg_frame_rate") or "0/1") else 1.0) - args.fps) <= 1.0,
            "audio_stream_count": len(out_audio) == len(source_audio),
        }
        record.update({
            "output": {
                "path": str(out),
                "width": as_int(out_video.get("width")),
                "height": as_int(out_video.get("height")),
                "fps": args.fps,
                "frames": out_frames,
                "expected_frames": expected,
                "duration_s": round(out_dur, 6),
                "pix_fmt": out_video.get("pix_fmt"),
                "bitrate_bps": out_bitrate,
                "size_bytes": as_int(out_info["format"].get("size")),
            },
            "checks": checks,
            "ok": all(checks.values()),
            "derived": {
                "frames_per_sec": round(out_frames / wall, 3) if wall > 0 else None,
                "real_time_factor": round(source_dur / wall, 4) if wall > 0 else None,
                "ms_per_output_frame": round(1000.0 * wall / out_frames, 3) if out_frames else None,
                "output_to_source_bitratio": round(out_bitrate / source_bitrate, 4) if source_bitrate else None,
            },
        })
    else:
        record["ok"] = False
        record["error"] = p.stderr.strip() or p.stdout.strip() or "output missing"

    (run_dir / "run.json").write_text(json.dumps(record, indent=2))
    csv_path = logdir / "benchmark_log.csv"
    fields = [
        "timestamp", "run_id", "engine", "target_fps", "preset", "crf",
        "source_width", "source_height", "source_fps", "source_frames",
        "source_duration_s", "source_bitrate_bps",
        "output_width", "output_height", "output_frames", "expected_frames",
        "output_duration_s", "output_bitrate_bps", "output_size_bytes",
        "wall_time_s", "frames_per_sec", "real_time_factor", "ms_per_output_frame",
        "cpu_percent_avg", "cpu_percent_peak", "ram_percent_avg", "ram_percent_peak",
        "gpu_util_percent_avg", "gpu_util_percent_peak", "gpu_memory_mb_avg",
        "gpu_memory_mb_peak", "gpu_power_w_avg", "gpu_power_w_peak", "gpu_temp_c_max",
        "ok", "returncode",
    ]
    row = {
        "timestamp": record["timestamp"], "run_id": run_id, "engine": args.engine,
        "target_fps": args.fps, "preset": args.preset, "crf": args.crf,
        "source_width": record["source"]["width"], "source_height": record["source"]["height"],
        "source_fps": record["source"]["fps"], "source_frames": record["source"]["frames"],
        "source_duration_s": record["source"]["duration_s"],
        "source_bitrate_bps": record["source"]["bitrate_bps"],
    }
    if "output" in record:
        o = record["output"]
        row.update({
            "output_width": o["width"], "output_height": o["height"],
            "output_frames": o["frames"], "expected_frames": o["expected_frames"],
            "output_duration_s": o["duration_s"], "output_bitrate_bps": o["bitrate_bps"],
            "output_size_bytes": o["size_bytes"],
        })
    row.update({
        "wall_time_s": record["wall_time_s"],
        "frames_per_sec": record.get("derived", {}).get("frames_per_sec"),
        "real_time_factor": record.get("derived", {}).get("real_time_factor"),
        "ms_per_output_frame": record.get("derived", {}).get("ms_per_output_frame"),
    })
    for key, value in record.get("samples", {}).items():
        if key != "samples":
            row[key] = value
    row["ok"] = record.get("ok", False)
    row["returncode"] = record.get("returncode")

    new_csv = not csv_path.exists()
    with open(csv_path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new_csv:
            writer.writeheader()
        writer.writerow(row)

    print(json.dumps(record, indent=2))
    return 0 if record.get("ok") else 1


def eval_fps(value):
    if not value:
        return 0.0
    if "/" in value:
        num, den = value.split("/", 1)
        try:
            return float(num) / float(den) if float(den) else 0.0
        except ValueError:
            return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


if __name__ == "__main__":
    raise SystemExit(main())
