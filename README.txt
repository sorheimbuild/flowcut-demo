flowcut demo
============

Source video
------------
Big Buck Bunny (2008), Blender Foundation.
Licensed CC BY 3.0. Attribution: Big Buck Bunny, Blender Foundation, CC BY 3.0.
YouTube source: https://www.youtube.com/watch?v=YE7VzlLtp-4

This demo uses the first 10 seconds: 854x480, 24 fps, H.264/AAC.

Outputs
-------
bbb_60fps_480p.mp4        ffmpeg minterpolate 24 -> 60, no upscale (600 frames)
bbb_24fps_1080p.mp4       lanczos upscale 480p -> 1080p, no interpolation (240 frames)
bbb_60fps_1080p.mp4       ffmpeg minterpolate 24 -> 60 + lanczos 1080p (600 frames)
bbb_rife_60fps_1080p.mp4  RIFE v4.6 24 -> 60 + lanczos 1080p (600 frames)

Verified:
- all outputs are 10.000 seconds
- video stream duration matches the source video stream
- frame counts are exact for the chosen modes
- audio stream count/duration match
- all outputs decode without errors

Tool
----
flowcut.py is a Python prototype of the planned CLI core. It implements:
  doctor, probe, plan, run
with a plan/verify contract: build a plan, run to a temp file, then verify duration, video duration, frame count, fps, resolution, and audio
stream count/duration before replacing the destination.

Engines:
  --engine ffmpeg   classical ffmpeg minterpolate + lanczos
  --engine rife     RIFE frames via rife-ncnn-vulkan, then ffmpeg upscale/encode/mux
  --engine auto     RIFE if --rife-exe is supplied, otherwise ffmpeg

Examples:
  python3 flowcut.py doctor
  python3 flowcut.py probe bbb.mp4
  python3 flowcut.py plan bbb.mp4 --fps 60 --width 1920 --height 1080 \
    --engine rife --rife-exe C:/path/to/rife-ncnn-vulkan.exe

  python3 flowcut.py run bbb.mp4 --fps 60 --width 1920 --height 1080 \
    --engine rife --rife-exe C:/path/to/rife-ncnn-vulkan.exe \
    --out bbb_rife_60fps_1080p.mp4

  python3 flowcut.py run bbb.mp4 --fps 60 --width 1920 --height 1080 \
    --engine rife --rife-exe C:/path/to/rife-ncnn-vulkan.exe \
    --fallback-ffmpeg --out out.mp4

Under Windows Python, pass --rife-exe as a Windows path (C:/...), not an MSYS
/c/... path. doctor only finds RIFE if it is on PATH; otherwise use --rife-exe.
Keep the rife-ncnn-vulkan.exe and its model folder together; the binary expects
its models directory.

The RIFE binary was the portable 20221029 rife-ncnn-vulkan release with the
rife-v4.6 model. That is a test spike, not a claim about the newest build/model.
Check licenses before redistributing binaries/models.

Measured on this machine (GTX 1650 4GB + Intel Iris Xe, ffmpeg 8.0.1)
-----------------------------------------------------------------------
Times include flowcut's extraction/encode/verify where applicable.

2s, 480p24 -> 60, no upscale:
  ffmpeg       6 s   120 frames
  RIFE GPU     4 s   120 frames
  RIFE CPU    31 s   120 frames

5s, 480p24 -> 60 + 1080p:
  ffmpeg      18 s   300 frames
  RIFE GPU   14 s   300 frames

10s, 480p24 -> 60 + 1080p:
  ffmpeg      35 s   600 frames
  RIFE GPU   27 s   600 frames

RIFE was faster on this GPU for these clips; CPU RIFE was much slower than
ffmpeg. That is why auto should not blindly choose RIFE on a potato. Use
--engine ffmpeg for CPU/iGPU batch, or --engine rife --rife-cpu only when a
long overnight batch is acceptable.

Hybrid design
-------------
This is not per-frame "RIFE corrects ffmpeg frames." That risks temporal seams,
popping, and false-positive correction. The working hybrid is:

  RIFE makes the interpolated frames.
  ffmpeg handles lanczos upscale, H.264 encode, audio copy, tail/CFR/color
  handling, and verification.
  If RIFE fails and --fallback-ffmpeg is set, ffmpeg minterpolate takes over.

The plan shows the engine before work. For CPU/iGPU potatoes, the safe path is
ffmpeg; RIFE CPU is a batch/overnight path, not real-time.

Limitations
-----------
- RIFE here means interpolation only. Upscaling is classical lanczos, not
  Real-ESRGAN/Real-ESRGAN-Video. A separate AI upscale engine is not wired in.
- The RIFE path assumes SDR/bt709; HDR color handling is not verified.
- Variable-frame-rate sources are normalized for frame extraction but should
  be checked for A/V sync.
- rife-ncnn-vulkan expects a directory of PNGs; this adds disk/time overhead
  versus a truly streaming inference backend.
- 2s/5s/10s clips are not a full quality benchmark. Test your own content,
  especially fast motion, occlusions, and anime.

compare_rife_2s.jpg is a 2x2 still comparison at 2 seconds:
  original 24fps 480p
  ffmpeg 60fps + 1080p
  RIFE 60fps + 1080p
  ffmpeg 24fps + 1080p (upscale only)

bench/*.json are the raw flowcut outputs from the timing runs.

Dual-engine triage prototype
----------------------------
dual_triage.py compares two already-interpolated candidates with the same
resolution/fps/frame count. It splits the timeline into segments, computes
per-frame PSNR/MAE between candidates and source motion, then chooses:
  ffmpeg only when candidates agree and motion is low
  RIFE otherwise
It writes one output and a JSON report. This is segment-level triage, not
ground-truth per-frame selection.

Test: 5s 480p24 -> 60, candidates bench5_ffmpeg.mp4 / bench5_rife.mp4:
  segment 0: RIFE (high motion)
  segment 1: ffmpeg (candidates agree, low motion)
  segment 2: RIFE (high motion)
  selected frames: 120 ffmpeg + 180 RIFE
  output: 300 frames, 5.000s, 60fps, decodes cleanly
Report: bench/dual_5s.json

Source-fps checks with flowcut/RIFE:
  25 -> 60, 5s: 300 frames, 5.000s (bbb_25to60_rife.mp4)
  24 -> 120, 2s: 240 frames, 2.000s (bbb_24to120_rife.mp4)

flowcut dual command
-------------------
  python3 flowcut.py dual bbb_5s.mp4 --fps 60 --no-upscale \
    --rife-exe C:/path/to/rife-ncnn-vulkan.exe \
    --out dual_flowcut_5s.mp4 --segment 2.0 --overwrite

It builds ffmpeg and RIFE candidates at the same target fps/resolution, runs
dual_triage.py between them, then verifies and renames the final output.
If RIFE fails and --fallback-ffmpeg is set, it falls back to the ffmpeg
candidate. Tested on 5s 480p24 -> 60: 300 frames, 5.000s, yuv420p,
120 ffmpeg + 180 RIFE frames, all checks true. Fallback tested with a bad
RIFE path: 120 frames, 2.000s, ffmpeg-only, all checks true.

Progress/heartbeat
------------------
  flowcut dual source --fps 60 --rife-exe ... --progress --progress-every 10

Prints plan/ffmpeg/RIFE/triage/verify stages with elapsed time, and
dual_triage prints segment N/M with elapsed and remaining ETA. Useful for
long batches; progress goes to stderr.

Rust spike
----------
C:\Users\jodya\flowcut-rs contains the first Rust CLI. It implements probe
and plan (ffprobe -> JSON/frame-count calculation) with 3 passing tests.
A 5s 24fps -> 60 plan reports 300 output frames / 120 source frames. The
engines are not ported yet.

Build note: this box needed stable-x86_64-pc-windows-gnu plus a MinGW gcc/ld
(WinLibs/MSYS2) because the MSVC linker was not installed. Set that bin
directory on PATH before running cargo.

Benchmark logs
--------------
  python3 bench_log.py bbb.mp4 --fps 60 --engine rife \
    --rife-exe C:/path/to/rife-ncnn-vulkan.exe \
    --out bench_outputs/bbb_60_rife.mp4 --logdir bench_logs

Each run writes bench_logs/<run_id>/run.json, command/stdout/stderr logs, and
appends a row to bench_logs/benchmark_log.csv. The log includes source/output
resolution/fps/frames/duration/bitrate/size, wall time, frames/sec, real-time
factor, ms per output frame, CPU/RAM samples, and GPU utilization/memory/power/
temperature samples.

10s 24 -> 60/120, no upscale, medium/crf20, all outputs 10.0s and frame-exact:
  60 ffmpeg  29.284s  600f  1,159,690 bps  CPU 26.34/42.9  GPU 1.68/5.0
  60 RIFE   17.992s  600f  1,062,538 bps  CPU 58.50/98.8  GPU 63.00/100
  60 dual   78.072s  600f  1,094,981 bps  CPU 50.83/100   GPU 13.49/100
  120 ffmpeg 54.460s 1200f 1,533,572 bps  CPU 25.55/38.2  GPU 1.63/4.0
  120 RIFE  29.642s 1200f 1,329,241 bps  CPU 72.80/99.8  GPU 65.21/100
  120 dual 148.533s 1200f 1,412,268 bps  CPU 48.38/100   GPU 15.01/100

Format: wall time, output frames, output bitrate, CPU avg/peak %, GPU avg/peak %.
All six outputs decode cleanly. A failed dual-60 row from before the bench
command fix remains in the CSV as a debugging record (0.138s, returncode 2).
Three-rep medians for the single engines are in bench_logs/SUMMARY_3REP.md.
The full comparison across old 5s/2s/1080p runs and the current 60/120 set is
bench_logs/COMPARISON_ALL_RUNS.md. The YouTube iur31101FMw 1080p60 test is in
bench_logs/iur31101FMw_test.md. The hybrid architecture/accuracy research brief
is research/frame-interpolation-hybrid.md. The homemade-vs-existing tool
comparison is research/homemade-vs-existing.md; the first router-v2 experiment
is research/experiment-2s-1080p.md with hybrid.py.

Fast dual / optimization
------------------------
  python3 bench_log.py bbb.mp4 --fps 60 --engine dual \
    --rife-exe C:/path/to/rife-ncnn-vulkan.exe \
    --fast-triage --ffmpeg-mi blend \
    --out bench_outputs/bbb_60_dual_blend_par.mp4 --logdir bench_logs

--fast-triage uses dual_triage_fast.py: ffmpeg psnr/tblend metrics plus
trim/setpts/concat, no PNG round-trip. --ffmpeg-mi blend uses the cheaper
minterpolate mode for the ffmpeg candidate; keep mci for high-motion work.
Parallel candidates are the default; --sequential forces the old order.

Median dual results (10s, no upscale, medium/crf20):
  sequential mci + PNG triage:  78.072s @60, 137.976s @120
  parallel mci + fast triage:   63.473s @60, 116.571s @120
  parallel blend + fast triage: 22.796s @60,  37.315s @120

Fast triage is ~4.4s @60 / ~6.6s @120 versus ~29s / ~54s for PNG triage.
Blend-vs-mci candidate PSNR is about 42 dB on this clip; ffmpeg wins only
20% of frames (low-motion/agreeing segments). See
bench_logs/SUMMARY_DUAL_OPT.md for phases, caveats, and next ideas.

Hybrid router v2 (first cut)
---------------------------
  python3 hybrid.py input.mp4 --fps 120 --out out.mp4 \
    --rife-exe C:/path/to/rife-ncnn-vulkan.exe --segment 2 --motion-agree 3

Classifies 2s source windows by motion: low majority -> ffmpeg blend only,
high majority -> RIFE only, exactly half -> both candidates in parallel and
select per window. First results on the two 2s 1080p clips: high 28.296s
(RIFE 25.352s), low 9.602s (blend 6.811s). A 4.033s high/low mixed clip now
runs RIFE only under the majority policy: 50.694s (RIFE 45.309s), versus
63.466s when both full candidates were generated and selected. The mixed
both-candidate path still pays for both engines; the next version should use
per-segment generation for true balanced mixed content. See
research/experiment-2s-1080p.md.

Ground-truth test
-----------------
  python3 bench_groundtruth.py \
    --high60 bench_inputs/gt_high_60.mp4 --high120 bench_inputs/gt_high_120.mp4 \
    --low60 bench_inputs/gt_low_60.mp4 --low120 bench_inputs/gt_low_120.mp4 \
    --rife-exe C:/path/to/rife-ncnn-vulkan.exe --reps 3

Synthetic true 120fps references, 1080p 2s, three reps for RIFE/blend/mci.
RIFE: high 37.632 dB / low 37.803 dB; blend: high 35.471 / low 35.436;
mci: high 38.028 / low 37.989. Blend is about 2.16-2.37 dB below RIFE even
on low motion; mci is about 0.2-0.4 dB better than RIFE but roughly 2.1x slower.
See research/groundtruth-2s-1080p.md. Also fixed hybrid.py classification:
source-frame bounds were being scaled by output fps, so a low mixed window was
read as high; the 4s high/low clip now classifies [high, low].

GPU note: flowcut now passes `-g 0` for RIFE on GPU and `-g -1` for CPU.
`vulkaninfo` lists the GTX 1650 as GPU0 and Intel Iris Xe as GPU1; a 1s RIFE
test showed the 1650 at 100% and ~1.6GB VRAM. If Intel still appears during a
run, check `nvidia-smi` and tell me the exact command; it may be another app.

Genshin 10s comparison
----------------------
See compare_genshin_10s/00_read_me_first.txt. All six outputs are done:
01 original 60fps, 02 blend 120fps, 03 MCI 120fps, 04 RIFE 120fps,
05 router mixed 120fps, 06 dual triage 120fps. All 120fps files are
1200 frames / 10.0s / 120fps / 1 audio. One run each: blend 37.4s, MCI
472.9s, RIFE 127.0s, router 195.3s, dual 183.8s. The router used RIFE for
the first 8s and blend for the last 2s; dual selected RIFE for all 1200 frames.
See 09_speed_size_table.txt.

Status/cron
-----------
STATUS.json is the progress file. A cron job named flowcut-progress reports
every 5 minutes: completed/current/next/ETA, and idles if the file is stale.
It does not modify files or run long jobs.
