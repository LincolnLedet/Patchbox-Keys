---
name: project_jack_buffer
description: JACK buffer is 128 samples (not the original 64) for Pianoteq stability
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

`/etc/jackdrc` uses `-p 128 -n 2` (128-sample buffer, 2 periods → ~5.3 ms latency at 48 kHz).

**Why:** Pianoteq misses the 64-sample deadline under polyphonic play, causing xruns logged as `client = Pianoteq was not finished`. 128 is stable. Going below 128 risks xruns.

Also set `voices=16` and `voices_thresh=55` in `~/.config/Modartt/Pianoteq92.prefs` to shed voices early. (Reduced from 24/70 on 2026-07-05 to reduce xruns under heavy chords.)

**How to apply:** If the user asks about buffer/latency or wants to try 64 samples again, warn that Pianoteq will xrun under heavy chords. 128 is the stable value.
