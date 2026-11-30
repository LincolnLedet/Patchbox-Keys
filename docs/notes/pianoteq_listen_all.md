---
name: project_pianoteq_listen_all
description: Pianoteq listen-all=1 bypassed padmap and grabbed all keyboards directly; must be 0
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

Pianoteq's prefs (`~/.config/Modartt/Pianoteq92.prefs`) had `<midi-setup listen-all="1"/>`, which makes Pianoteq listen to **every** MIDI input device directly (raw ALSA / all hardware), completely bypassing padmap's per-keyboard routing.

**Symptom:** Playing the Akai (routed by padmap to ZynAddSubFX) ALSO triggered Pianoteq — both synths sounded. Baffling because the JACK graph was clean (padmap sent 0 notes to Pianoteq) and injecting into padmap_akai left Pianoteq silent — but the physical MPK reached Pianoteq via listen-all, outside JACK.

**Fix (2026-07-14):** set `listen-all="0"` in the prefs, restart pianoteq9. Now Pianoteq only receives MIDI from its explicit JACK port `Pianoteq:midi_in` (fed by `padmap_piano`). Backup at `Pianoteq92.prefs.bak`.

**How to apply:** If any keyboard triggers Pianoteq when it shouldn't (cross-talk), check `grep listen-all ~/.config/Modartt/Pianoteq92.prefs` — must be 0 for padmap routing to be authoritative. Diagnostic trick: tap padmap's output ports vs the synth's audio — if padmap sends 0 notes but the synth still sounds, the synth is grabbing MIDI outside JACK. See [[project_synth_stack.md]] and [[project_zyn_osc.md]].
