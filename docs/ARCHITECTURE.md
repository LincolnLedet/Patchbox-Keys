# Patchbox-Keys — Architecture Notes

Human notes. Two MIDI keyboards, five sound engines, one Python router, one web UI.

- Board: Raspberry Pi 4B (4 GB), aarch64
- Sound card: Pisound HAT (Blokas)
- OS: Patchbox OS, Debian 12 bookworm
- Audio server: JACK, 48 kHz, 128 frames × 2 periods
- Controller: `padmap.py` (Python, python3-rtmidi)
- UI: static HTML/CSS/JS on port 8080

---

## 1. Signal flow

```mermaid
flowchart LR
  subgraph KB["Keyboards (USB MIDI)"]
    MPK["Akai MPK Mini<br/>keys + 8 pads + knobs"]
    KS["KeyStudio / Casio<br/>bottom keyboard"]
  end

  subgraph PM["padmap.py"]
    AIN["padmap_akai (in)"]
    CIN["padmap_casio (in)"]
    RT{"route by<br/>active pad"}
  end

  subgraph ENG["Sound engines (JACK clients)"]
    PT["Pianoteq 9"]
    SB["setBfree (jalv LV2)"]
    FL["fluidsynth + FluidR3 SF2"]
    ZY["ZynAddSubFX"]
    BR["bristol ARP Odyssey"]
  end

  OUT["system:playback_1/2<br/>Pisound DAC → line out"]

  MPK -- "JACK MIDI" --> AIN --> RT
  KS -- "JACK MIDI" --> CIN --> RT
  RT -- padmap_piano --> PT
  RT -- padmap_organ --> SB
  RT -- padmap_fluid --> FL
  RT -- padmap_zyn --> ZY
  RT -- padmap_bristol --> BR
  PT & SB & FL & ZY & BR -- "JACK audio" --> OUT
```

- MIDI path is JACK MIDI only. ALSA-seq auto-connect is blocked (`amidiminder.rules`).
- padmap never touches audio. Engines connect straight to the Pisound output.
- Each keyboard has one active pad. That pad's engine receives that keyboard's notes.
- Top pads (notes 104–107) select the Akai sound. Bottom pads (100–103) select the bottom-keyboard sound.
- Pads and knobs live on the MPK only. Pad notes and knob CCs are consumed by padmap, not forwarded.
- Engines are single instances. Two keyboards on the same engine share one preset.

## 2. Control plane

```mermaid
flowchart TB
  UI["Phone / browser<br/>web/app.js"] -- "HTTP JSON :8080" --> API["padmap.py HTTP handler"]
  PADS["MPK pads + knobs"] -- "note 100–107, CC1, CC5" --> CB["padmap MIDI callback"]
  API --> CORE["activate_pad / apply settings"]
  CB --> CORE
  CORE -- "JSON-RPC :8999<br/>loadPreset, setParameters" --> PT["Pianoteq"]
  CORE -- "MIDI CC ch1<br/>CC7, CC70–78, CC1/65/80…" --> SB["setBfree"]
  CORE -- "Program Change + CC7" --> FL["fluidsynth"]
  CORE -- "Program Change + CC7" --> BR["bristol"]
  CORE -- "OSC/UDP /load_xiz + CC7" --> ZY["ZynAddSubFX"]
  CORE -- "atomic write" --> CFG[("config.json")]
```

| Engine | Preset select | Volume | Tone control |
|---|---|---|---|
| Pianoteq | JSON-RPC `loadPreset(name)` | JSON-RPC `volume` (normalized) | JSON-RPC `setParameters` |
| setBfree | none (one organ) | CC7 | CC only (drawbars, Leslie, perc, vibrato, overdrive) |
| fluidsynth | Program Change (GM number) | CC7 | — |
| bristol | Program Change (memory number) | CC7 | — |
| ZynAddSubFX | OSC `/load_xiz 0 <path>` | CC7 | — |

## 3. Pad switch sequence

```mermaid
sequenceDiagram
  participant U as Pad / web tap
  participant P as padmap
  participant E as Engine
  U->>P: activate pad
  P->>E: all-notes-off (if engine type changed)
  P->>E: load preset (async)
  P->>E: volume = dial × preset gain
  Note over E: preset load finishes later<br/>and resets volume / reverb
  P->>E: re-assert at 0.35 s
  P->>E: re-assert at 0.9 s
  P->>E: re-assert at 1.8 s
  P->>E: re-assert at 3.2 s
```

- Pianoteq resets volume ~0.25 s after `loadPreset` returns. bristol ~1.5 s after Program Change.
- Fix: timed re-asserts, cancelled by a generation counter when a newer switch arrives.
- Volume uses `_vol_gen`. Pianoteq reverb/tone uses `_pt_gen`. Separate, so a fade cannot cancel tone.
- setBfree, Zyn, fluidsynth keep their state. No re-assert needed for them.

## 4. Boot order

```mermaid
flowchart TB
  J["jack.service<br/>/etc/jackdrc"] --> PTS["pianoteq9.service"]
  J --> SBS["setbfree.service"]
  J --> FLS["fluidr3.service"]
  J --> ZYS["zyn.service"]
  J --> BRS["bristol.service<br/>Xvfb :99 + startBristol"]
  PTS --> PMS["padmap.service"]
  J --> PMS
  NM["NetworkManager"] --> WF["wifi-fallback.service<br/>AP if no WiFi in 45 s"]
```

- All engine units `BindsTo=jack.service`. Restart JACK → engines restart.
- padmap waits 6 s at start, loads both keyboards' presets, applies volume + tone.
- padmap polls JACK every 8 s and connects only missing links.
- HTTP server binds ~15 s after padmap starts (JACK client init).

## 5. File structure

| Repo path | Device path | Role |
|---|---|---|
| `bin/padmap.py` | `~/.local/bin/padmap.py` | Router, HTTP API, connection watcher |
| `web/index.html` `styles.css` `app.js` | `~/.local/bin/web/` | Control panel. No build step, no CDN |
| `config/config.example.json` | `~/.config/pianoteq-pad/config.json` | Pads, volumes, per-preset settings |
| `config/jackdrc` | `/etc/jackdrc` | JACK command line |
| `config/sysctl-99-audio-rt.conf` | `/etc/sysctl.d/99-audio-rt.conf` | Dirty-page writeback tuning |
| `config/journald-99-audio-rt.conf` | `/etc/systemd/journald.conf.d/99-audio-rt.conf` | Logs in RAM |
| `config/amidiminder.rules` | `/etc/amidiminder.rules` | Block ALSA-seq auto-connect |
| `config/pisound.conf` | `/usr/local/etc/pisound.conf` | Pisound button bindings |
| `scripts/zyn-start.sh` | `/usr/local/bin/zyn-start.sh` | Start Zyn, write OSC port to `/tmp/zyn-osc-port` |
| `scripts/bristol-start.sh` | `/usr/local/bin/bristol-start.sh` | Xvfb + bristol + audio connect |
| `scripts/wifi-fallback.sh` | `/usr/local/bin/wifi-fallback.sh` | Hotspot fallback |
| `systemd/*.service` | `/etc/systemd/system/` | One unit per engine + padmap + wifi-fallback |
| `CLAUDE.md` | `~/CLAUDE.md` | Full engineering log, every gotcha |
| `docs/notes/` | — | Short write-ups of bugs found and why fixes work |
| `.claude/skills/patchbox-keys/` | — | Claude Code skill for working on this project |

`config.json` keys:

- `akai_pad`, `casio_pad` — active pad note per keyboard
- `akai_vol`, `casio_vol` — knob level, 0–127
- `pads` — note → `{type, preset, name}`
- `preset_gains` — `type:preset` → level trim, 0–200 %
- `preset_reverb` — Pianoteq reverb override, 0–100. Absent = preset default
- `preset_params` — Pianoteq tone overrides, param id → 0–100. Absent = preset default
- `preset_organ` — drawbars `[9 × 0–8]` + Leslie, percussion, vibrato, overdrive

Per-preset settings key on the sound, not the pad slot. Move a sound to another pad, settings follow.

## 6. Audio processing

- Sample rate: 48 kHz
- Buffer: 128 frames, 2 periods → 2.67 ms per period, ~5.3 ms output latency
- 64 frames xruns under Pianoteq polyphony on the Pi 4
- JACK runs realtime, priority 95, ALSA backend on `hw:pisound`
- Internal sample format: 32-bit float. Pisound converters: 24-bit
- No mixer stage. Each engine sums into `system:playback_1/2` inside JACK
- Level per keyboard = knob (0–127) × preset gain (0–200 %)

Xrun causes found and fixes:

- SD-card writes stall the kernel → writeback interval 30 s, journald in RAM, config saves debounced 2 s
- MODEP `mod-host` ate 88 % CPU → all modep services masked
- fluidsynth `synth.cpu-cores=2` spawned non-realtime threads → set to 1
- Blind `jack_connect` every poll churned the graph lock → connect only missing links
- jalv not realtime → `chrt --rr 79`
- Under-voltage (`vcgencmd get_throttled` ≠ `0x0`) crashes the Pi → needs a real 5 V / 3 A supply

## 7. Engines and formats

### Pianoteq 9 — physical modelling

- No samples. Sound is computed from a model of strings, hammers, soundboard
- Binary: `/opt/Pianoteq 9/Pianoteq 9`, run `--headless --serve 127.0.0.1:8999`
- Presets are parameter sets, addressed by name. Model codes: `W1`/`W2` = Wurlitzer, `MKI`/`MKII` = Rhodes
- Instrument packs are licensed individually. Catalog shows only `license_status == ok`
- Control: JSON-RPC over HTTP. Methods used: `loadPreset`, `getListOfPresets`, `getInfo`, `getParameters`, `setParameters`
- Parameter writes: `normalized_value` (0–1) for most. `text` for reverb switch and mix (`"-30.0"` dB)
- Ignores CC7. MIDI mapping is "Minimalistic". Volume goes through JSON-RPC
- Prefs: `listen-all="0"` (required, else it grabs keyboards directly), `voices=24`, `voices_thresh=70`
- Physical-model params (hammer, resonance, string length) are locked on this license tier
- Needs `sleep infinity |` on stdin or it exits

### setBfree — tonewheel organ synthesis

- Format: LV2 plugin `http://gareus.org/oss/lv2/b_synth`, hosted by `jalv`
- Models Hammond B3 tonewheels, percussion, scanner vibrato, overdrive, Leslie rotary speaker
- Control: MIDI CC, channel 1. Program Change is ignored by the LV2 build
- Drawbars: CC70–78, inverse. `CC = round((8 − d) / 8 × 127)`
- Leslie CC1 (0 stop, 64 slow, 127 fast). Percussion CC80/81/82. Overdrive CC65. Vibrato CC31 + CC92
- Reverb CC91 misbehaves. Not exposed

### fluidsynth + FluidR3 GM — sample playback

- Format: SoundFont 2 (`.sf2`). `/usr/share/sounds/sf2/FluidR3_GM.sf2`, 148 MB, apt package `fluid-soundfont-gm`
- Recorded samples mapped across the keyboard, General MIDI program numbers
- Used for strings: Violin 40, Viola 41, Cello 42, Tremolo 44, Pizzicato 45, Harp 46, Ensemble 48, Slow Strings 49
- Runs `-a jack -m jack`. JACK MIDI only, so keyboards cannot auto-connect to it
- Polyphony 32, one CPU core

### ZynAddSubFX — additive / subtractive / pad synthesis

- Format: `.xiz` instrument files (gzip XML) in `/usr/share/zynaddsubfx/banks/`
- Banks shown: Strings, Choir and Voice, Pads, Brass, Guitar, Misc
- Control: OSC over UDP. Port is random per start, written to `/tmp/zyn-osc-port`
- Load: `/load_xiz <int part> <string path>`. Verify: `/part0/Pname`
- OSC strings: one null terminator, padded to 4 bytes

### bristol — vintage synth emulation

- Models the ARP Odyssey circuit: oscillators, sync, resonant low-pass filter
- 8 factory memories (1, 11–15, 21, 88) in `/usr/share/bristol/memory/odyssey/`, selected by Program Change
- Engine only starts when its GUI connects → runs under Xvfb display `:99`
- Does not auto-connect audio. padmap and the start script wire it to playback
- Output is hot. Presets carry a 42 % gain trim

### Protocol summary

| Protocol | Used for |
|---|---|
| JACK MIDI | Keyboards → padmap → engines |
| MIDI CC | Volume (CC7), all setBfree controls, MPK knobs (CC1, CC5) |
| MIDI Program Change | fluidsynth and bristol preset select |
| JSON-RPC / HTTP | Pianoteq presets and parameters |
| OSC / UDP | ZynAddSubFX instrument load |
| HTTP JSON | Web UI ↔ padmap |
| SysEx | One-time MPK pad remap to notes 100–107 (stored in MPK flash) |

## 8. Rebuild checklist

- Flash Patchbox OS. Run Pisound setup
- `sudo apt install setbfree jalv fluidsynth fluid-soundfont-gm zynaddsubfx bristol xvfb python3-rtmidi jackd2 jack-capture`
- Install Pianoteq 9 to `/opt/Pianoteq 9/` from the Modartt account. Activate the license
- Set Pianoteq prefs: `listen-all="0"`, `voices=24`, `voices_thresh=70`, MIDI mapping "Minimalistic"
- Copy files per the table in section 5. `chmod +x` the scripts and `/etc/jackdrc`
- Mask `modep-*` services and the user `fluidsynth.service`
- Recreate the hotspot:
  `nmcli con add type wifi ifname wlan0 con-name pb-hotspot ssid patchbox mode ap ipv4.method shared ipv4.addresses 172.24.1.1/24 wifi-sec.key-mgmt wpa-psk wifi-sec.psk '<password>'`
- `sudo systemctl daemon-reload && sudo systemctl enable --now jack pianoteq9 setbfree fluidr3 zyn bristol padmap wifi-fallback`
- New bottom keyboard: add its `jack_lsp -A` alias keyword to `_find_capture_port()` in `padmap.py`
- Pi 5: confirm Pisound support with Blokas first. Use a 5 V / 5 A supply

Not in this repo:

- Pianoteq binary and license key
- Hotspot password
- MPK remap script (lost; the remap persists in MPK flash program 1; redo with the Akai MPK Mini editor if it ever resets)
