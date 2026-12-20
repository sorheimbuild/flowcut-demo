Ground-truth test: synthetic 120fps reference
=============================================

Why
---
60 -> 120 has no natural ground truth. To measure accuracy instead of candidate
agreement, I made a true 120fps synthetic source, decimated it to 60fps, and
interpolated the 60fps version back to 120fps. The original 120fps frames are
held-out reference frames. The source is 1920x1080, 2s, 120fps, with a fast
moving red box and a slower green box; high and low versions use different box
speeds.

Method
-----
- gt_high_120.mp4 / gt_low_120.mp4: true 120fps references, 240 frames, 2.0s.
- gt_high_60.mp4 / gt_low_60.mp4: 60fps decimated inputs, 120 frames, 2.0s.
- flowcut 60 -> 120, medium/crf20, no upscale.
- RIFE: rife-ncnn-vulkan rife-v4.6, GPU.
- ffmpeg blend: minterpolate mi_mode=blend.
- mci: minterpolate mi_mode=mci, three reps (slow).
- Compare each 120fps output to the original 120fps reference with PSNR and
  SSIM. Three reps for RIFE/blend/mci.

Results
-------
High motion:
  RIFE:   21.578s median, PSNR 37.632, SSIM 0.987255
  blend:   5.724s median, PSNR 35.471, SSIM 0.983404
  mci:   44.821s median, PSNR 38.028, SSIM 0.989042

Low motion:
  RIFE:   21.359s median, PSNR 37.803, SSIM 0.987907
  blend:   5.397s median, PSNR 35.436, SSIM 0.983414
  mci:   44.947s median, PSNR 37.989, SSIM 0.989105

All outputs: 240 frames, 120fps, 2.0s.

What this says
--------------
- The cheap blend is about 2.16-2.37 dB below RIFE on synthetic motion, even
  in the low-motion clip. The earlier “low motion, so blend is fine” assumption
  is not supported by this ground-truth test.
- mci is the best measured metric by about 0.2-0.4 dB over RIFE, but it is about
  2.1x slower than RIFE here (44.8-45.0s vs 21.4-21.6s). That is a small
  quality gain for a large time cost on 1080p 2s.
- RIFE is the best speed/quality compromise in this test. mci is a plausible
  “best quality/CPU” option, not the default. blend is a draft/fast option with
  an explicit quality warning, not a silent default.
- These are synthetic testsrc2/box scenes, not real footage. The direction is
  useful, but real content, scene cuts, and animation need a separate test.

Next
----
1. Make the product presets explicit: fast=blend with warning; balanced=RIFE;
   best=mci or RIFE depending on hardware/time budget. Do not auto-select blend
   just because motion is low.
2. For mixed content, use RIFE on high windows; use blend on low windows only
   in fast/draft mode or when a quality gate accepts it. The current mixed
   both-candidate path is slower than single RIFE; implement per-segment
   generation before claiming it.
3. Add real-footprint 120fps reference tests or human review; synthetic ground
   truth is not a substitute for real content.
