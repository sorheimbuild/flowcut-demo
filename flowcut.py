#!/usr/bin/env python3
"""flowcut - prototype CLI for frame interpolation + upscaling.

This is the planned core from the design discussion, implemented in Python so
it can be run immediately. The production target is Rust, but the plan/verify
contract is the same.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True)


def need_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"missing required tool: {name}")
    return path


def parse_fps(value: str) -> float:
    if not value:
        return 0.0
    if "/" in value:
        num, den = value.split("/", 1)
        try:
            den_f = float(den)
            return float(num) / den_f if den_f else 0.0
        except ValueError:
            return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def probe(path: Path) -> dict:
    ffprobe = need_tool("ffprobe")
    p = run([ffprobe, "-v", "error", "-count_frames", "-show_format", "-show_streams", "-of", "json", str(path)])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "ffprobe failed")
    data = json.loads(p.stdout)
    videos = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    audios = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not videos:
        raise RuntimeError(f"no video stream in {path}")
    v = videos[0]
    dur = float(data.get("format", {}).get("duration") or 0.0)
    fps = parse_fps(v.get("avg_frame_rate") or v.get("r_frame_rate"))
    return {
        "file": str(path),
        "duration": round(dur, 3),
        "size_bytes": int(data.get("format", {}).get("size") or 0),
        "bit_rate": int(data.get("format", {}).get("bit_rate") or 0),
        "video": {
            "codec": v.get("codec_name"),
            "width": int(v.get("width") or 0),
            "height": int(v.get("height") or 0),
            "duration": float(v.get("duration") or dur),
            "frames": int(v.get("nb_read_frames") or v.get("nb_frames") or 0),
            "pix_fmt": v.get("pix_fmt"),
            "fps": round(fps, 3),
            "r_frame_rate": v.get("r_frame_rate"),
            "avg_frame_rate": v.get("avg_frame_rate"),
            "field_order": v.get("field_order"),
            "color_space": v.get("color_space"),
            "color_transfer": v.get("color_transfer"),
            "color_primaries": v.get("color_primaries"),
        },
        "audio_streams": len(audios),
        "audio_codec": audios[0].get("codec_name") if audios else None,
        "audio_duration": float(audios[0].get("duration") or dur) if audios else None,
    }


def build_plan(src: Path, target_fps: int, width: int | None, height: int | None,
               do_interp: bool, do_upscale: bool, engine: str = "auto",
               rife_exe: str | None = None, rife_model: str = "rife-v4.6",
               rife_cpu: bool = False, ffmpeg_mi: str = "mci") -> dict:
    info = probe(src)
    v = info["video"]
    video_dur = v["duration"]
    warnings: list[str] = []

    use_interp = bool(do_interp and v["fps"] < target_fps - 0.01)
    if do_interp and not use_interp:
        warnings.append(f"source is {v['fps']:.3f} fps; interpolation skipped (target {target_fps})")

    use_upscale = bool(do_upscale and width and height and
                       (v["width"] < width or v["height"] < height))
    if do_upscale and not use_upscale:
        warnings.append(f"source is {v['width']}x{v['height']}; upscale skipped (target {width}x{height})")

    rife_path = rife_exe or shutil.which("rife-ncnn-vulkan") or shutil.which("rife-ncnn-vulkan.exe")
    if engine == "rife" and use_interp and not rife_path:
        raise RuntimeError("engine=rife but rife-ncnn-vulkan was not found; use --rife-exe or --engine ffmpeg")
    if engine == "ffmpeg":
        use_rife = False
    elif engine == "rife":
        use_rife = use_interp
    else:  # auto
        use_rife = bool(use_interp and rife_path and not rife_cpu)
    if use_interp and not use_rife:
        warnings.append("RIFE not available (or disabled); using classical ffmpeg minterpolate")
    if use_rife and rife_cpu:
        warnings.append("RIFE on CPU is correct but much slower; this is a batch/overnight path, not real-time")
    if use_rife and v.get("color_transfer") not in (None, "bt709", "unknown"):
        warnings.append("RIFE path assumes SDR/bt709; HDR color handling is not verified here")

    filters = []
    if use_interp and not use_rife:
        filters.append("minterpolate=fps={}:mi_mode={}:mc_mode=obmc:me_mode=bilat".format(target_fps, ffmpeg_mi))
        filters.append("tpad=stop_mode=clone:stop_duration=0.2")
        filters.append("fps={}".format(target_fps))
        filters.append("trim=duration={:.6f}".format(video_dur))
        filters.append("setpts=PTS-STARTPTS")
    if use_upscale:
        filters.append(f"scale={width}:{height}:flags=lanczos")
    filters.append("format=yuv420p")
    filter_chain = ",".join(filters) if filters else "null"

    if v.get("field_order") not in (None, "progressive", "unknown", "unknown"):
        warnings.append(f"source field_order is {v.get('field_order')}; interlaced source may ghost")
    if v.get("color_transfer") not in (None, "bt709", "unknown"):
        warnings.append(f"source color_transfer is {v.get('color_transfer')}; HDR/color handling not verified here")
    if v.get("r_frame_rate") != v.get("avg_frame_rate"):
        warnings.append("source is variable frame rate; timing/audio sync needs verification")

    out_frames = int(math.ceil(video_dur * target_fps)) if use_interp else int(math.ceil(video_dur * v["fps"]))
    plan = {
        "source": info,
        "target_fps": target_fps,
        "target_width": width,
        "target_height": height,
        "interpolate": use_interp,
        "upscale": use_upscale,
        "output_fps": target_fps if use_interp else v["fps"],
        "engine": "rife" if use_rife else "ffmpeg",
        "filter_chain": filter_chain,
        "output_frames_est": out_frames,
        "audio_streams": info["audio_streams"],
        "warnings": warnings,
    }
    if use_rife:
        plan["rife"] = {
            "exe": rife_path,
            "model": rife_model,
            "gpu": not rife_cpu,
            "target_frames": out_frames,
            "frame_mode": "extract PNGs -> RIFE -> encode PNGs",
            "note": "RIFE makes interpolated frames; ffmpeg handles upscale/encode/mux and verification.",
        }
    return plan


def default_output(src: Path, plan: dict) -> Path:
    bits = [src.stem]
    bits.append(f"{plan['output_fps']:g}fps")
    if plan["upscale"]:
        bits.append(f"{plan['target_width']}x{plan['target_height']}")
    return src.with_name("_".join(bits) + ".mp4")


def verify_output(src: Path, out: Path, plan: dict) -> dict:
    src_info = probe(src)
    out_info = probe(out)
    checks = {}
    checks["duration"] = abs(out_info["duration"] - src_info["duration"]) <= max(0.2, src_info["duration"] * 0.01)
    checks["video_duration"] = abs(out_info["video"]["duration"] - src_info["video"]["duration"]) <= max(0.2, src_info["video"]["duration"] * 0.01)
    checks["frames"] = abs(out_info["video"]["frames"] - plan["output_frames_est"]) <= 2
    checks["audio_stream_count"] = out_info["audio_streams"] == src_info["audio_streams"]
    if src_info["audio_streams"]:
        checks["audio_duration"] = (out_info.get("audio_duration") is not None and
                                   abs(out_info["audio_duration"] - src_info["audio_duration"]) <= max(0.2, src_info["audio_duration"] * 0.01))
    else:
        checks["audio_duration"] = out_info["audio_streams"] == 0
    if plan["interpolate"]:
        checks["fps"] = abs(out_info["video"]["fps"] - plan["target_fps"]) <= 1.0
    else:
        checks["fps"] = abs(out_info["video"]["fps"] - src_info["video"]["fps"]) <= 1.0
    if plan["upscale"]:
        checks["resolution"] = (out_info["video"]["width"], out_info["video"]["height"]) == (plan["target_width"], plan["target_height"])
    else:
        checks["resolution"] = (out_info["video"]["width"], out_info["video"]["height"]) == (src_info["video"]["width"], src_info["video"]["height"])
    return {"source": src_info, "output": out_info, "checks": checks, "ok": all(checks.values())}


def run_rife(src: Path, out: Path, plan: dict, args: argparse.Namespace) -> None:
    rife = plan["rife"]["exe"]
    v = plan["source"]["video"]
    with tempfile.TemporaryDirectory(prefix=f".{out.stem}-rife-", dir=out.parent) as td:
        td = Path(td)
        frames_in = td / "in"
        frames_out = td / "out"
        frames_in.mkdir()
        frames_out.mkdir()

        p = run([need_tool("ffmpeg"), "-y", "-v", "error", "-i", str(src),
                 "-map", "0:v:0", "-vf", f"fps={v['fps']:.6f}",
                 "-frames:v", str(plan["source"]["video"]["frames"]),
                 str(frames_in / "%08d.png")])
        if p.returncode != 0:
            raise RuntimeError(f"frame extraction failed: {p.stderr.strip()}")
        extracted = len(list(frames_in.glob("*.png")))
        if extracted != plan["source"]["video"]["frames"]:
            raise RuntimeError(f"frame extraction mismatch: got {extracted}, expected {plan['source']['video']['frames']}")

        cmd = [rife, "-i", str(frames_in) + "/", "-o", str(frames_out) + "/",
               "-m", plan["rife"]["model"], "-n", str(plan["output_frames_est"]),
               "-j", "2:4:4" if not plan["rife"]["gpu"] else "1:2:2"]
        if plan["rife"]["gpu"]:
            cmd += ["-g", "0"]
        else:
            cmd += ["-g", "-1"]
        p = run(cmd)
        if p.returncode != 0:
            raise RuntimeError(f"RIFE failed: {p.stderr.strip() or p.stdout.strip()}")
        outputs = sorted(frames_out.glob("*.png"))
        if len(outputs) != plan["output_frames_est"]:
            raise RuntimeError(f"RIFE frame count mismatch: got {len(outputs)}, expected {plan['output_frames_est']}")

        vf = f"scale={plan['target_width']}:{plan['target_height']}:flags=lanczos,format=yuv420p" if plan["upscale"] else "format=yuv420p"
        cv = plan["source"]["video"]
        cs = cv.get("color_space") if cv.get("color_space") in ("bt709", "bt470bg", "smpte170m") else None
        cp = cv.get("color_primaries") if cv.get("color_primaries") in ("bt709", "bt470bg", "smpte170m") else None
        ct = cv.get("color_transfer") if cv.get("color_transfer") in ("bt709", "bt470bg", "smpte170m") else None
        if cs and cp and ct:
            vf += f",setparams=colorspace={cs}:color_primaries={cp}:color_trc={ct}"
        cmd = [need_tool("ffmpeg"), "-y", "-v", "error",
               "-framerate", str(plan["target_fps"]), "-i", str(frames_out / "%08d.png"),
               "-i", str(src),
               "-map", "0:v:0", "-map", "1:a?",
               "-vf", vf,
               "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
               "-c:a", "copy", "-movflags", "+faststart"]
        p = run(cmd + [str(out)])
        if p.returncode != 0:
            raise RuntimeError(f"encode failed: {p.stderr.strip()}")


def run_ffmpeg(src: Path, out: Path, plan: dict, args: argparse.Namespace) -> None:
    cmd = [need_tool("ffmpeg"), "-y", "-v", "error", "-i", str(src),
           "-filter_complex", f"[0:v:0]{plan['filter_chain']}[v]", "-map", "[v]"]
    if plan["audio_streams"]:
        cmd += ["-map", "0:a?", "-c:a", "copy"]
    cmd += ["-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
            "-movflags", "+faststart"]
    p = run(cmd + [str(out)])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "ffmpeg failed")


def cmd_dual(args: argparse.Namespace) -> int:
    try:
        src = Path(args.file)
        started = time.time()
        def progress(message: str) -> None:
            if getattr(args, "progress", False):
                print(f"[{datetime.now().strftime('%H:%M:%S')}] {message} elapsed={time.time() - started:.1f}s",
                      file=sys.stderr, flush=True)
        ffplan = build_plan(src, args.fps, args.width, args.height, not args.no_interp, not args.no_upscale,
                            engine="ffmpeg", rife_exe=args.rife_exe, rife_model=args.rife_model,
                            rife_cpu=args.rife_cpu, ffmpeg_mi=getattr(args, "ffmpeg_mi", "mci"))
        rfplan = build_plan(src, args.fps, args.width, args.height, not args.no_interp, not args.no_upscale,
                            engine="rife", rife_exe=args.rife_exe, rife_model=args.rife_model,
                            rife_cpu=args.rife_cpu, ffmpeg_mi=getattr(args, "ffmpeg_mi", "mci"))
        if not rfplan["interpolate"]:
            raise RuntimeError("source is already at or above target fps; dual interpolation has nothing to do")
        progress(f"plan: ffmpeg={ffplan['engine']} rife={rfplan['engine']} target={args.fps}fps frames={ffplan['output_frames_est']}")
        if args.dry_run:
            print(json.dumps({"ffmpeg_plan": ffplan, "rife_plan": rfplan,
                              "note": "would run both candidates, then segment-triage and verify"},
                             indent=2))
            return 0

        out = Path(args.out) if args.out else default_output(src, ffplan)
        if out.exists() and not args.overwrite:
            raise RuntimeError(f"output exists: {out} (use --overwrite)")
        out.parent.mkdir(parents=True, exist_ok=True)
        triage = None
        phases = []

        def mark(name: str) -> None:
            phases.append({"step": name, "elapsed": round(time.time() - started, 2)})

        with tempfile.TemporaryDirectory(prefix=f".{out.stem}-dual-", dir=out.parent) as td:
            td = Path(td)
            cand_ff = td / "candidate_ffmpeg.mp4"
            cand_rf = td / "candidate_rife.mp4"
            final_tmp = td / "final.mp4"

            errors = {}
            times = {}

            def do_ffmpeg():
                t0 = time.time()
                try:
                    run_ffmpeg(src, cand_ff, ffplan, args)
                except Exception as e:
                    errors["ffmpeg"] = e
                finally:
                    times["ffmpeg"] = round(time.time() - t0, 2)

            def do_rife():
                t0 = time.time()
                try:
                    run_rife(src, cand_rf, rfplan, args)
                except Exception as e:
                    errors["rife"] = e
                finally:
                    times["rife"] = round(time.time() - t0, 2)

            if getattr(args, "sequential", False):
                progress("ffmpeg candidate: start (sequential)")
                do_ffmpeg()
                if "ffmpeg" in errors:
                    raise errors["ffmpeg"]
                progress(f"ffmpeg candidate: done ({cand_ff.stat().st_size} bytes)")
                progress("RIFE candidate: start (sequential)")
                do_rife()
                if "rife" in errors:
                    if not args.fallback_ffmpeg:
                        raise errors["rife"]
                    print(f"warning: RIFE failed ({errors['rife']}); using ffmpeg-only fallback", file=sys.stderr)
                    progress("ffmpeg-only fallback: using ffmpeg candidate")
                    os.replace(cand_ff, final_tmp)
                else:
                    progress(f"RIFE candidate: done ({cand_rf.stat().st_size} bytes)")
            else:
                progress("candidates: start (parallel)")
                t1 = threading.Thread(target=do_ffmpeg)
                t2 = threading.Thread(target=do_rife)
                t1.start()
                t2.start()
                t1.join()
                t2.join()
                if "ffmpeg" in errors:
                    raise errors["ffmpeg"]
                if "rife" in errors:
                    if not args.fallback_ffmpeg:
                        raise errors["rife"]
                    print(f"warning: RIFE failed ({errors['rife']}); using ffmpeg-only fallback", file=sys.stderr)
                    progress("ffmpeg-only fallback: using ffmpeg candidate")
                    os.replace(cand_ff, final_tmp)
                else:
                    progress(f"candidates: done (parallel) ffmpeg={cand_ff.stat().st_size} rife={cand_rf.stat().st_size}")
                mark("candidates_done")

            if not final_tmp.exists():
                progress(f"triage: start (segment={args.segment}s)")
                tri = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name(
                        "dual_triage_fast.py" if getattr(args, "fast_triage", False) else "dual_triage.py")),
                     "--ffmpeg", str(cand_ff), "--rife", str(cand_rf), "--source", str(src),
                     "--out", str(final_tmp),
                     "--segment", str(args.segment),
                     "--psnr-agree", str(args.psnr_agree),
                     "--mae-agree", str(args.mae_agree),
                     "--motion-agree", str(args.motion_agree),
                     *(["--progress", "--progress-every", str(args.progress_every)] if args.progress else [])],
                    text=True, stdout=subprocess.PIPE,
                    stderr=None if args.progress else subprocess.PIPE)
                if tri.returncode != 0:
                    detail = (tri.stderr or tri.stdout or "").strip()
                    raise RuntimeError(f"dual triage failed: {detail}")
                try:
                    triage = json.loads(tri.stdout)
                except json.JSONDecodeError:
                    triage = {"raw": tri.stdout[-2000:]}
                progress(f"triage: done ({triage.get('selected_frames')})")
                mark("triage_done")

            check = verify_output(src, final_tmp, ffplan)
            if not check["ok"]:
                raise RuntimeError(f"verification failed: {json.dumps(check['checks'])}")
            mark("verify_ok")
            progress(f"verify: ok; renaming to {out}")
            os.replace(final_tmp, out)
            progress(f"done: {out} ({out.stat().st_size} bytes)")
            mark("done")

        result = {"output": str(out), "phases": phases, "candidate_times": times,
                  **verify_output(src, out, ffplan), "triage": triage}
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    tools = []
    for name in ("ffmpeg", "ffprobe", "python3"):
        path = shutil.which(name)
        tools.append({"tool": name, "path": path, "found": bool(path)})
    rife_path = shutil.which("rife-ncnn-vulkan") or shutil.which("rife-ncnn-vulkan.exe")
    tools.append({"tool": "rife-ncnn-vulkan", "path": rife_path, "found": bool(rife_path), "optional": True})
    versions = {}
    for name in ("ffmpeg", "ffprobe"):
        path = shutil.which(name)
        if path:
            p = run([path, "-version"])
            versions[name] = p.stdout.splitlines()[0] if p.stdout else p.stderr.splitlines()[0]
    print(json.dumps({"python": sys.version.split()[0], "tools": tools, "versions": versions}, indent=2))
    core_ok = all(t["found"] for t in tools if not t.get("optional"))
    return 0 if core_ok else 1


def cmd_probe(args: argparse.Namespace) -> int:
    try:
        print(json.dumps(probe(Path(args.file)), indent=2))
        return 0
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def cmd_plan(args: argparse.Namespace) -> int:
    try:
        src = Path(args.file)
        plan = build_plan(src, args.fps, args.width, args.height, not args.no_interp, not args.no_upscale,
                          engine=args.engine, rife_exe=args.rife_exe, rife_model=args.rife_model,
                          rife_cpu=args.rife_cpu, ffmpeg_mi=getattr(args, "ffmpeg_mi", "mci"))
        plan["suggested_output"] = str(default_output(src, plan))
        print(json.dumps(plan, indent=2))
        return 0
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def cmd_run(args: argparse.Namespace) -> int:
    try:
        src = Path(args.file)
        plan = build_plan(src, args.fps, args.width, args.height, not args.no_interp, not args.no_upscale,
                          engine=args.engine, rife_exe=args.rife_exe, rife_model=args.rife_model,
                          rife_cpu=args.rife_cpu, ffmpeg_mi=getattr(args, "ffmpeg_mi", "mci"))
        out = Path(args.out) if args.out else default_output(src, plan)
        if out.exists() and not args.overwrite:
            raise RuntimeError(f"output exists: {out} (use --overwrite)")

        if args.dry_run:
            if plan["engine"] == "rife":
                preview = {
                    "plan": plan,
                    "engine": "rife",
                    "rife": plan["rife"],
                    "note": "would extract PNGs, run RIFE for the target frame count, then encode/verify",
                }
            else:
                cmd = [need_tool("ffmpeg"), "-y", "-v", "error", "-i", str(src),
                       "-filter_complex", f"[0:v:0]{plan['filter_chain']}[v]", "-map", "[v]"]
                if plan["audio_streams"]:
                    cmd += ["-map", "0:a?", "-c:a", "copy"]
                cmd += ["-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
                        "-movflags", "+faststart"]
                preview = {"plan": plan, "command": cmd + [str(out)]}
            print(json.dumps(preview, indent=2))
            return 0

        out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{out.stem}-", suffix=".mp4", dir=out.parent)
        os.close(fd)
        try:
            engine = plan["engine"]
            if engine == "rife":
                try:
                    run_rife(src, Path(tmp), plan, args)
                    engine = "rife"
                except Exception as e:
                    if not args.fallback_ffmpeg:
                        raise
                    print(f"warning: RIFE failed ({e}); falling back to ffmpeg", file=sys.stderr)
                    plan = build_plan(src, args.fps, args.width, args.height, not args.no_interp, not args.no_upscale,
                                      engine="ffmpeg", rife_exe=args.rife_exe, rife_model=args.rife_model,
                                      rife_cpu=args.rife_cpu, ffmpeg_mi=getattr(args, "ffmpeg_mi", "mci"))
                    engine = "ffmpeg"
            if engine == "ffmpeg":
                run_ffmpeg(src, Path(tmp), plan, args)
            elif engine != "rife":
                raise RuntimeError("no engine available")
            check = verify_output(src, Path(tmp), plan)
            if not check["ok"]:
                raise RuntimeError(f"verification failed: {json.dumps(check['checks'])}")
            os.replace(tmp, out)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

        result = {"output": str(out), **verify_output(src, out, plan)}
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="flowcut", description="Prototype frame interpolation/upscaling CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="check tools")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("probe", help="probe a video")
    p.add_argument("file")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("plan", help="show what would be done")
    p.add_argument("file")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--no-interp", action="store_true")
    p.add_argument("--no-upscale", action="store_true")
    p.add_argument("--engine", choices=("auto", "ffmpeg", "rife"), default="auto")
    p.add_argument("--rife-exe")
    p.add_argument("--rife-model", default="rife-v4.6")
    p.add_argument("--rife-cpu", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("run", help="process a video")
    p.add_argument("file")
    p.add_argument("--out")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--no-interp", action="store_true")
    p.add_argument("--no-upscale", action="store_true")
    p.add_argument("--engine", choices=("auto", "ffmpeg", "rife"), default="auto")
    p.add_argument("--rife-exe")
    p.add_argument("--rife-model", default="rife-v4.6")
    p.add_argument("--rife-cpu", action="store_true")
    p.add_argument("--ffmpeg-mi", default="mci", help="minterpolate mi_mode for ffmpeg engine/candidate")
    p.add_argument("--crf", type=int, default=20)
    p.add_argument("--preset", default="medium")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--fallback-ffmpeg", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("dual", help="run ffmpeg + RIFE candidates, then segment-triage")
    p.add_argument("file")
    p.add_argument("--out")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--no-interp", action="store_true")
    p.add_argument("--no-upscale", action="store_true")
    p.add_argument("--rife-exe")
    p.add_argument("--rife-model", default="rife-v4.6")
    p.add_argument("--rife-cpu", action="store_true")
    p.add_argument("--ffmpeg-mi", default="mci", help="minterpolate mi_mode for the ffmpeg dual candidate")
    p.add_argument("--crf", type=int, default=20)
    p.add_argument("--preset", default="medium")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--fallback-ffmpeg", action="store_true")
    p.add_argument("--segment", type=float, default=2.0)
    p.add_argument("--psnr-agree", type=float, default=35.0)
    p.add_argument("--mae-agree", type=float, default=3.0)
    p.add_argument("--motion-agree", type=float, default=3.0)
    p.add_argument("--progress", action="store_true")
    p.add_argument("--progress-every", type=int, default=10)
    p.add_argument("--sequential", action="store_true", help="run ffmpeg and RIFE candidates one after another")
    p.add_argument("--fast-triage", action="store_true",
                   help="use ffmpeg PSNR/motion metrics + filtergraph concat instead of PNG triage")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_dual)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
