Genshin 10-second comparison — read me first

Input: a 10-second excerpt from the Genshin clip you sent (about 30-40 seconds
into it), 1920x1080, 60fps, with audio. I used an excerpt instead of the full
98 seconds so the first comparison is practical; the full video would take much
longer.

Files, in the order I suggest watching them:
  01_original_60fps.mp4      the source, no interpolation
  02_blend_120fps.mp4        fast ffmpeg "blend" method
  03_mci_120fps.mp4          slower ffmpeg "mci" method
  04_rife_120fps.mp4         RIFE AI method on the Nvidia GPU
  05_router_mixed_120fps.mp4 router that picks per 2-second window
  06_dual_triage_120fps.mp4  full dual method that runs both candidates and picks

What to look for:
- Fast motion: does it look smeary, ghosted, or warped? Which method holds
  shape and detail best?
- Slower motion: do you see unnecessary artifacts, or is one method cleaner?
- Audio should stay in sync and present in all 120fps files.
- The 120fps files may not look smoother on a 60Hz screen. If your monitor is
  60Hz, use VLC and step frames (E key) or compare the same timestamps in the
  original and the 120fps files. A 120Hz display helps, but frame stepping is
  enough to see the difference.

All six are done. On this machine, one run each took: blend about 37 seconds,
RIFE about 2 minutes 7 seconds, router about 3 minutes 15 seconds, dual about
3 minutes 4 seconds, and MCI about 7 minutes 53 seconds. The original is a
copy. See 09_speed_size_table.txt for the compact table.

Public repo note: the six MP4 samples are not included in the GitHub repository.
They contain copyrighted Genshin footage and are large. The guide, manifest,
table, and summary script are included so you can see what was measured and
reproduce a comparison on your own clips.

You are not illiterate. This is just a comparison; plain language is fine.
Tell me which file looks best to you, and which method you would want as the
default. I will keep the technical details separate.

Technical note: all interpolated files are 1200 frames, 10.0 seconds, 120fps,
same resolution, and one audio stream. They were encoded with the same H.264
settings for a fair comparison.
