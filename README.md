# Patchbox-Keys

A headless **Raspberry Pi keyboard/sound workstation** built on a
[Pisound](https://blokas.io/pisound/) HAT running
[Patchbox OS](https://blokas.io/patchbox-os/). Plug in one or more MIDI
keyboards, route each to a different software instrument (LV2 plugins, Pianoteq,
samplers, vintage-synth emulations), and control everything from a phone-friendly
web UI — no screen or mouse needed.

Runs on a Raspberry Pi 4 (aarch64) with the Pisound as the sound card. JACK is
the real-time audio core (48 kHz, 128-sample buffer).

## What it does

- **Plug-and-play MIDI routing.** A single controller (`padmap.py`) intercepts
  every keyboard over JACK MIDI and routes each to whichever instrument its
  currently-selected pad points at. Keyboards are re-connected automatically when
  plugged/unplugged.
- **Multiple sound engines**, each an independent instrument:
  | Engine | Sound | Selected by |
  |--------|-------|-------------|
  | Pianoteq 9 | Physical-modeled pianos / EPs / clav | JSON-RPC preset name |
  | setBfree | Hammond B3 organ | MIDI CC (drawbars, Leslie, percussion…) |
  | FluidR3 GM (fluidsynth) | Sampled strings / orchestral | GM Program Change |
  | bristol | ARP Odyssey vintage-synth lead | patch memory number |
  | ZynAddSubFX | Subtractive-synth patches | `.xiz` file |
- **Web control panel** at `http://patchbox.local:8080` — assign sounds to pads,
  set per-sound volume, Pianoteq reverb/tone, and Hammond drawbars/effects.
  Static files in `web/`, served by `padmap.py` (no separate web server).
- **Hardware controls:** Akai/MPK pads switch presets; two knobs set upper/lower
  volume; triple-tapping an upper pad arms a 10-second fade-in.
- **WiFi hotspot fallback** so the web UI stays reachable in the field with no
  router.

## Docs

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — diagrams, file map, audio
  processing, engines and formats, rebuild checklist. Start here.
- [`CLAUDE.md`](CLAUDE.md) — full engineering log with the reason behind each fix.
- [`docs/notes/`](docs/notes) — short write-ups of individual bugs.
- [`.claude/skills/patchbox-keys/`](.claude/skills/patchbox-keys/SKILL.md) —
  Claude Code skill for working on this project.

## Repository layout

```
bin/padmap.py            # controller: MIDI router + HTTP API + JACK connection watcher
web/                     # control panel: index.html, styles.css, app.js (no build step)
scripts/
  zyn-start.sh           # starts ZynAddSubFX, records its OSC port
  bristol-start.sh       # bristol under a virtual X display (Xvfb)
  wifi-fallback.sh       # AP hotspot if no known WiFi at boot
systemd/                 # one unit per engine + padmap + wifi-fallback
config/
  jackdrc                # JACK command line (48 kHz, 128 frames, 2 periods)
  config.example.json    # pads, volumes, per-sound settings
  sysctl-99-audio-rt.conf, journald-99-audio-rt.conf   # xrun tuning
  amidiminder.rules      # block ALSA-seq auto-connect
  pisound.conf           # Pisound button bindings
```

## Install

Device paths for every file are in the table in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#5-file-structure); the full
procedure is its [rebuild checklist](docs/ARCHITECTURE.md#8-rebuild-checklist).

**Not in this repo:** the Pianoteq 9 binary and license (commercial) and the
hotspot password.

## Notes

- This is a **live audio appliance**, not a portable library — the service files
  hard-code device paths. Treat it as a documented backup + reference for
  rebuilding the device, and read `CLAUDE.md` for the reasoning behind every
  non-obvious choice (xrun tuning, async volume races, MIDI routing).
