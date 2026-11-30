---
name: project_zyn_osc
description: ZynAddSubFX OSC preset loading — correct command and the encoding bug that broke it
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

ZynAddSubFX (v3.0.x) preset loading from padmap.py via OSC over UDP to the port in `/tmp/zyn-osc-port`.

**Correct OSC command to load an instrument:** `/load_xiz <int part> <string path>` (part 0 = MIDI channel 1). NOT `/part0/load-instrument-file` (doesn't exist in this build). Verify a load with query `/part0/Pname` (returns the loaded instrument name; empty string = nothing loaded).

**The bug that caused "both keyboards stuck on same tone" (fixed 2026-07-14):** padmap's hand-rolled `_osc_message` double-added null terminators — it did `_osc_pad(tags + b'\x00')` where `_osc_pad` *also* appends a null before padding. This corrupted any 2-argument OSC message (typetag `,is` became 8 bytes instead of 4). Single-arg queries (`,` or `,s`) aligned by luck and worked, which masked the bug. Because `/load_xiz` (2 args) was corrupted, Zyn never loaded the preset → Akai played a bland default patch. Fix: `_osc_str()` adds exactly one null + 4-byte pad; both path and typetag strings go through it.

**Also fixed same day:** `startup_preset()` now loads BOTH keyboards' active presets by their actual engine (was hardcoded akai=pianoteq / casio=zyn).

**Constraint:** single Pianoteq instance + single Zyn instance. Two keyboards on the SAME engine share its preset (can't differ). Keep Akai and Casio on different engines for independent sounds. See [[project_synth_stack.md]].
