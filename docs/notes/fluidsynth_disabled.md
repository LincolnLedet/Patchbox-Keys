---
name: project_fluidsynth_disabled
description: Leftover FluidSynth user service was playing all keyboard notes via ALSA-seq; now masked
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

A leftover **user-level** `fluidsynth.service` (`systemctl --user`) survived the migration from FluidSynth to Pianoteq. It ran `/usr/bin/fluidsynth -is /usr/share/sounds/sf3/default-GM.sf3` and was connected FROM the ALSA-seq hub, so it received MIDI from ALL keyboards (MPK, Casio) directly — bypassing padmap.

**Symptom:** Akai pads (notes 100–107) "made note sounds" — because FluidSynth played note 107 etc. as actual notes, on top of padmap correctly switching the preset. Also wasted CPU/JACK cycles (full GM soundfont synth running idle).

**Fix:** `systemctl --user stop/disable/mask fluidsynth`. Masked → symlinked to /dev/null, cannot restart.

**How to apply:** If stray notes play or unexplained xruns return, check `aconnect -l | grep -i fluid` and `systemctl --user is-active fluidsynth`. See [[project_synth_stack.md]] and [[project_audio_rt_tuning.md]]. Note MODEP services are also masked now (they re-enabled themselves on JACK restart via WantedBy=jack.service).
