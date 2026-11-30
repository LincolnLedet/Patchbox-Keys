---
name: project_setbfree_cc_not_pc
description: "setBfree's jalv-hosted b_synth LV2 ignores MIDI Program Change; control it with CC only"
metadata:
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
  modified: 2026-10-24T01:08:36.311Z
---

**setBfree runs as the jalv-hosted `b_synth` LV2** (not the standalone binary), and
that LV2 **ignores MIDI Program Change** — the `.pgm` program table (Rotary STOP,
Vibrato C3, etc.) is a *standalone*-`setBfree` feature only. PCs sent to
`setBfree:control` are silently dropped.

**Symptom:** padmap's Hammond effect buttons (Leslie/percussion/vibrato/overdrive)
did nothing, even though padmap emitted the correct PCs and they reached the port.
Drawbars worked the whole time (they're CC). An earlier "PC 51 = Rotary STOP"
reading was a coincidence of the Leslie drum's ~4 s spin-down, not the PC working.

**Fix:** drive ALL organ controls by **MIDI CC on channel 1** (the default
`setBfree -d` map), in `_apply_organ_for()` / `ORGAN_CC` in padmap.py. Verified by
capture: Leslie CC1 (0=stop), Percussion CC80 (0/127), Overdrive CC65 (0/127) all
change the sound. `reverb.mix` CC91 misbehaves (127≈silent) so organ reverb was
dropped.

**How to apply:** for any setBfree parameter, use its CC from `setBfree -d`, never a
Program Change. Drawbars are CC70–78 and **inverse** (`CC=round((8−d)/8*127)`).
See [[project_synth_stack]].
