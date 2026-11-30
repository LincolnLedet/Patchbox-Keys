---
name: project_mpk_pads
description: "MPK Mini pads remapped to notes 100-107 via SysEx, stored in flash program 1"
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

MPK Mini Mk II pad notes remapped from factory defaults (44–51) to 100–107 via SysEx. Written to MPK flash program 1 AND RAM. Persists across power cycles as long as program 1 stays selected.

**Why:** Factory pad notes (44–51) collide with keyboard notes in the MPK's default octave (C3 = note 48), causing unintended instrument switches when playing low keys.

**Re-apply if MPK reverts:** the script in `/tmp` is gone — redo pad notes 100–107 with the Akai MPK Mini editor.

**All pads emit on ch 1.** padmap detects which instrument to switch based on note number (100–103 = bottom row, 104–107 = top row).
