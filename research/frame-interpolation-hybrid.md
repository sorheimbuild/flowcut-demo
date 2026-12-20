# Frame interpolation: hybrid CPU/GPU architecture and what to build next

## Bottom line

The zero-ffmpeg result on the Genshin clip is the triage policy, not a bug. The current rule picks ffmpeg only when candidate PSNR is at least 35 and source motion is at most 3; the high-motion segments failed both tests. A low-motion test came in at PSNR 34.0–34.6, so the strict 35 threshold, not motion, was the deciding factor there. PSNR between candidates is a disagreement proxy, not ground-truth accuracy. For a 60→120 conversion from a 60fps source there is no true 120fps reference, so the data cannot prove that RIFE is more accurate.

The next step is not another full dual run. It is a content-aware router plus a real-reference test harness: decode once, profile motion and candidate disagreement, run the cheap engine only where it can win, run RIFE where it is needed, splice with temporal overlap, and encode once. Use 120fps source material with frames dropped to 24/30/60 so held-out frames can be scored against truth. Then measure speed, memory, temporal consistency, and artifacts on multiple clips.

## 1. What the research says

Video frame interpolation has a broad method landscape: flow-based, kernel-based, hybrid, phase-based, GAN-, Transformer-, Mamba-, and diffusion-based approaches. The survey taxonomy and its emphasis on large motion, occlusion, lighting variation, and non-linear motion are useful for deciding where each method is likely to fail [3].

RIFE is a real-time, arbitrary-timestep model; the project reports 30+ FPS for 2x 720p interpolation on a 2080Ti and supports arbitrary timesteps between a pair of images [1]. It is a strong default, but “real-time” on a 2080Ti is not the same as real-time on a GTX 1650 or a potato CPU. RIFE also has model variants tuned for anime and for diffusion-generated video; model choice should be tested per content type, not assumed [1].

FILM targets large motion with a single network, scale-shared features, and a Gram-matrix loss for synthesis and disocclusion handling; it reports strong large-motion results on the Xiph benchmark and favorable results elsewhere [8]. That makes it a plausible third candidate for high-motion/occlusion cases where RIFE may hallucinate or warp, at some speed cost.

Phase-based interpolation represents motion as phase shifts and avoids explicit correspondence estimation. The 2015 work reports efficiency comparable to optical-flow methods and graceful failure on significant appearance changes, while noting limited motion range; later neural phase methods such as PhaseNet extend the motion range [9]. This is a good fit for low-to-moderate motion and a useful fallback, not a universal replacement.

BVI-VFI is the most relevant quality-resource finding: 540 distorted sequences from 36 sources, 189 subjects, 108 references, covering 30–120 fps and 540p–4K, with 33 objective metrics benchmarked against subjective scores [4]. Its central lesson is that PSNR, SSIM, and LPIPS do not fully capture interpolated-video quality; bespoke or perceptual metrics and human judgments matter [4].

PSNRDIV addresses that gap by weighting image errors with motion-field divergence, inspired by archival film restoration. On BVI-VFI it reports a +0.09 Pearson correlation improvement over FloLPIPS while being 2.5x faster and using 4x less memory [7]. That makes motion-aware error weighting a practical upgrade over plain PSNR for triage and loss design.

PipeFlow is directly relevant to orchestration: it uses SSIM/optical-flow motion analysis to skip low-motion editing, splits work into segments, pipelines GPU work, and interpolates borders and skipped frames for continuity. It reports large speedups over diffusion editing baselines [5]. The same pattern applies here: skip low-motion work, segment the expensive work, and interpolate the seams.

ANVIL is the most interesting obscure deployment result. It reuses H.264 codec motion vectors to pre-align frames on mobile NPUs, removes learned optical flow/spatial sampling/iterative accumulation from the accelerator graph, and refines a residual with a convolution-dominated network. It reports 12.8 ms 1080p inference on a Snapdragon 8 Gen 3 and 28.4 ms median end-to-end latency over 30 minutes; for uncontrolled content with B-frames, only about 50% of frames qualify for interpolation and the rest are passed through [6]. That is a template for a hybrid system: use cheap codec/flow priors where reliable, pass through or fallback when they are not, and keep the expensive residual compute narrow. It is not directly portable to arbitrary files without codec side data, but the design principle is.

NVIDIA’s Optical Flow SDK and NvOFFRUC are hardware flow/frame-rate-up-conversion options. The SDK uses dedicated flow accelerators, and NvOFFRUC uses the Ada optical-flow accelerator plus CUDA; NVIDIA reports 7x higher performance than FlowNet2-assisted approaches with about 1 dB higher PSNR, enabling real-time interpolation [10][11]. That is a credible third candidate or fallback on supported NVIDIA hardware, but it is vendor-specific and should be benchmarked against RIFE rather than assumed superior.

Finally, “buttery smooth” is not universally desirable. A 120Hz display can show 24fps content as an even 5:5 cadence and remove 3:2 pulldown judder without inventing frames; interpolation, by contrast, can create the soap-opera effect and change the cinematic look [12][13]. For film, native 120Hz cadence may be preferable to interpolated 120; for sports/gaming or slow-motion, interpolation is often the point. Define the use case before optimizing for smoothness.

## 2. Why the current dual chose zero ffmpeg

The current rule is: choose ffmpeg only when mean candidate PSNR is at least 35 and mean source motion is at most 3; otherwise choose RIFE. For the 10s clip, all five 2s segments had PSNR 28.85–30.01 and motion 3.41–6.82, so both conditions failed; motion alone forced RIFE in every segment.

Two 2s diagnostics sharpen it:

- High motion, 30–32s: motion 6.824. Blend vs RIFE PSNR 28.88; mci vs RIFE 28.25; mci vs blend 32.68. So it is not only the blend mode; both ffmpeg candidates diverge from RIFE and from each other in fast motion. Even with `--psnr-agree 34`, that sample still chose RIFE because motion was above 3.
- Low motion, 81.5–83.5s: motion 1.318. Blend vs RIFE PSNR 34.64; mci vs RIFE 34.04; mci vs blend 41.06. With the default 35 threshold it chose RIFE; with `--psnr-agree 34` it chose ffmpeg for all 240 frames. Here the strict PSNR threshold was the deciding factor, not motion.

The low-motion result is important: the two ffmpeg candidates agree closely with each other, while RIFE is the PSNR outlier. That is consistent with RIFE being more accurate, but it is not proof. PSNR is a full-reference disagreement measure; with no true 120fps frames, a lower PSNR to RIFE could mean RIFE is better, or that both ffmpeg outputs share a bias, or that encode/alignment differences dominate. The honest conclusion is that the policy chose RIFE by default, and the threshold was too strict for this 1080p material.

## 3. How to combine ffmpeg CPU and RIFE GPU effectively

A good hybrid is not “run both on the whole video and pick.” It is a pipeline with a cheap probe, targeted expensive work, and temporal continuity at the seams.

### 3.1 Decode once, normalize once

Decode the source once, preferably with hardware decode where available, and keep one authoritative frame/timestamp timeline. Check for VFR, variable frame rate, scene changes, rotation, color metadata, and audio sync. Normalize to a constant-frame-rate target timeline only when the source genuinely requires it, and preserve the source-frame-to-output-frame mapping. Audio should be copied or remuxed, not re-encoded unless there is a reason.

Cadence matters. For 24→120, the ratio is 5:5; for 30→120, 4:4; for 60→120, 2:2. For 24→60 the ratio is 2.5:1, which is not an integer cadence; 120 is often the cleaner target for 24fps content. Verify exact frame count and duration rather than trusting the nominal target.

### 3.2 Segment adaptively, with overlap

Fixed 2s segments are a reasonable first cut but not universal. Use adaptive segments: shorter around large motion, occlusion, disocclusion, fast pans, lighting changes, and scene cuts; longer in static/slow sections. Use source motion, optical-flow confidence, exposure/lighting changes, and candidate disagreement to size them. Add overlap/context (for example 0.25–0.5s on each side) so boundary frames can be selected from the better candidate without cutting motion; then trim the overlap and validate the seam. PipeFlow’s border/skipped-frame interpolation is the model here [5].

Per-frame selection can improve quality but risks temporal inconsistency. Start with segment-level selection; if you move to per-frame, add temporal smoothing or a consistency constraint and check for popping/flicker at boundaries.

### 3.3 Candidate set

Use two or three candidates, not all possible engines:

- CPU ffmpeg `mci`: the quality-oriented classical candidate. It is motion-compensated, unlike `blend`. Tune `mc_mode`, `me_mode`, `me`, `search_param`, `mb_size`, and `vsbmc` for the speed/quality point; `blend` is a cheap probe, not the final high-motion answer. FFmpeg documents `mci` as the default motion-compensated mode and `blend` as a separate mode; the local filter help confirms the options [2].
- GPU RIFE: the strong general default for high motion/occlusion in our tests. Tune threads/model/input scaling; test newer RIFE variants for live action, anime, and diffusion-generated content separately [1].
- Optional: NVIDIA hardware flow/NvOFFRUC for speed on supported hardware; FILM for large motion/disocclusion; phase-based/PhaseNet for limited motion or as a fallback. Do not run every candidate on every segment. The point of the router is to avoid paying for candidates that cannot win [8][9]. Hardware flow options [10][11] are a separate third candidate for supported NVIDIA hardware.

For final selected frames, prefer `mci` or RIFE over `blend`. Blend is useful as a full-coverage cheap candidate and for low-motion segments, but it is visually softer and diverged badly in the high-motion test.

### 3.4 Router: motion + disagreement + reliability

A practical per-segment policy:

- Low motion, candidates agree: ffmpeg `mci` (or `blend` only if quality is acceptable and speed dominates).
- Low motion, candidates disagree: inspect; do not assume ffmpeg is wrong just because PSNR is lower. RIFE is the quality prior, but this is where a threshold or human check matters.
- High motion, candidates agree: RIFE is still the safer default; agreement can mean both methods share a wrong motion hypothesis. Use flow confidence/occlusion checks if available.
- High motion, candidates disagree: RIFE by default, with an artifact check; consider FILM/phase/hardware flow if RIFE shows warping/hallucination.
- Unreliable codec/flow priors or missing side data: fall back to the best standalone engine; ANVIL’s pass-through principle applies only where passing through is actually valid, not as a way to drop required intermediate frames [6].

The 35 dB threshold is too strict for 1080p candidate comparisons in this test: low-motion mci/blend vs RIFE was 34.04–34.64, and the candidates agreed with each other at 41.06. A threshold of 34 made the low-motion case choose ffmpeg. But do not hard-code 34 everywhere; calibrate per resolution, encoder, and content, and validate with reference/human data. Use PSNR only as one signal; motion-field divergence or a temporal-consistency metric is more informative about interpolation artifacts [7].

### 3.5 Scheduling and CPU/GPU interaction

Do not run two full engines by default. Use a cheap full-coverage candidate (for example ffmpeg `blend`) plus targeted RIFE where motion/uncertainty is high. If RIFE dominates, skip the ffmpeg `mci` candidate and the full triage; if ffmpeg dominates, skip RIFE. The current 1080p 10s test shows why: dual blend took 183.3s vs 116.7s single RIFE, selected zero ffmpeg frames, and the outputs were nearly identical (49.55 dB PSNR). The extra work bought no selection.

When you do overlap, overlap per segment rather than the whole file. CPU ffmpeg and GPU RIFE can run concurrently, but they contend for CPU, memory bandwidth, and process scheduling. In our 10s 1080p test, RIFE took 123.19s when run parallel with ffmpeg versus 116.716s alone, about a 6.5s penalty. That is acceptable if the parallel path saves more than it costs, but it argues for measuring and, where RIFE is dominant, running it first or alone. Cap ffmpeg threads, set RIFE thread/load settings, and monitor clocks/temperature/power; thermal throttling can erase the benefit.

Use hardware encode/decode where available: NVDEC for decode, NVENC or a fast x264 preset for the final encode, and a fast temp disk. The final encode should happen once, after selection, not per candidate. If accuracy is critical, use high-quality or lossless candidates for the selected frames to avoid an extra generation loss; if speed dominates, use a high-quality H.264 candidate and accept the generation loss. Test both.

### 3.6 Splicing and verification

Select frames, trim overlap, and concatenate with a deterministic frame map. Do not duplicate or drop frames at boundaries. Verify exact frame count, duration, fps, resolution, audio stream/sync, and color metadata. Check for VFR output and for a final CFR timeline. A seam that is visually smooth but temporally inconsistent can still feel wrong; use overlap and a consistency check, not just a visual glance.

## 4. Accuracy versus “buttery smooth”

Accuracy means the synthesized frames are plausible, temporally coherent, and faithful to the scene’s motion and appearance. Buttery means no judder, stutter, flicker, popping, or awkward cadence at the target display rate. They are not the same thing.

For accuracy:

- Use a true reference when possible. Take 120fps source material, derive 24/30/60 by dropping frames, and evaluate interpolated output only on held-out frames. For 60→120, compare odd 120fps frames; for 24→120, exclude the every-fifth source frames and score the rest. Report PSNR/SSIM/LPIPS/VMAF where applicable, plus motion-field divergence/temporal consistency and a small paired human A/B. BVI-VFI’s subjective study and PSNRDIV’s motion-aware metric are the right cautions [4][7].
- Use motion-compensated or learned motion models for final frames; avoid blend in high motion. Handle occlusion/large motion explicitly: FILM’s disocclusion/gram-loss approach or phase/multi-frame methods may help where RIFE fails [8][9].
- Test artifact cases: fast pans, rolling shutter, text/edges, occlusions, transparent/reflective objects, fades, lighting changes, and near-static shots. Check for warping, ghosting, haloing, flicker, and temporal instability.
- Do not assume RIFE is always more accurate. It is a strong default and was the PSNR outlier in the low-motion test, but without ground truth that is a hypothesis. The high-motion test shows both methods diverging; more data is needed.

For buttery:

- Target the display. A 120Hz screen with 24fps content can use an even 5:5 cadence and look smooth without interpolation; interpolation can create the soap-opera effect [12][13]. Decide whether the user wants cinematic 24 cadence or a sports/gaming 120 look.
- Use CFR and correct cadence: 24→120 is 5:5, 30→120 is 4:4, 60→120 is 2:2; 24→60 is 2.5:1 and can have cadence complications. Verify frame count/duration and watch actual playback on the target display.
- Preserve motion blur and shutter character if the source has it. Interpolated frames can be too sharp or too smooth compared with the original shutter; test fast motion and compare to a 120fps reference. Adding blur is a separate creative/technical choice, not a free quality win.
- Test on the actual display and content type. “Buttery” on a 1080p monitor may be different from a phone or TV; check panning speed, motion blur, and perceived realism.

## 5. Proposed v2 build

1. **Reference harness first.** Get 120fps source clips (or generate high-frame-rate synthetic test sequences with known ground truth). Derive 24/30/60 by dropping frames. Build held-out evaluation for 60/120. Include low-motion, high-motion, large-pan, occlusion, text/edges, and audio sync cases. Use 3–5 reps per config, interleaved, with warm-up excluded and the same machine/power/disk state.
2. **Router v2.** Replace the fixed 2s/35 dB rule with adaptive segments, cheap full-coverage candidate, motion + candidate disagreement + flow/occlusion confidence. Default to RIFE for high motion/uncertain; use ffmpeg `mci` for low motion/agreement; skip the full dual when RIFE dominates. Add `--psnr-agree` and `--motion-agree` but calibrate them; do not hard-code one value across content. Add temporal smoothing/boundary handling.
3. **Scheduling.** Per-segment pipeline; run the cheaper candidate first, then targeted RIFE; overlap only when it saves time. Cap threads, measure parallel vs sequential, and use NVDEC/NVENC where available. Add memory/VRAM guards and a clear CPU-only/fallback mode.
4. **Quality gate.** Add artifact/temporal-consistency checks (flow divergence, occlusion, flicker/popping) and a fallback path (mci, FILM/phase, hardware flow) when RIFE looks unreliable. Use PSNRDIV-style motion-aware error weighting if you can implement it; otherwise use multiple metrics and human review [7].
5. **Only then port to Rust.** The Python prototype is a useful oracle and test harness. The production Rust CLI should port the orchestration, segment map, verification, and scheduling first; the engines can remain external executables until the pipeline is stable.

## 6. Immediate next actions

- Create or acquire a 120fps reference clip and a low-motion/high-motion pair; derive 24/30/60 sources. Run the current tool on 60/120 and score held-out frames, not just candidate-vs-candidate PSNR.
- Implement a router v2 on a 2s/5s/10s scale: cheap blend full, RIFE targeted, mci only for selected low/mid segments. Compare against current dual and single RIFE on high- and low-motion clips.
- Test cadence and display behavior: 24→120 vs 24→60, 30→120, 60→120; watch pans and fast motion on the target display. Confirm whether the user actually wants interpolation for film or just 120Hz native.
- Benchmark 1080p/4K, memory/VRAM, CPU/GPU clocks, and thermal behavior; add a no-silent-degradation fallback for weak hardware.
- Treat the 35 dB threshold as a starting point, not a law. The low-motion 34.0–34.6 result shows it can reject a coherent ffmpeg candidate; the high-motion 28–30 result shows why RIFE is the safe default.

## Sources

[1] https://github.com/hzwer/ECCV2022-RIFE — RIFE ECCV2022
[2] https://ffmpeg.org/ffmpeg-filters.html — FFmpeg filters documentation
[3] https://arxiv.org/html/2506.01061v2 — AceVFI survey
[4] https://ar5iv.labs.arxiv.org/html/2210.00823 — BVI-VFI
[5] https://arxiv.org/html/2512.24026v1 — PipeFlow
[6] https://arxiv.org/html/2603.26835v2 — ANVIL
[7] https://arxiv.org/pdf/2510.01361 — PSNRDIV
[8] https://arxiv.org/html/2202.04901v4 — FILM
[9] https://openaccess.thecvf.com/content_cvpr_2015/html/Meyer_Phase-Based_Frame_Interpolation_2015_CVPR_paper.html — Phase-based frame interpolation
[10] https://developer.nvidia.com/optical-flow-sdk — NVIDIA Optical Flow SDK
[11] https://developer.nvidia.com/blog/harnessing-the-nvidia-ada-architecture-for-frame-rate-up-conversion-in-the-nvidia-optical-flow-sdk — NvOFFRUC Ada
[12] https://www.engadget.com/2340467/why-motion-smoothing-causes-soap-opera-effect-how-to-turn-off — Engadget soap opera effect
[13] https://www.hazenstudio.com/maclc/blog/120hz-vs-60hz — Hazen 120Hz vs 60Hz

## Source limitations

Independent origins: 13 across 13 source(s).
Evidence classes: academic 7 origin(s); news 2 origin(s); primary 2 origin(s); vendor 2 origin(s).

## Inputs used

Public sources:
- [1] https://github.com/hzwer/ECCV2022-RIFE — RIFE ECCV2022: retrieved (cited)
- [2] https://ffmpeg.org/ffmpeg-filters.html — FFmpeg filters documentation: retrieved (cited)
- [3] https://arxiv.org/html/2506.01061v2 — AceVFI survey: retrieved (cited)
- [4] https://ar5iv.labs.arxiv.org/html/2210.00823 — BVI-VFI: retrieved (cited)
- [5] https://arxiv.org/html/2512.24026v1 — PipeFlow: retrieved (cited)
- [6] https://arxiv.org/html/2603.26835v2 — ANVIL: retrieved (cited)
- [7] https://arxiv.org/pdf/2510.01361 — PSNRDIV: retrieved (cited)
- [8] https://arxiv.org/html/2202.04901v4 — FILM: retrieved (cited)
- [9] https://openaccess.thecvf.com/content_cvpr_2015/html/Meyer_Phase-Based_Frame_Interpolation_2015_CVPR_paper.html — Phase-based frame interpolation: retrieved (cited)
- [10] https://developer.nvidia.com/optical-flow-sdk — NVIDIA Optical Flow SDK: retrieved (cited)
- [11] https://developer.nvidia.com/blog/harnessing-the-nvidia-ada-architecture-for-frame-rate-up-conversion-in-the-nvidia-optical-flow-sdk — NvOFFRUC Ada: retrieved (cited)
- [12] https://www.engadget.com/2340467/why-motion-smoothing-causes-soap-opera-effect-how-to-turn-off — Engadget soap opera effect: retrieved (cited)
- [13] https://www.hazenstudio.com/maclc/blog/120hz-vs-60hz — Hazen 120Hz vs 60Hz: retrieved (cited)
