---
name: project_preset_volume_race
description: "Engines reset their own volume asynchronously after a preset load, racing padmap's level"
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
  modified: 2026-07-23T21:46:30.299Z
---

**Symptom:** switching pads sometimes played at the wrong (too loud) level; pressing the same pad again fixed it. Looked like "the dial / per-preset volume doesn't work".

**Cause:** a preset carries its own stored volume, and the load is **asynchronous**. padmap set the level at switch time, then the load landed *afterwards* and overwrote it. Measured:
- **Pianoteq** — `loadPreset` returns in ~0.00 s (fire-and-forget) but clobbers volume ~**0.25 s** later, restoring the preset's own value (e.g. normalized 0.727).
- **bristol** — resets patch volume ~1.5 s after a memory Program Change.
- **ZynAddSubFX** and **FluidR3/fluidsynth** do NOT reset — CC7 survives `/load_xiz` and GM program change.

**Fix:** `_reapply_volume_later()` in padmap.py re-sends the computed level (dial × preset gain) at **0.35 / 0.9 / 1.8 / 3.2 s** after every pad switch. A `_vol_gen` generation counter makes a newer switch supersede pending re-applies, and `arm_fade`/`trigger_fade` bump it so the triple-tap fade is never overridden.

**How to apply:** if a NEW engine is added, test it the same way — set the volume low, load a preset, then poll/measure to see whether the engine restores its own level. Don't assume setting volume once at switch time is enough. See [[project_synth_stack]].
