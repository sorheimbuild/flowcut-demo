# Homemade flowcut versus existing frame-interpolation tools

## Bottom line

As a finished product, flowcut is behind. It is a Python CLI prototype, not a full editor: it has no GUI, no anime/de-dup/loop/scene-detection feature set, no large model zoo, and no production packaging yet. Its engine is RIFE plus ffmpeg `minterpolate`; it is not a new interpolation model. For a simple 24/30-to-60/120 conversion, Flowframes, SVFI, or a commercial tool will likely be faster to use and may be faster or better depending on model and hardware.

As an experiment and orchestrator, flowcut is ahead in specific ways: it makes the CPU/GPU split explicit, compares candidates with cheap metrics, verifies exact frame count/duration/audio, and can be changed and tested quickly. The value is the hybrid routing and the measurement loop, not a claim of superior interpolation quality.

## What the existing tools are

Flowframes is a free/open Windows GUI built around RIFE, with DAIN and experimental FLAVR/XVFI options in some builds. It adds scene-change protection, frame de-duplication for animation, loop interpolation, UHD mode, JPEG intermediates, auto-encoding, multi-GPU configuration, custom FFmpeg output, and audio/subtitle/metadata passthrough. It supports NVIDIA/AMD/Intel through Vulkan/CUDA depending on build; latest compiled builds are donationware/patreon-assisted while source remains open [1].

SVFI is a Windows GUI/Steam application, GPL, built around RIFE and many other models. Its model list includes RIFE/ncnn-RIFE, GMFSS, UMSS, DRBA, GIMM-VFI, Waft, VFSS, TensorRT RIFE, Prometheus, and others, with Community/Professional editions and anime/live-action presets. It also has real-time window modes and super-resolution/restoration models. The strength is model breadth and presets; the cost is complexity, DLC for some models, and a workflow aimed more at anime/advanced users [2][3].

Topaz Video AI is the paid professional benchmark. It offers Apollo/Chronos/Aion-style models, frame-rate conversion, slow motion, and often bundles restoration/upscale/denoise/stabilise. It can target exact frame rates and copy audio; in one comparison it handled a hard cut with a dissolve while RIFE without scene detection produced a mosaic, and RIFE with scene detection kept the cut clean [4]. It is expensive and slower than RIFE-based tools in some workflows, but it is a full production package.

SVP is real-time playback interpolation, with RIFE/TensorRT/ncnn backends and SVPcode for saved files. It is designed for smooth playback in compatible players, not primarily as an offline batch studio; it is paid and player-integrated [5].

`rife-ncnn-vulkan` is the free command-line/batch engine behind much of this. It is Vulkan-based, broadly GPU-compatible, and scriptable; NVIDIA/AMD/iGPU support depends on build. PyTorch/CUDA RIFE can be several times faster than ncnn/Vulkan on some cards, so the backend choice matters [6]. Video2X and similar open-source tools bundle interpolation with upscaling/workflows.

## Where flowcut fits

flowcut currently does:

- ffmpeg `minterpolate` CPU candidates (`mci` quality-oriented, `blend` cheap) and RIFE GPU candidates.
- Dual mode with fast ffmpeg-metric triage and concat, plus sequential/PNG variants.
- `--ffmpeg-mi`, `--fast-triage`, `--sequential`, phases/candidate timing, progress, verification of frames/duration/fps/resolution/audio, and a fallback path.
- A working 2s/10s 1080p experiment: blend about 7s, RIFE about 23–27s, mci about 74s, full dual about 35–37s on the 2s clips; full dual selected zero ffmpeg frames on the high-motion 10s clip.

That is useful for automation, research, and hybrid routing. It is not a reason to claim better output than Flowframes/SVFI/Topaz. The interpolation quality comes mostly from RIFE or ffmpeg; flowcut chooses and combines candidates. Its current full-dual design can be slower than simply running one engine, which is exactly what the router v2 work is meant to fix.

## What existing tools do better today

- Turnkey GUI, drag-and-drop, presets, batch, and export options: Flowframes/SVFI are far ahead of a Python CLI.
- Scene-cut handling and animation de-duplication: Flowframes and SVFI have explicit features; flowcut needs them. A hard cut without scene protection can produce morph/ghost frames [4].
- Model breadth and anime-specific models: SVFI has GMFSS/DRBA/Tariff/Prometheus and more; Flowframes has RIFE/DAIN/FLAVR/XVFI depending on build. flowcut only uses RIFE v4.6 and ffmpeg.
- Professional restoration/workflow: Topaz bundles upscaling, denoise, stabilise, and exact frame-rate/audio handling; flowcut does not.
- Real-time playback: SVP is the right category for live smoothing; flowcut is offline.
- Backend speed: Flowframes can use RIFE CUDA/PyTorch where available; flowcut currently uses `rife-ncnn-vulkan` (Vulkan). On some cards PyTorch/CUDA is several times faster [6]. That is a backend/config gap, not a fundamental algorithm gap.

## Where flowcut can be better or different

- Transparent hybrid routing: explicit CPU ffmpeg vs GPU RIFE, cheap full-coverage candidate, targeted expensive work, per-segment decisions. Existing tools mostly run one chosen engine/model; flowcut can experiment with mixing them.
- Exact verification and measurable phases: frame count, duration, fps, resolution, audio, timing, resource samples. That is valuable for automation and for catching silent breakage.
- CLI-first reproducibility: same commands, logs, and outputs; easy to batch and compare. A GUI is nicer for one-off work, less ideal for scripted pipelines.
- Candidate flexibility: `mci`, `blend`, and RICE can be compared; flowcut can test whether a cheap CPU candidate is good enough on low-motion content. Existing tools may not expose that routing directly.
- Experimental sandbox: it is easy to add new routers, thresholds, segment sizes, and final encoders without chasing a closed GUI.

## Honest verdict

For “just interpolate this video with the best available tool today,” use Flowframes or SVFI for free/local Windows work, and Topaz when the budget and workflow justify professional restoration/complex cases. Use SVP for live playback. For scripted experiments and a CPU/GPU hybrid router, flowcut is useful and currently more transparent than those apps.

Do not claim homemade is broadly better yet. The next version should borrow the must-haves from the existing tools—scene detection, de-duplication where appropriate, loop support, model/backend choices, JPEG intermediates/auto-encode—and add the router/reference testing that makes the hybrid approach defensible.

## Next experiment

Implement router v2: low-motion blend, high-motion RIFE, selective mci only if blend fails; skip full dual when one engine dominates. Then test on 2s and 10s high/low clips, compare against single RIFE and existing-tool-style single-engine runs, and get a 120fps reference before claiming quality.

A synthetic ground-truth test has now been added. It uses true 120fps references decimated to 60fps. RIFE scores 37.632 dB high / 37.803 dB low; blend scores 35.471 / 35.436; mci scores 38.028 / 37.989 with three reps. Blend is about 2.16-2.37 dB below RIFE even on low motion, so it should not be a silent default. mci is about 0.2-0.4 dB better than RIFE but roughly 2.1x slower. RIFE is the best speed/quality compromise in this test; mci is quality-critical/CPU, and blend is an explicit fast/draft option with a warning. This is synthetic content only; real-footprint and human tests are still required. See `research/groundtruth-2s-1080p.md`.

The next router work is per-segment mixed generation and preset policy, not more full-dual runs. The current 2s data suggests router v2 should cut low-motion work from ~23–35s to ~7s and high-motion work from ~35–37s to ~27s, with quality still to be verified.

## Sources

[1] https://flowframes.app — Flowframes
[2] https://doc.svfi.group/en/pages/about-svfi — SVFI about
[3] https://doc.svfi.group/en/pages/vfi-models — SVFI models
[4] https://imaginode.ai/en/blog/ai-frame-interpolation — Imaginode tool comparison
[5] https://www.svp-team.com/wiki/Manual:FRC — SVP FRC manual
[6] https://github.com/nihui/rife-ncnn-vulkan/issues/22 — rife-ncnn Vulkan vs CUDA

## Source limitations

Independent origins: 6 across 6 source(s).
Unclassified: [1], [2], [3], [4], [5], [6].

## Inputs used

Public sources:
- [1] https://flowframes.app — Flowframes: retrieved (cited)
- [2] https://doc.svfi.group/en/pages/about-svfi — SVFI about: retrieved (cited)
- [3] https://doc.svfi.group/en/pages/vfi-models — SVFI models: retrieved (cited)
- [4] https://imaginode.ai/en/blog/ai-frame-interpolation — Imaginode tool comparison: retrieved (cited)
- [5] https://www.svp-team.com/wiki/Manual:FRC — SVP FRC manual: retrieved (cited)
- [6] https://github.com/nihui/rife-ncnn-vulkan/issues/22 — rife-ncnn Vulkan vs CUDA: retrieved (cited)
