# patchOS — Pisound Sound Pedal

This machine is a **Raspberry Pi guitar/sound pedal** built on a **Pisound HAT**
(Blokas) running **PatchBox OS**. It is a headless, single-purpose audio device:
audio + MIDI in, real-time DSP, audio out — controlled mostly by the Pisound's
single hardware button.

## Hardware

- **Board:** Raspberry Pi, `aarch64`, hostname `patchbox`
- **Audio HAT:** Pisound (`card 3`, ALSA id `pisound`) — stereo analog audio I/O +
  DIN MIDI in/out + a physical button and knob
- Onboard audio (`vc4hdmi0/1`, `Headphones`) exists but is **not** the audio path;
  the Pisound is the pedal's sound card.
- User `patch` is in the `audio`, `jack`, `gpio`, `i2c`, `spi`, `input` groups.

## OS & audio stack

- **OS:** PatchBox OS on Debian 12 (bookworm), kernel `6.6.20+rpt-rpi-v8`
- **Audio:** JACK is the central server (`jack.service`), with PipeWire bridging.
  ALSA underneath. Default: **48 kHz**, **128-sample** blocks, **2 periods**
  (~5.3 ms latency). Buffer is set in **`/etc/jackdrc`** (`-p 128 -n 2`), which
  `jack.service` execs directly — edit there (sudo) to change latency. 128 is
  the stable sweet spot for Pianoteq; 64 causes xruns under polyphonic play.
  After editing jackdrc, restart: `jack` → `pianoteq9` → `setbfree` → `padmap`.
  Watch for xruns with `journalctl -u jack.service | grep -i xrun`.
- Check the JACK server with `jack_control status`; JACK MIDI with `jack_lsp -c`.

## Patchbox modules

PatchBox runs one "module" at a time, selected via the `patchbox` CLI.
Installed/imported modules: **puredata**, **modep**, **orac**.
Current active module: **none** (`/etc/patchbox-active-module` is empty).
Manage with `patchbox module list` / `patchbox module activate <name>`.

## The Pisound button (primary UI)

Button actions are configured in **`/usr/local/etc/pisound.conf`**, mapping
click-counts and hold-durations to scripts in
`/usr/local/pisound/scripts/pisound-btn/`. Current bindings:

- **1 click** → start Pure Data   - **2 clicks** → stop Pure Data
- **hold 1s** → toggle Bluetooth discoverable
- **hold 3s** → toggle WiFi hotspot   - **hold 5s** → shutdown

Daemon: `pisound-btn.service`. Backups in `/usr/local/pisound-ctl-backups/`.

## Active synth stack (set up 2026-07-04)

FluidSynth was replaced with **Pianoteq 9** (physical-modeling piano) +
**setBfree** (Hammond B3 organ). Three systemd services manage everything.

### Pianoteq 9 (`pianoteq9.service`)

- **Binary:** `/opt/Pianoteq 9/Pianoteq 9`
- **Mode:** headless JACK client + JSON-RPC API server
- **Service flags:** `--headless --serve 127.0.0.1:8999` (no `--preset` — padmap
  applies the saved preset on startup via RPC)
- **Audio:** JACK client → `system:playback_1/2` (Pisound output)
- **MIDI:** JACK MIDI port `Pianoteq:midi_in` ← `padmap_piano:padmap_piano`
- **JSON-RPC:** `POST http://127.0.0.1:8999/jsonrpc`; key methods:
  `loadPreset(name)`, `getListOfPresets()`, `getInfo()`, `setParameters()`
- **Prefs:** `~/.config/Modartt/Pianoteq92.prefs` — `voices=24`,
  `voices_thresh=70` (shed early to avoid xruns under heavy chords)
- **stdin trick:** `sleep infinity | Pianoteq 9 --headless …` keeps stdin pipe
  open; without it Pianoteq exits immediately on EOF from the terminal.
- Restart: `sudo systemctl restart pianoteq9`

### setBfree Hammond organ (`setbfree.service`)

- **Engine:** jalv (LV2 host) running `http://gareus.org/oss/lv2/b_synth`
- **LV2_PATH:** includes `/var/modep/lv2`
- **Audio:** JACK ports `setBfree:outL/R` → `system:playback_1/2`
- **MIDI:** JACK MIDI port `setBfree:control` ← `padmap_organ:padmap_organ`
- **RT priority:** jalv started with `chrt --rr 79` for real-time scheduling
- **Note:** jalv also needs `sleep infinity |` to keep stdin open
- Restart: `sudo systemctl restart setbfree`

### FluidR3 GM sampler (`fluidr3.service`)

Sampled orchestral instruments — added for a realistic **violin** (ZynAddSubFX
only has thin synth violins).

- **Engine:** `fluidsynth -is -a jack -m jack` with `/usr/share/sounds/sf2/FluidR3_GM.sf2`
- **JACK ports:** MIDI in `fluidr3:midi_00`; audio `fluidr3:left/right`
  (auto-connected to `system:playback` via `audio.jack.autoconnect=1`)
- **MIDI is JACK-only** (`-m jack`) — it deliberately does NOT open an ALSA-seq
  port, so keyboards can't auto-grab it (the old FluidSynth bug). See
  [[project_fluidsynth_disabled]].
- **Instruments** exposed in the web UI catalog are the strings family, selected
  by **GM Program Change** (the pad's `preset` is the program number):
  Violin 40, Viola 41, Cello 42, Tremolo 44, Pizzicato 45, Harp 46,
  String Ensemble 48, Slow Strings 49.
- **`synth.cpu-cores=1` is important** — `cpu-cores=2` spawns non-RT worker
  threads that caused ~4× more xruns (50 vs 11 per 12 s). Polyphony 32.
- Volume: responds to **CC7** like setBfree/Zyn.
- Restart: `sudo systemctl restart fluidr3`

### bristol ARP Odyssey (`bristol.service`)

Vintage synth emulation for the Herbie Hancock / Head Hunters lead. bristol models
the **actual ARP Odyssey** (it also has `-mini` Mini Moog, `-rhodes`, `-b3`,
`-arp2600`, `-prophet` — effectively Herbie's whole rig).

- **Launcher:** `/usr/local/bin/bristol-start.sh` → `startBristol -odyssey -jack
  -register bristolody -voices 6 -gain 2`
- **Needs a virtual X display.** bristol's engine only instantiates an emulation
  when its GUI (`brighton`) connects over TCP, so the script runs **Xvfb on :99**.
  Engine-only (`-gui`, meaning *don't* start the GUI) registers no JACK ports.
  Both idle cheaply — measured ~4–6 xruns/15 s, same as baseline.
- **JACK ports:** `bristolody:out_left/out_right`, `bristolody:midi_in`
- **No audio auto-connect.** Unlike zyn/fluidr3, bristol does NOT wire its own
  output to `system:playback` — without that it plays silently. Both the start
  script and padmap's connection watcher now maintain
  `bristolody:out_left/right → system:playback_1/2`.
- **Patches:** 8 factory memories (1, 11–15, 21, 88) in
  `/usr/share/bristol/memory/odyssey/`, selected by **Program Change** — the
  pad's `preset` is the memory number.
- **It is HOT.** Even at `-gain 2` the patches clip at unity, so the bristol
  presets are seeded to a **42 % per-preset gain** (see `preset_gains`).
- **Gotcha:** loading a memory is **asynchronous and resets the patch volume**, so
  a Program Change would wipe our CC7. `activate_pad` therefore re-applies the
  level ~1.8 s after the program change. Without that it clips (or goes silent).
- Volume: responds to **CC7**.
- Restart: `sudo systemctl restart bristol`

### padmap — pad switcher + web UI (`padmap.service`)

The central controller: intercepts MIDI from all keyboards, routes to the active
instrument, and serves the web control panel.

- **Script:** `/home/patch/.local/bin/padmap.py` (python3-rtmidi, JACK API)
- **Config:** `~/.config/pianoteq-pad/config.json` (atomic write on every change)
- **Web UI:** `http://patchbox.local:8080` / `http://192.168.0.59:8080` /
  `http://172.24.1.1:8080` (hotspot)
- **Web assets:** plain HTML/CSS/JS in **`~/.local/bin/web/`**
  (`index.html`, `styles.css`, `app.js`) — no framework, no build step, no CDN, so
  it works offline on the field hotspot. padmap serves them via `read_static()`,
  which **caches each file in RAM by mtime** (a page load costs no SD reads after
  the first hit) and blocks path traversal. `Cache-Control: no-cache` on all static files. Editing a web file just needs a browser
  refresh (mtime changes → cache reloads); no padmap restart required.
- **Layout:** pads *select* the sound (tap to activate, ✎ to assign); a **control
  card below each keyboard's grid** shows the active sound with **large touch
  sliders** — full-width Volume, plus (Pianoteq only) a big Reverb slider with
  **Auto (preset)** / **Dry / Off** buttons. The 6 s auto-refresh is suppressed
  while a slider is being dragged or the assign sheet is open, so it never yanks a
  control mid-adjust. To trim a non-active sound, tap it first (trims follow the
  sound, so this is lossless).

**JACK MIDI topology** (pure JACK, no ALSA-seq routing):
```
system:midi_capture (MPK)        ──►  padmap_akai:padmap_akai
system:midi_capture (KeyStudio)  ──►  padmap_casio:padmap_casio
                                      (padmap.py routes by active pad)
padmap_piano    ──►  Pianoteq:midi_in
padmap_organ    ──►  setBfree:control
padmap_fluid    ──►  fluidr3:midi_00
padmap_zyn      ──►  zynaddsubfx:midi_input
padmap_bristol  ──►  bristolody:midi_in
```
A background thread checks connections every 8 s and calls `jack_connect`
only when a connection is actually missing (avoids the xruns that batching
26 blind jack calls every 15s caused). Uses `rtmidi.API_UNIX_JACK` so the
virtual ports appear directly in JACK (not ALSA-seq).

**Hardware keyboards are matched by JACK alias keyword** in `_find_capture_port()`:
the **top/Akai** keyboard is whatever `system:midi_capture_*` alias contains `MPK`;
the **bottom** keyboard matches `KeyStudio` **or** `CASIO` (the original Casio was
swapped for a **KeyStudio** USB controller — either name works, so reconnecting the
Casio still lands on the bottom path). To add/swap a bottom keyboard, run
`jack_lsp -A | grep -i midi_capture` to read its alias and add the keyword to that
`_find_capture_port(...)` call. Everything downstream keys off "casio", so a new
bottom keyboard needs no other change.

**Pad layout** (MPK pads remapped to notes 100–107 via SysEx):
| Row | Notes | Default |
|-----|-------|---------|
| Top (pads 5–8) | 104 105 106 107 | Rhodes / Wurlitzer / Clavinet / Steinway |
| Bottom (pads 1–4) | 100 101 102 103 | Organ / — / — / — |

On a pad press: if switching instrument type (piano↔organ), sends all-notes-off
to the outgoing instrument; then calls `loadPreset` via JSON-RPC (Pianoteq) or
just reroutes MIDI (setBfree — no preset concept needed).

**Volume knobs (both live on the Akai/MPK):**
- **Top knob = CC1** → Akai (upper) volume
- **2nd knob = CC5** → Casio (lower) volume

Each knob sets the volume of whichever engine that keyboard currently plays.
Pianoteq ignores CC7 (its MIDI map is "Minimalistic"), so its volume is set via
JSON-RPC `setParameters` on the `volume` param (normalized `cc/127`); setBfree and
Zyn take **CC7** channel volume directly. Levels are stored per keyboard
(`akai_vol`/`casio_vol` in config.json), re-applied on pad switch and at startup,
and persisted **debounced** (2 s after the knob stops — never per-tick, to avoid
the SD-write storm that causes xruns).

**Per-preset level trim:** each assigned pad has a level slider (0–200 %, default
100) in the web UI. It is stored in `preset_gains` keyed by **`type:preset`** —
i.e. against the *sound*, not the pad slot — so moving an instrument to a
different pad carries its trim with it. Final level = **dial × gain/100**, so the
Akai/Casio knobs still scale everything on top. `POST /api/gain {pad, gain}`.

**Volume must be re-asserted after a preset switch.** Some engines reset their own
volume when a preset finishes loading, and that load is **asynchronous** —
measured: **Pianoteq clobbers it ~0.25 s after `loadPreset` returns** (the preset
carries its own stored volume, e.g. 0.727), and **bristol ~1.5 s** after a memory
change. Setting the level once at switch time loses that race, so a pad would
sometimes play at the patch's own (loud) level — and pressing the same pad again
"fixed" it. `_reapply_volume_later()` therefore re-sends the level at
**0.35 / 0.9 / 1.8 / 3.2 s** after every switch, guarded by a generation counter
so a newer switch — or a triple-tap fade — supersedes it. Zyn and FluidR3 do
*not* reset (CC7 survives), but they get the same treatment harmlessly.

**Per-preset reverb (Pianoteq only):** the active Pianoteq sound's control card
has a big **Reverb** slider (0–100 %) with **Auto (preset)** / **Dry / Off**
buttons, stored in `preset_reverb`
keyed by `type:preset` (follows the sound between pads, like `preset_gains`).
`POST /api/reverb {pad, reverb}` — `reverb: null` clears the override.
- **Auto (key absent)** = leave the preset's own authored reverb alone
  (`loadPreset` restores it anyway). This is the default; nothing is overridden
  until you touch the slider.
- **0 %** → `reverb_switch = Off` (fully dry). **1–100 %** → `reverb_switch = On`
  with `reverb_mix` mapped linearly to **−40…0 dB** (so **55 % ≈ the factory
  −18 dB**). Written via JSON-RPC `setParameters` using the `text` field
  (`{"id":"reverb_mix","text":"-30.0"}`); the numeric/`normalizedValue` forms are
  ignored for these params.
- Clearing to Auto on the active pad re-runs `activate_pad` (reloads the preset)
  so the authored reverb comes back.

**Per-preset tone params (Pianoteq only):** the active Pianoteq card also has a
collapsible **Tone** panel with big sliders for the broadly-useful, *unlocked*
params — **Dynamics, Condition, Stereo Width, Damper/Pedal/Key-release Noise**
(`PIANOTEQ_TONE`). Stored in `preset_params` `{key: {param_id: 0-100}}`; absent
id = Auto (slider sits at the preset's authored value). `POST /api/pianoteq_param
{pad, id, value|null}`; `GET /api/pianoteq_params` returns the loaded preset name
and, for each allowlisted param **present AND unlocked** on it, the live
normalized value / display text / unit.
- **Uniform mechanism:** any param is driven by its `normalized_value` (0-1 =
  slider/100); the label shows the engine's own `text`+`unit` read back. So one
  slider type works for everything and no per-param range table is needed.
- **Dynamic filter:** physical-modeling params (hammer hardness, sympathetic
  resonance, string length, unison, impedance, duplex, blooming…) are **locked**
  on this Stage/Standard license, so they're filtered out — the panel only shows
  what actually works. If the license is ever upgraded they appear automatically.
- Skipped deliberately: the effect rack (`effect_N_param_M` — meaning shifts per
  preset), `diapason` (detunes the whole instrument), pedals, mics, bounce, NFX.

**Shared Pianoteq engine — the `_pt_loaded` rule.** There is ONE Pianoteq
instance; if both keyboards are on Pianoteq pads they play the *same* loaded
preset (whichever was activated last — `_pt_loaded`, set in `load_preset_async`).
So all Pianoteq overrides (reverb + tone) are applied by `_apply_pianoteq_for()`
**only when that keyboard's active preset == `_pt_loaded`** — otherwise editing
one preset's settings would bleed onto the other's live sound. Non-loaded pads
just store their overrides (pushed when they next become loaded). **Any future
Pianoteq control must obey this gate.** The web UI mirrors it: the Tone panel
renders only in the card whose preset is loaded; the other says "tap to load".

**Consolidated re-apply.** Reverb + tone go out in **one** `setParameters` call
(mixing `text` entries for reverb and `normalized_value` entries for tone), and
are re-asserted at 0.35/0.9/1.8/3.2 s after a switch via `_reapply_pianoteq_later`
with its **own** generation counter **`_pt_gen`** (not `_vol_gen`) — so a
triple-tap fade, which bumps `_vol_gen` to cancel volume re-applies, never wipes
Pianoteq settings. Verified: override wins the async-load race; the two-Pianoteq
gate holds; triple-tapped pad keeps its tone.

**Hammond organ tone (setBfree).** The organ control card has a full Hammond
panel: nine **drawbars** (vertical sliders, 0–8, brown/white/black), a row of
quick **registration presets**, and segmented controls for **Leslie**
(Stop/Slow/Fast), **Percussion** (on/off, volume soft/norm, decay fast/slow),
**Vibrato/Chorus** (Off/V1–V3/C1–C3), and **Overdrive**. Stored in
`preset_organ` `{key: {field: value}}`; unset fields fall back to `ORGAN_DEFAULT`,
so the organ is always deterministic (no ghost state from a previous pad — setBfree
never resets itself). `POST /api/organ {pad, field, value}`; applied by
`_apply_organ_for()` on organ-pad activation and at startup (no re-apply worker —
setBfree doesn't clobber). **Everything is MIDI CC on channel 1** via `organ_out`.
- **CRITICAL — CC only, never Program Change.** The jalv-hosted **b_synth LV2 does
  NOT honor Program Change** — the `.pgm` program table is a *standalone*-`setBfree`
  feature, so PCs to the LV2 are silently ignored. (An earlier version sent PCs for
  the effects → every effect button did nothing; *that was the bug.*) CC **does**
  reach the plugin, which is why the drawbars always worked. The default CC→function
  map is from `setBfree -d`.
- **Drawbars = CC 70–78**, quantized to 9 positions and **INVERSE** (fader-style):
  `CC = round((8−d)/8 × 127)`, so CC 0 = drawbar OUT/loud, 127 = off. *Verified:
  all-out RMS 434 vs all-in 12; drawbars scale proportionally.*
- **Effects (`ORGAN_CC`):** Leslie = CC1 (stop 0 / slow 64 / fast 127; *0 = stopped
  verified, >0 rotates*); Percussion enable = CC80 (0/127, *verified*); perc volume =
  CC81 (soft 127 / norm 0); perc decay = CC82 (fast 0 / slow 127); Overdrive = CC65
  (0/127, *verified — crest drops when on*); Vibrato = upper on/off CC31 (0/127) +
  type knob CC92 (6 zones: V1≈10 … C3≈116). Binary functions are 0=off / 127=on.
- **Dropped Reverb:** `reverb.mix` via CC91 misbehaves on this build (CC 127 ≈
  silent, and higher = *less* output) — unreliable, and not a signature Hammond
  control, so it's not exposed.
- Not individually audio-verified (crude capture metrics; but they use the
  documented CC functions and the CC path is proven): perc volume/decay direction,
  vibrato type zones, Leslie slow-vs-fast *rate*. If a sub-toggle feels inverted,
  flip the two values in `ORGAN_CC`.

**Triple-tap fade-in (upper pads):** triple-tapping an upper pad (≤0.6 s between
taps) activates that preset *and* arms a fade — the Akai keyboard is silenced
immediately and, from the first note played, ramps 0 → dial volume over
**10 s** (`FADE_SECONDS`). A single tap is unaffected (plays at full volume). The
fade is cancelled by turning the Akai volume dial, switching presets, or another
triple-tap. Implemented with a generation counter so a stale fade thread stops
when superseded.

**HTTP API:** `GET /api/state`, `GET /api/catalog`, `GET /api/pianoteq_params`;
`POST /api/activate {pad}`, `POST /api/assign {pad, type, preset, name}`,
`POST /api/gain {pad, gain}`, `POST /api/reverb {pad, reverb|null}`,
`POST /api/pianoteq_param {pad, id, value|null}`,
`POST /api/organ {pad, field, value}` (field ∈ `ORGAN_FIELDS`), `POST /api/variant {preset}`.

Restart: `sudo systemctl restart padmap`

## WiFi hotspot fallback (`wifi-fallback.service`)

If the Pi can't join a known WiFi network at boot, it starts its own access point
so the padmap web UI stays reachable in the field (no router needed).

- **Script:** `/usr/local/bin/wifi-fallback.sh` (oneshot, `After=NetworkManager`)
- **Logic:** wait up to 45 s for `wlan0` to connect to a saved network; if it
  doesn't, run `nmcli con up pb-hotspot`. If WiFi *does* connect, it does nothing.
- **Hotspot:** NetworkManager profile `pb-hotspot` — SSID **`patchbox`**,
  password stored in the NM profile (not in this repo; set with
  `nmcli con modify pb-hotspot wifi-sec.psk '<yourpw>'`), AP mode,
  `ipv4.method=shared` at **172.24.1.1/24** (NM runs its own dnsmasq for DHCP).
- **Web UI on the hotspot:** `http://172.24.1.1:8080` (padmap binds `0.0.0.0`).
- Once the hotspot is up it stays up until reboot (it won't yank you off mid-edit
  if home WiFi reappears). The Pisound button 3 s hold still toggles it manually.
- Test the decision without switching networks:
  `sudo TIMEOUT=5 DRYRUN=1 /usr/local/bin/wifi-fallback.sh`
- Note: NetworkManager is the live network stack. The legacy
  `pisound-btn/enable_wifi_hotspot.sh` uses hostapd/dhcpcd (both inactive) — use
  `nmcli con up pb-hotspot` instead.

## MIDI routing (amidiminder)

amidiminder's role is now minimal — JACK MIDI routing handles everything.
Rules in `/etc/amidiminder.rules`:
- Block keyboards from ALSA-seq auto-connect (JACK is the active path)
- Block generic `RtMidi*` client names from auto-connecting

## MPK pad note remapping (one-time setup, persists in flash)

MPK pad notes were remapped via SysEx from factory defaults (44–51) to 100–107
so they sit above any keyboard note (MPK keys top out at 84 with OCT+). Written
to MPK flash **program 1**; retained across power cycles as long as program 1 is
selected. The original remap script lived in `/tmp` and is gone; if the MPK ever
resets, redo the pad notes with the Akai MPK Mini editor.

## Installed sound software

Pure Data (`pd`), SuperCollider, Audacity, Pianoteq 9 — desktop launchers in
`~/Desktop/*.desktop`. Pure Data settings: `~/.pdsettings` (JACK in/out, 48 kHz,
128-block, `-alsamidi -rt`). No user `.pd` patches on disk yet.

## MODEP — disabled

MODEP (modep-mod-host, modep-mod-ui, modep-amidithru, modep-browsepy) was
consuming ~88% CPU via a rogue `mod-host` JACK client, causing constant xruns.
All four modep services are now **stopped and disabled**. Do not re-enable them
while the Pianoteq+setBfree stack is active.

## RT audio tuning (applied 2026-07-05)

To eliminate xrun static in Pianoteq grand piano playback:
- **SD card write pressure** was causing periodic kernel IRQ latency spikes →
  xruns every 2–3 s. Fixed by:
  - `vm.dirty_writeback_centisecs=3000` / `vm.dirty_expire_centisecs=3000`
    in `/etc/sysctl.d/99-audio-rt.conf`
  - `journald Storage=volatile` in
    `/etc/systemd/journald.conf.d/99-audio-rt.conf` (logs in RAM only;
    cleared on reboot — check `journalctl -u jack.service` won't persist)
- **jalv** (setBfree) started with `chrt --rr 79` for real-time scheduling
- **Pianoteq voices** capped (now 24, voices_thresh 70)

## Working on this device — notes

- This is **not a git repo** and is a live audio appliance. Changes to
  `/usr/local/etc/pisound.conf`, the button scripts, or JACK settings affect the
  pedal's real-time behavior — back up before editing (see backups dir above).
- Editing system files under `/usr/local/` and `/boot/firmware/` needs `sudo`.
- Pisound tooling lives in `/usr/local/pisound/` (`pisound-btn`, `pisound-config`,
  scripts) and `/usr/local/pisound-ctl/`. `pisound-config` is the setup TUI.
- After changing `pisound.conf`, restart: `sudo systemctl restart pisound-btn`.
- Pisound docs/README: `/usr/local/pisound/README.md`.
