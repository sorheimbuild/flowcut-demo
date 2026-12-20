# flowcut demo

Public source for the flowcut frame-interpolation prototype. This is a
research/prototype CLI, not a finished product. It is not claimed to be better
than existing tools such as Flowframes, SVFI, or Topaz; its angle is transparent
hybrid routing, automation, and verification.

## What is here

- `flowcut.py` — Python CLI prototype with `doctor`, `probe`, `plan`, and `run`.
- `bench_log.py` — benchmark runner with resource samples and verification.
- `dual_triage_fast.py` — fast candidate triage/concat helper.
- `hybrid.py` — motion-based router experiment (low-motion blend, high-motion RIFE, mixed selection).
- `bench_groundtruth.py` — synthetic 120fps ground-truth benchmark harness.
- `research/` — research brief, ground-truth results, and homemade-vs-existing comparison.
- `compare_genshin_10s/` — comparison guide, manifest, speed/size table, and summary script.
  The MP4 samples are intentionally not included: they contain copyrighted Genshin
  footage and are large. Run the tools on your own clips to produce new comparisons.

Not included: input videos, output videos, model weights, ffmpeg binaries, RIFE
binaries, benchmark caches, and local machine paths. See `.gitignore`.

## Quick start

Requirements: Python 3.10+, ffmpeg/ffprobe, and optionally `rife-ncnn-vulkan` with
the `rife-v4.6` model. Keep the RIFE binary and its model folder together.

Check the environment:

```bash
python3 flowcut.py doctor
```

Probe and plan:

```bash
python3 flowcut.py probe input.mp4
python3 flowcut.py plan input.mp4 --fps 120 --engine rife \
  --rife-exe /path/to/rife-ncnn-vulkan.exe
```

Run a single-engine output:

```bash
python3 flowcut.py run input.mp4 --fps 120 --no-upscale \
  --engine ffmpeg --ffmpeg-mi blend --out out_blend.mp4

python3 flowcut.py run input.mp4 --fps 120 --no-upscale \
  --engine rife --rife-exe /path/to/rife-ncnn-vulkan.exe \
  --out out_rife.mp4
```

Run the hybrid router experiment:

```bash
python3 hybrid.py input.mp4 --fps 120 --out out_router.mp4 \
  --rife-exe /path/to/rife-ncnn-vulkan.exe --segment 2 --motion-agree 3
```

Run the ground-truth benchmark when you have a true 120fps reference and its
60fps decimated version:

```bash
python3 bench_groundtruth.py \
  --high60 high_60.mp4 --high120 high_120.mp4 \
  --low60 low_60.mp4 --low120 low_120.mp4 \
  --rife-exe /path/to/rife-ncnn-vulkan.exe --reps 3
```

Paths are examples. On Windows, pass RIFE paths as `C:/path/to/rife-ncnn-vulkan.exe`,
not MSYS `/c/...` paths.

## Status and limits

- The current implementation is a Python prototype; the Rust core is a separate
  spike and does not yet contain the ffmpeg/RIFE engines.
- Scene-cut detection, animation de-dup, and loop interpolation are not implemented.
- Quality claims in the research notes are based on synthetic ground truth and
  candidate metrics, not a production proof. Real-footprint and human tests are
  still needed.
- The public repo contains no secrets, credentials, model weights, or bundled
  binaries. It also does not include the Genshin or Big Buck Bunny sample videos.
## License

MIT. Copyright (c) 2026 sorheimbuild. You may use, modify, and distribute the
code, including commercially, provided you keep the copyright and permission
notice (`LICENSE`). That notice is the acknowledgment requirement. There is no
warranty; see `LICENSE` for the full text.

This applies to the original code and documentation here. Third-party tools,
models, sample media, and dependencies are not included and remain under their
own licenses.

## Documentation

- `research/frame-interpolation-hybrid.md` — architecture and accuracy research brief.
- `research/groundtruth-2s-1080p.md` — synthetic ground-truth results.
- `research/homemade-vs-existing.md` — comparison with Flowframes, SVFI, Topaz, and SVP.
- `compare_genshin_10s/00_read_me_first.txt` — plain-language guide to the comparison.
