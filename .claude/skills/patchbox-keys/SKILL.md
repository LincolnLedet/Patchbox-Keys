---
name: patchbox-keys
description: Work on the Patchbox-Keys rig — a Raspberry Pi + Pisound dual-keyboard instrument where padmap.py routes two MIDI keyboards to Pianoteq, setBfree, fluidsynth, ZynAddSubFX and bristol over JACK, with a web UI on port 8080. Use when changing padmap.py or the web UI, adding a sound engine or keyboard, debugging silence, wrong volume, xruns or MIDI routing, or rebuilding the device from this repo.
---

# Patchbox-Keys

A headless Raspberry Pi 4 + Pisound HAT running Patchbox OS. Two MIDI keyboards
play five software sound engines. One Python process, `padmap.py`, routes MIDI,
holds all state, and serves the control panel.

Read `docs/ARCHITECTURE.md` for diagrams and formats. Read `CLAUDE.md` for the
full engineering log. This file is the working guide.

## Map

| Thing | Location on device |
|---|---|
| Controller | `~/.local/bin/padmap.py` (repo: `bin/padmap.py`) |
| Web UI | `~/.local/bin/web/{index.html,styles.css,app.js}` (repo: `web/`) |
| State | `~/.config/pianoteq-pad/config.json` |
| JACK settings | `/etc/jackdrc` — 48 kHz, 128 frames, 2 periods |
| Services | `jack`, `pianoteq9`, `setbfree`, `fluidr3`, `zyn`, `bristol`, `padmap`, `wifi-fallback` |
| Web UI URL | `http://patchbox.local:8080`, hotspot `http://172.24.1.1:8080` |

Keyboards: the Akai MPK Mini is the top keyboard and carries the pads and knobs.
The bottom keyboard is matched by JACK alias (`KeyStudio` or `CASIO`). Internally
the two are always called `akai` and `casio`.

Pads are MIDI notes 100–107. 104–107 pick the Akai sound, 100–103 pick the
bottom-keyboard sound. Knob CC1 = Akai volume, CC5 = bottom volume.

## How each engine is controlled

| Engine (`type`) | Preset | Volume | Notes |
|---|---|---|---|
| `pianoteq` | JSON-RPC `loadPreset` on `127.0.0.1:8999` | JSON-RPC `volume` | Ignores CC7 |
| `setbfree` | — | CC7 | CC only. Program Change is ignored |
| `fluid` | Program Change (GM number) | CC7 | |
| `bristol` | Program Change (memory number) | CC7 | Needs audio wired by padmap |
| `zyn` | OSC `/load_xiz 0 <path>`, port in `/tmp/zyn-osc-port` | CC7 | |

## Rules that are easy to break

- **Re-assert after a preset load.** Pianoteq and bristol load presets
  asynchronously and then overwrite volume and reverb. Anything set once at
  switch time gets lost. Use the timed re-apply workers
  (`_reapply_volume_later`, `_reapply_pianoteq_later`). When adding an engine,
  test whether it resets: set a value, load a preset, poll.
- **One instance per engine.** Two keyboards on Pianoteq share one loaded
  preset. Apply Pianoteq overrides only when the pad's preset equals
  `_pt_loaded`. `_apply_pianoteq_for` already enforces this.
- **Separate generation counters.** `_vol_gen` for volume, `_pt_gen` for
  Pianoteq tone. The triple-tap fade bumps `_vol_gen`; tone must survive that.
- **setBfree takes CC only.** Drawbars are CC70–78 and inverse:
  `CC = round((8 - d) / 8 * 127)`. Get other CC numbers from `setBfree -d`.
- **Pianoteq parameter writes.** Use `normalized_value` (snake_case, 0–1).
  Reverb switch and mix need `text`. Other spellings are silently ignored.
- **Pianoteq `listen-all` must be `0`** in `~/.config/Modartt/Pianoteq92.prefs`,
  or Pianoteq reads the keyboards directly and bypasses the router.
- **No per-event disk writes.** SD writes cause xruns. Knob changes persist
  through `_persist_soon()` (2 s debounce).
- **No blind `jack_connect` loops.** The watcher connects only links that are
  missing. Repeated connects churn the JACK graph lock and cause xruns.
- **Change config through the HTTP API** while padmap runs. Editing
  `config.json` by hand races padmap's own save.
- **Web UI stays offline-safe.** No CDN, no build step. Inline `onclick`
  attributes are double-quoted, so pass string arguments in single quotes.
- **Keep secrets out of the repo.** The hotspot password and the Pianoteq
  license key and prefs file never get committed.

## Common tasks

**Add a bottom keyboard.** `jack_lsp -A | grep -B1 -A2 midi_capture`, find the
alias, add a keyword to `_find_capture_port('KeyStudio', 'CASIO')`.

**Add a sound engine.** New systemd unit bound to `jack.service`; a
`rtmidi.MidiOut` port in padmap; an entry in `_engine_out`; a line in the
`wanted` list of `maintain_connections`; a preset-load branch in `activate_pad`
and `_apply_pad_preset`; catalog entries in `get_preset_catalog`; type label and
colour in `web/app.js` and `web/styles.css`. Check whether its audio
auto-connects and whether a preset load resets its volume.

**Add a Pianoteq control.** Append `(param_id, label)` to `PIANOTEQ_TONE`. The
UI shows it only if the loaded instrument has it and the license unlocks it.

**Add an organ control.** Add the field to `ORGAN_CC` and `ORGAN_DEFAULT`, then a
row in `renderOrgan()` in `web/app.js`.

**Deploy a change.** Web files: save and refresh the browser. `padmap.py`:
`python3 -m py_compile` then `sudo systemctl restart padmap`; the HTTP port
takes about 15 s to come back.

## Verifying

Do not trust "the call returned". Measure.

- Connections: `jack_lsp -c`
- Pianoteq state: `getParameters` over JSON-RPC, compare `text` values over a few seconds after a switch
- What padmap sends: connect a `rtmidi.MidiIn` to a `padmap_*` output port and print messages
- Audio: `jack_capture -b 16 -d 2 -p 'setBfree:outL' out.wav`, compare RMS between settings
- Inject MIDI: open a `rtmidi.MidiOut(rtmidi.API_UNIX_JACK)` virtual port, `jack_connect` it, confirm the link with `jack_lsp -c` before sending
- Xruns: `journalctl -u jack.service --since "1 min ago" | grep -ci xrun`. Idle baseline is about 4–11 per 15 s
- Power: `vcgencmd get_throttled` should be `0x0`

Rotary-speaker speed is hard to measure: the drum needs about 4 s to change
speed. Wait before capturing.

## Debugging by symptom

| Symptom | Check |
|---|---|
| No sound from one engine | Audio ports connected to `system:playback_*`? Engine service active? |
| Keyboard plays nothing | Its capture port linked to `padmap_akai` / `padmap_casio`? Alias keyword matches? |
| Both keyboards play the same sound | Both pads on the same engine type, or Pianoteq `listen-all="1"` |
| Pads play notes instead of switching | A stray synth is reading ALSA-seq (the user `fluidsynth.service` must stay masked) |
| Level jumps after a switch | Re-apply worker not running for that engine |
| Web button does nothing | Malformed inline handler in `app.js`; check the browser console |
| Constant crackle | Xruns: disk writes, a non-realtime thread, MODEP running, or under-voltage |
| Random reboot | Under-voltage. Supply cannot hold 5 V under load |

## Rebuilding

Follow section 8 of `docs/ARCHITECTURE.md`. The repo holds everything except the
Pianoteq binary and license, and the hotspot password.

Commit messages in this repo carry no AI co-author lines.
