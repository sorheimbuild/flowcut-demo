#!/usr/bin/env python3
"""Summarize the Genshin 10s comparison outputs."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TIMES = {
    "01_original_60fps.mp4": 0.0,
    "02_blend_120fps.mp4": 37.429,
    "03_mci_120fps.mp4": 472.855,
    "04_rife_120fps.mp4": 127.033,
    "05_router_mixed_120fps.mp4": 195.326,
    "06_dual_triage_120fps.mp4": 183.773,
}


def probe(path: Path) -> dict:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries", "stream=codec_type,width,height,avg_frame_rate,nb_read_frames,duration",
        "-show_entries", "format=duration,size",
        "-of", "json", str(path),
    ])
    return json.loads(out)


def main() -> int:
    rows = []
    for name, seconds in TIMES.items():
        p = ROOT / name
        if not p.exists():
            rows.append((name, "missing", seconds, None, None, None, None))
            continue
        d = probe(p)
        v = next(s for s in d["streams"] if s.get("codec_type") == "video")
        a = [s for s in d["streams"] if s.get("codec_type") == "audio"]
        rows.append((
            name, "ok", seconds, int(v.get("nb_read_frames") or 0),
            v.get("avg_frame_rate"), float(v.get("duration") or 0), len(a),
        ))

    print(f"{'file':38} {'time':>10} {'size':>10} {'frames':>7} {'fps':>6} {'dur':>7} audio")
    for name, status, seconds, frames, fps, dur, audio in rows:
        size = (ROOT / name).stat().st_size if (ROOT / name).exists() else 0
        print(f"{name:38} {seconds:9.1f}s {size/1e6:9.2f}MB "
              f"{str(frames):>7} {str(fps):>6} {dur:6.2f}s {audio}")

    interp_ok = all(
        r[1] == "ok" and r[3] == 1200 and abs(float(r[5]) - 10.0) < 0.01
        and r[6] == 1 and str(r[4]) == "120/1"
        for r in rows[1:]
    )
    original_ok = (
        rows[0][1] == "ok" and rows[0][3] == 600
        and str(rows[0][4]) == "60/1" and abs(float(rows[0][5]) - 10.0) < 0.01
        and rows[0][6] == 1
    )
    ok = interp_ok and original_ok
    print("\nOriginal control: 600 frames, 10.0s, 60fps, 1 audio:", original_ok)
    print("All 120fps outputs: 1200 frames, 10.0s, 120fps, 1 audio:", interp_ok)
    (ROOT / "09_speed_size_table.txt").write_text(
        "Genshin 10s comparison — speed/size table\n"
        "Input: 10s excerpt from 30-40s, 1920x1080 60fps, with audio.\n"
        "Times are wall-clock for one run each; MCI is the slow one.\n\n"
        + "\n".join(
            f"{name}: {seconds:.1f}s, {(ROOT/name).stat().st_size/1e6:.2f} MB"
            for name, seconds in TIMES.items()
            if (ROOT / name).exists()
        )
        + f"\n\nAll outputs 1200 frames / 10.0s / 120fps / 1 audio: {ok}\n",
        encoding="utf-8",
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
