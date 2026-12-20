flowcut benchmark / debug comparison
===================================

Current full comparison, including the 60/120 runs and fast/parallel dual
tiers, is in COMPARISON_ALL_RUNS.md. This file keeps the original pre-60/120
spike notes and the missing-data checklist.

Scope: previous Python-spike runs only. There is no new homemade-interpolation
result yet, so this is a baseline and a comparison of what the old runs did
and did not measure.

Environment: Windows 11, GTX 1650 4GB + Intel Iris Xe, ffmpeg 8.0.1,
rife-ncnn-vulkan 20221029 with RIFE v4.6, Python prototype.

Previous runs
-------------
1) 5s 480p24 -> 60, no upscale, dual ffmpeg + RIFE, 2s segments
   output: 300 frames / 5.000s video, yuv420p, 673201 bytes
   selection: 120 ffmpeg frames + 180 RIFE frames
   checks: all true; decoded clean
   wall time: ~35.7s total
   stage: ffmpeg candidate ~13.8s, RIFE candidate ~7.9s, triage/final ~13.4s
   segment choices: RIFE, ffmpeg, RIFE (high motion -> RIFE; low-motion
   agreeing segment -> ffmpeg)

2) Same 5s dual run with --progress/--progress-every 1
   output: 300 frames / 5.000s, yuv420p, 673201 bytes
   selection: 120 ffmpeg + 180 RIFE
   checks: all true
   wall time: ~35.7s
   Comparison with run 1: identical output size and selection; the progress
   run added logs, not a different output.

3) 2s 480p24 -> 60, no upscale, dual with RIFE CPU
   output: 120 frames / 2.000s video, yuv420p, 320903 bytes
   selection: 120 RIFE frames (whole clip one segment)
   checks: all true
   wall time: ~42.6s total
   stage: ffmpeg candidate ~5.5s, RIFE CPU ~30.9s, triage/final ~6.2s

4) 2s 480p24 -> 60, no upscale, dual with invalid RIFE exe + --fallback-ffmpeg
   output: 120 frames / 2.000s video, yuv420p, 264647 bytes
   selection: ffmpeg-only fallback, no triage
   checks: all true
   Comparison with run 3: fallback is much smaller and skips RIFE/triage; it
   is not a quality comparison against the dual output.

5) 5s 480p24 -> 60 + 1080p, single engine
   ffmpeg ~18s, RIFE GPU ~14s; 300 frames / 5.000s.
6) 10s 480p24 -> 60 + 1080p, single engine
   ffmpeg ~35s, RIFE GPU ~27s; 600 frames / 10.000s.
7) 2s 480p24 -> 60, no upscale, single engine
   ffmpeg ~6s, RIFE GPU ~4s, RIFE CPU ~31s; 120 frames / 2.000s.
8) 2s 24 -> 120, no upscale, RIFE
   240 frames / 2.000s; timing not recorded.
9) 5s 25 -> 60, no upscale, RIFE
   300 frames / 5.000s; timing not recorded.
10) Rust flowcut-rs plan on the same 5s 24 -> 60 clip
    300 output frames estimated, 120 source frames; no runtime/engine yet.

What is comparable
------------------
- Frame counts and durations: all runs above were frame-exact for their
  intended target; 25->60 and 24->120 were also frame-exact. Verification
  covered video/container duration, fps, resolution, audio stream count and
  audio duration, and clean decode.
- 5s dual run 1 vs run 2: same output size, selection, and checks; only
  logging changed.
- 2s CPU dual vs 2s GPU single-engine: RIFE CPU candidate ~31s vs GPU ~4s,
  roughly 7-8x slower in this test. The dual totals are not directly
  comparable because dual runs both candidates and does a final encode.
- 2s fallback vs 2s dual: fallback skips RIFE/triage and produced a smaller
  file; that is an engine/path difference, not a quality score.
- Rust plan vs flowcut plan: both report 300 output / 120 source frames for
  the 5s 24->60 case; the Rust tool has no runtime engine yet.

What is missing for a real benchmark
-----------------------------------
- Peak RAM and VRAM, CPU/GPU utilization, disk/temp I/O, and process count.
- Per-stage timings for every run (extract, interpolate, upscale, encode,
  triage, verify), not just totals.
- Three or more runs per case with median/worst-case and variance; warm-up
  runs; fixed machine load; same encoder preset/CRF across engines.
- Quality against a real higher-fps/master reference when available. Without
  one, use candidate agreement, temporal consistency, and artifact metrics as
  heuristics, not accuracy.
- Failure-injection tests: RIFE missing/crash, disk full, corrupt input,
  long VFR/HDR sources, audio sync, and temp cleanup.
- Source-fps matrix beyond 24/25 and targets 60/120; content types beyond one
  clip (static, slow pan, fast motion, occlusion, grain/anime).

Suggested record schema
-----------------------
run_id, timestamp, hardware, tool/version, source path, source fps/duration/
resolution/frames/audio, target fps/resolution/frames, interpolation flag,
upscale flag, engine(s), preset/crf/pix_fmt/color tags, temp/disk,
stage timings, wall time, peak RSS/VRAM, output size/frames/duration/fps/
res/pix_fmt/audio, verification checks, quality metrics, failure/warning,
notes.

Debug checklist
---------------
- Frame count off: check video-stream duration vs container duration, tpad/fps
  order, trim/setpts, RIFE -n target count, and last-frame handling.
- Audio drift: compare audio stream duration separately; VFR/A/V sync needs
  its own test.
- Color/pix_fmt: check bt709 tags, yuv420p vs yuv444p, and whether the encoder
  or filter chain changed them.
- Engine selection: confirm plan engine and whether RIFE fell back; log the
  fallback reason.
- Segment seams: compare per-segment choices, motion/MAE/PSNR, and check
  boundaries at scene cuts; do not treat candidate difference as correctness.
- Reproducibility: rerun identical inputs and compare output hashes/metrics;
  note timestamps/temp paths that can make hashes differ.
