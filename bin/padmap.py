#!/usr/bin/env python3
"""
padmap — dual keyboard instrument router + web UI (:8080)

AKAI MPK (top pads 104-107)  → controls Akai keyboard sound
CASIO keyboard (bottom pads 100-103) → controls Casio keyboard sound
Both keyboards play simultaneously through independent instrument paths.

JACK topology:
  system:midi_capture (MPK)   → padmap_akai:padmap_akai
  system:midi_capture (CASIO) → padmap_casio:padmap_casio
  padmap_piano:padmap_piano   → Pianoteq:midi_in
  padmap_organ:padmap_organ   → setBfree:control
  padmap_zyn:padmap_zyn       → zynaddsubfx:midi_input
"""

import json, os, socket, struct, subprocess, threading, time, glob
from http.server import HTTPServer, BaseHTTPRequestHandler
import rtmidi

CONFIG_DIR  = os.path.expanduser("~/.config/pianoteq-pad")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
PIANOTEQ_ADDR = ("127.0.0.1", 8999)
ZYN_PORT_FILE = "/tmp/zyn-osc-port"
ZYN_BANK_DIR  = "/usr/share/zynaddsubfx/banks"

AKAI_PADS  = set(range(104, 108))   # top row  → Akai keyboard sound
CASIO_PADS = set(range(100, 104))   # bottom row → Casio keyboard sound
PAD_NOTES  = AKAI_PADS | CASIO_PADS

# FluidR3 GM sampled instruments (fluidr3.service). "preset" = GM program number,
# selected by sending a Program Change to fluidr3. Focused on the strings family.
FLUID_INSTRUMENTS = [
    ("Violin",            40, "solo strings"),
    ("Viola",             41, "solo strings"),
    ("Cello",             42, "solo strings"),
    ("String Ensemble",   48, "orchestral"),
    ("Slow Strings",      49, "orchestral"),
    ("Tremolo Strings",   44, "orchestral"),
    ("Pizzicato Strings", 45, "plucked"),
    ("Orchestral Harp",   46, "plucked"),
]

# Akai knobs → per-keyboard volume. Each sends CC7 (channel volume) to whichever
# engine that keyboard currently plays, so it works for Pianoteq/setBfree/Zyn alike.
# bristol ARP Odyssey (bristol.service). "preset" = memory number, selected by
# Program Change. The real ARP Odyssey model — Herbie's Head Hunters lead.
BRISTOL_MEMORIES = [
    ("ARP Odyssey 1",  1),
    ("ARP Odyssey 11", 11),
    ("ARP Odyssey 12", 12),
    ("ARP Odyssey 13", 13),
    ("ARP Odyssey 14", 14),
    ("ARP Odyssey 15", 15),
    ("ARP Odyssey 21", 21),
    ("ARP Odyssey 88", 88),
]

CC_VOL_AKAI  = 1   # top knob  → Akai (upper) volume
CC_VOL_CASIO = 5   # 2nd knob  → Casio (lower) volume

DEFAULT_CONFIG = {
    "akai_pad":  "107",
    "casio_pad": "100",
    "akai_vol":  100,
    "casio_vol": 100,
    # Per-preset level trim, percent (100 = unity). Keyed by "type:preset" so the
    # trim follows the SOUND, not the pad slot. Final level = dial × gain/100.
    "preset_gains": {},
    # Per-preset reverb override for Pianoteq, 0-100 (0 = dry). Keyed like
    # preset_gains. A key that is ABSENT means "Auto" — leave the preset's own
    # authored reverb untouched.
    "preset_reverb": {},
    # Per-preset Pianoteq tone params, {key: {param_id: 0-100}} (0-100 → normalized
    # 0-1). An absent id = "Auto". See PIANOTEQ_TONE for the exposed params.
    "preset_params": {},
    # Per-preset Hammond organ registration + effects, {key: {field: value}}.
    # Unset fields fall back to ORGAN_DEFAULT. See ORGAN_FIELDS.
    "preset_organ": {},
    "pads": {
        # Akai top row — controls what Akai keyboard plays
        "107": {"type": "pianoteq", "preset": "",                  "name": "Piano"},
        "104": {"type": "pianoteq", "preset": "MKII Stage EP",     "name": "Rhodes"},
        "105": {"type": "pianoteq", "preset": "W2 Basic Stereo",   "name": "Wurlitzer"},
        "106": {"type": "pianoteq", "preset": "Clavinet D6 Stage", "name": "Clavinet"},
        # Casio bottom row — controls what Casio keyboard plays
        "100": {"type": "setbfree", "preset": "",                  "name": "Organ"},
        "101": {"type": None,       "preset": "",                  "name": ""},
        "102": {"type": None,       "preset": "",                  "name": ""},
        "103": {"type": None,       "preset": "",                  "name": ""},
    },
}

config = {}
_lock  = threading.Lock()


def load_config():
    global config
    os.makedirs(CONFIG_DIR, exist_ok=True)
    try:
        with open(CONFIG_PATH) as f:
            loaded = json.load(f)
        config = json.loads(json.dumps(DEFAULT_CONFIG))
        config["pads"].update(loaded.get("pads", {}))
        config["preset_gains"].update(loaded.get("preset_gains", {}))
        for key in ("akai_pad", "casio_pad", "akai_vol", "casio_vol"):
            if key in loaded:
                config[key] = loaded[key]
    except (FileNotFoundError, json.JSONDecodeError):
        config = json.loads(json.dumps(DEFAULT_CONFIG))


def save_config():
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(config, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


# ── Pianoteq JSON-RPC ────────────────────────────────────────────────────────

def pianoteq_rpc(method, params=None):
    body = json.dumps({
        "jsonrpc": "2.0", "method": method,
        "params": params or {}, "id": 1,
    }).encode()
    req = (
        b"POST /jsonrpc HTTP/1.0\r\nContent-Type: application/json\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    )
    try:
        with socket.create_connection(PIANOTEQ_ADDR, timeout=3) as s:
            s.sendall(req)
            data = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        return json.loads(data.split(b"\r\n\r\n", 1)[1])
    except Exception as e:
        return {"error": str(e)}


# The single shared Pianoteq engine's currently-loaded preset name. Set here so
# every load path (activate_pad, /api/variant, startup) funnels through it; used
# to gate per-preset Pianoteq overrides (see _apply_pianoteq_for).
_pt_loaded = None

def load_preset_async(preset_name):
    global _pt_loaded
    if preset_name:
        _pt_loaded = preset_name
        threading.Thread(
            target=pianoteq_rpc,
            args=("loadPreset",),
            kwargs={"params": {"name": preset_name}},
            daemon=True,
        ).start()


def get_preset_catalog():
    catalog = []

    # setBfree organ
    catalog.append({"name": "Hammond Organ", "bank": "Organ", "itype": "setbfree"})

    # FluidR3 GM sampled instruments — "preset" is the GM program number (as str).
    for name, prog, label in FLUID_INSTRUMENTS:
        catalog.append({"name": name, "bank": f"FluidR3 GM · {label}",
                        "itype": "fluid", "preset": str(prog)})

    # bristol ARP Odyssey memories — "preset" is the memory number (Program Change)
    for name, mem in BRISTOL_MEMORIES:
        catalog.append({"name": name, "bank": "bristol · ARP Odyssey",
                        "itype": "bristol", "preset": str(mem)})

    # ZynAddSubFX banks (show only key banks to keep list manageable)
    SHOW_BANKS = ["Strings", "Choir and Voice", "Pads", "Brass", "Guitar", "Misc"]
    for bank in SHOW_BANKS:
        bank_dir = os.path.join(ZYN_BANK_DIR, bank)
        if not os.path.isdir(bank_dir):
            continue
        for xiz in sorted(glob.glob(os.path.join(bank_dir, "*.xiz")))[:20]:
            name = os.path.basename(xiz)
            name = name[5:].replace(".xiz", "") if len(name) > 5 and name[:4].isdigit() else name.replace(".xiz", "")
            catalog.append({"name": name.strip(), "bank": f"Zyn / {bank}", "itype": "zyn", "path": xiz})

    # Pianoteq presets — Pianoteq names them by model code (W2, MKII, …), so tag
    # each with a real-instrument label that's shown AND searchable.
    # Only include LICENSED presets (license_status == "ok"); the rest are
    # demo-locked and won't actually play, which just clutters the picker.
    for p in pianoteq_rpc("getListOfPresets").get("result") or []:
        if isinstance(p, dict):
            if p.get("license_status") not in (None, "ok"):
                continue
            name = p.get("name", "")
        else:
            name = p
        catalog.append({"name": name, "bank": _pianoteq_label(name), "itype": "pianoteq"})

    return catalog


# Preset-name prefix → friendly instrument label (searchable + displayed).
# Longest prefixes first so "NY Steinway" wins over "Steinway".
PIANOTEQ_LABELS = [
    ("MKII",         "Rhodes Mark II · electric piano"),
    ("MKI",          "Rhodes Mark I · electric piano"),
    ("W2",           "Wurlitzer 200A · electric piano"),
    ("W1",           "Wurlitzer 120 · electric piano"),
    ("Pianet",       "Hohner Pianet · electric piano"),
    ("Electra",      "Electra Piano · electric piano"),
    ("Clavinet",     "Clavinet"),
    ("NY Steinway",  "Steinway D (New York) · grand piano"),
    ("HB Steinway",  "Steinway D (Hamburg) · grand piano"),
    ("Steinway",     "Steinway · grand piano"),
    ("C. Bechstein", "Bechstein · grand piano"),
    ("Bösendorfer",  "Bösendorfer · grand piano"),
    ("Blüthner",     "Blüthner · grand piano"),
    ("Grotrian",     "Grotrian · grand piano"),
    ("Petrof",       "Petrof · grand piano"),
    ("Shigeru",      "Shigeru Kawai · grand piano"),
    ("Steingraeber", "Steingraeber · grand piano"),
    ("Grand",        "grand piano"),
    ("Concert Harp", "Harp"),
    ("Celtic",       "Celtic Harp"),
    ("Vibraphone",   "Vibraphone · mallets"),
    ("Marimba",      "Marimba · mallets"),
    ("Xylophone",    "Xylophone · mallets"),
    ("Glockenspiel", "Glockenspiel · mallets"),
    ("Celesta",      "Celesta · mallets"),
    ("Kalimba",      "Kalimba"),
    ("Steel",        "Steel Drum"),
    ("Spacedrum",    "Spacedrum"),
    ("Tank",         "Tank Drum"),
    ("Hand",         "Handpan"),
    ("Toy",          "Toy Piano"),
]


def _pianoteq_label(name):
    for prefix, label in PIANOTEQ_LABELS:
        if name.startswith(prefix):
            return label
    return ""


# ── ZynAddSubFX OSC control ──────────────────────────────────────────────────

def _osc_str(s):
    """Encode an OSC string: one null terminator, then pad to a 4-byte boundary."""
    b = (s.encode() if isinstance(s, str) else s) + b'\x00'
    return b + b'\x00' * ((4 - len(b) % 4) % 4)


def _osc_message(path, *args):
    tags = ','
    vals = b''
    for a in args:
        if isinstance(a, str):
            tags += 's'
            vals += _osc_str(a)
        elif isinstance(a, bool):        # bool must precede int (bool is an int)
            tags += 'T' if a else 'F'
        elif isinstance(a, int):
            tags += 'i'
            vals += struct.pack('>i', a)
        elif isinstance(a, float):
            tags += 'f'
            vals += struct.pack('>f', a)
    return _osc_str(path) + _osc_str(tags) + vals


def zyn_load(xiz_path):
    # ZynAddSubFX 3.x OSC: /load_xiz <int part> <string path> (part 0 = channel 1).
    try:
        port = int(open(ZYN_PORT_FILE).read().strip())
        msg = _osc_message('/load_xiz', 0, xiz_path)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1)
        s.sendto(msg, ('127.0.0.1', port))
        s.close()
    except Exception:
        pass


# ── JACK MIDI ports ──────────────────────────────────────────────────────────

JACK = rtmidi.API_UNIX_JACK

akai_in   = rtmidi.MidiIn(JACK,  "padmap_akai")
casio_in  = rtmidi.MidiIn(JACK,  "padmap_casio")
piano_out = rtmidi.MidiOut(JACK, "padmap_piano")
organ_out = rtmidi.MidiOut(JACK, "padmap_organ")
zyn_out   = rtmidi.MidiOut(JACK, "padmap_zyn")
fluid_out = rtmidi.MidiOut(JACK, "padmap_fluid")
brist_out = rtmidi.MidiOut(JACK, "padmap_bristol")


def jrun(*args):
    subprocess.run(list(args), capture_output=True)


def _jack_connections():
    try:
        out = subprocess.run(['jack_lsp', '-c'], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return set()
    pairs, src = set(), None
    for line in out.splitlines():
        if line.startswith(' '):
            if src:
                pairs.add((src, line.strip()))
        else:
            src = line.strip()
    return pairs


def _jack_ports():
    """Set of all ports that currently exist in the JACK graph."""
    try:
        out = subprocess.run(['jack_lsp'], capture_output=True, text=True, timeout=3).stdout
        return {l.strip() for l in out.splitlines() if l.strip()}
    except Exception:
        return set()


def _find_capture_port(*keywords):
    """Return system:midi_capture_N whose JACK alias contains any of keywords
    (case-insensitive). Lets a keyboard be matched by several possible names."""
    try:
        out = subprocess.run(['jack_lsp', '-A'], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    cur = None
    for line in out.splitlines():
        if not line.startswith(' '):
            stripped = line.strip()
            cur = stripped if stripped.startswith('system:midi_capture_') else None
        elif cur and any(k.lower() in line.lower() for k in keywords):
            return cur
    return None


def maintain_connections():
    time.sleep(2)
    while True:
        try:
            active = _jack_connections()   # (src, dst) currently connected
            ports  = _jack_ports()         # all ports that exist right now

            wanted = [
                (_find_capture_port('MPK'),   "padmap_akai:padmap_akai"),
                # bottom keyboard: KeyStudio (current) or CASIO (if reconnected)
                (_find_capture_port('KeyStudio', 'CASIO'), "padmap_casio:padmap_casio"),
                ("padmap_piano:padmap_piano", "Pianoteq:midi_in"),
                ("padmap_organ:padmap_organ", "setBfree:control"),
                ("padmap_zyn:padmap_zyn",     "zynaddsubfx:midi_input"),
                ("padmap_fluid:padmap_fluid", "fluidr3:midi_00"),
                ("padmap_bristol:padmap_bristol", "bristolody:midi_in"),
                # bristol has no audio auto-connect, so wire its output too
                ("bristolody:out_left",  "system:playback_1"),
                ("bristolody:out_right", "system:playback_2"),
            ]
            # Connect only when BOTH endpoints exist and the link is missing.
            # In steady state every link exists → zero jack_connect calls (no
            # graph-lock churn), so a short poll interval is safe.
            for src, dst in wanted:
                if src and dst in ports and src in ports and (src, dst) not in active:
                    jrun("jack_connect", src, dst)
                    print(f"connected {src} → {dst}", flush=True)
        except Exception:
            pass
        time.sleep(8)


# ── Instrument routing ───────────────────────────────────────────────────────

def _get_type(keyboard):
    with _lock:
        pad_key = "akai_pad" if keyboard == "akai" else "casio_pad"
        return config["pads"].get(config[pad_key], {}).get("type")


def _engine_out(itype):
    return {"setbfree": organ_out, "pianoteq": piano_out,
            "zyn": zyn_out, "fluid": fluid_out, "bristol": brist_out}.get(itype)


def send_to(keyboard, msg):
    out = _engine_out(_get_type(keyboard))
    if out:
        out.send_message(msg)


def all_notes_off(itype):
    out = _engine_out(itype)
    if out:
        for ch in range(16):
            out.send_message([0xB0 | ch, 123, 0])


# Volume is persisted debounced — knob sweeps fire hundreds of CCs and we must
# not write the config file on every tick (that SD-write storm causes xruns).
_vol_timer = None

def _persist_soon():
    global _vol_timer
    if _vol_timer:
        _vol_timer.cancel()
    _vol_timer = threading.Timer(2.0, lambda: (_lock.acquire(), save_config(), _lock.release()))
    _vol_timer.daemon = True
    _vol_timer.start()


def _preset_key(pad):
    """Identity of the SOUND (not the pad slot) — so a per-preset gain follows the
    instrument when you move it to a different pad."""
    t = pad.get("type") or ""
    p = pad.get("preset") or pad.get("name") or ""
    return f"{t}:{p}"


def _pad_gain(pad):
    """Per-preset level trim, percent (100 = unity). Caller must hold no lock."""
    with _lock:
        return int(config.get("preset_gains", {}).get(_preset_key(pad), 100))


def _emit_for(keyboard):
    """Push dial volume × preset gain to this keyboard's engine."""
    with _lock:
        dial  = int(config.get("akai_vol" if keyboard == "akai" else "casio_vol", 100))
        pad   = config["pads"].get(config["akai_pad" if keyboard == "akai" else "casio_pad"], {})
        gain  = int(config.get("preset_gains", {}).get(_preset_key(pad), 100))
        itype = pad.get("type")
    _emit_volume(itype, dial * gain / 100.0)


def _emit_volume(itype, val):
    """Apply a 0-127 volume to one engine. Pianoteq ignores CC7 (Minimalistic MIDI
    map), so it's set via JSON-RPC; setBfree/Zyn take CC7 channel volume."""
    val = max(0, min(127, int(val)))
    if itype == "pianoteq":
        threading.Thread(
            target=pianoteq_rpc, args=("setParameters",),
            kwargs={"params": {"list": [{"id": "volume", "normalized_value": val / 127.0}]}},
            daemon=True,
        ).start()
    else:
        out = _engine_out(itype)
        if out:
            out.send_message([0xB0, 7, val])   # CC7 channel volume


def set_volume(keyboard, val):
    """Knob moved — apply dial × preset gain to this keyboard's engine."""
    val = max(0, min(127, int(val)))
    _cancel_fade(keyboard)   # turning the dial takes manual control
    with _lock:
        config["akai_vol" if keyboard == "akai" else "casio_vol"] = val
    _emit_for(keyboard)
    _persist_soon()


def apply_volume(keyboard, itype=None):
    """Re-apply this keyboard's level — used on pad switch / startup / gain change."""
    _emit_for(keyboard)


# Some engines reset their own volume when a preset finishes loading, and that
# load is ASYNCHRONOUS — Pianoteq clobbers it ~0.25 s after loadPreset returns,
# bristol ~1.5 s after a memory change. Setting the level once at switch time
# therefore loses the race and the patch plays at its own (often loud) level.
# Re-assert our level a few times after a switch so it always wins.
_vol_gen = {}

def _reapply_volume_later(keyboard, delays=(0.35, 0.9, 1.8, 3.2)):
    gen = _vol_gen.get(keyboard, 0) + 1
    _vol_gen[keyboard] = gen
    def worker():
        t0 = time.monotonic()
        for d in delays:
            rem = d - (time.monotonic() - t0)
            if rem > 0:
                time.sleep(rem)
            # a newer switch, or a fade taking over, supersedes this schedule
            if _vol_gen.get(keyboard) != gen or _fade_state(keyboard)["armed"]:
                return
            _emit_for(keyboard)
    threading.Thread(target=worker, daemon=True).start()


# ── Pianoteq per-preset settings (reverb + tone) ──────────────────────────────
# The web UI can override Pianoteq params per preset (stored like preset_gains; an
# ABSENT key/id = "Auto" — leave the preset's authored value alone). Two stores:
#   preset_reverb  {key: 0-100}              — reverb amount (its own UX, below)
#   preset_params  {key: {param_id: 0-100}}  — generic tone params (0-100 → norm)
# IMPORTANT: there is ONE shared Pianoteq engine, so overrides may only be pushed
# when this keyboard's active preset is the one actually loaded (_pt_loaded);
# otherwise we'd write one preset's settings onto the other. Everything Pianoteq
# goes out in a single setParameters call.

# Curated, broadly-available tone params (id → label). The UI shows only the ones
# PRESENT and UNLOCKED on the loaded instrument (physical-modeling params are
# locked on Stage/Standard licenses), so listing a superset here is safe.
PIANOTEQ_TONE = [
    ("dynamics",          "Dynamics"),
    ("condition",         "Condition"),
    ("stereo_width",      "Stereo Width"),
    ("damper_noise",      "Damper Noise"),
    ("pedal_noise",       "Pedal Noise"),
    ("key_release_noise", "Key Release Noise"),
]
PIANOTEQ_TONE_IDS = {pid for pid, _ in PIANOTEQ_TONE}

def _reverb_pairs(pct):
    """Map a 0-100 reverb amount to Pianoteq (id, text) pairs.
    0 = dry (Reverb Switch Off); 1-100 = On, Reverb Mix mapped linearly to
    -40..0 dB. (mix norm spans ~-50..+50 dB: 0.32=-18dB factory, so 55% ≈ -18.)"""
    pct = max(0, min(100, int(pct)))
    if pct <= 0:
        return [("reverb_switch", "Off")]
    db = -40.0 + (pct / 100.0) * 40.0
    return [("reverb_switch", "On"), ("reverb_mix", f"{db:.1f}")]

def _pianoteq_entries(pad):
    """setParameters entries for a pad's stored reverb + tone overrides. Reverb via
    `text`; tone params via `normalized_value` (0-1 = slider value / 100). Empty
    when nothing is overridden (fully Auto)."""
    key = _preset_key(pad)
    with _lock:
        rev    = config.get("preset_reverb", {}).get(key)
        params = dict(config.get("preset_params", {}).get(key, {}))
    entries = []
    if rev is not None:
        entries += [{"id": pid, "text": txt} for pid, txt in _reverb_pairs(rev)]
    for pid, val in params.items():
        if pid in PIANOTEQ_TONE_IDS:
            entries.append({"id": pid,
                            "normalized_value": max(0.0, min(1.0, float(val) / 100.0))})
    return entries

def _apply_pianoteq_settings(entries):
    """One async setParameters call with a list of ready entries."""
    if entries:
        threading.Thread(
            target=pianoteq_rpc, args=("setParameters",),
            kwargs={"params": {"list": entries}}, daemon=True,
        ).start()

def _apply_pianoteq_for(keyboard):
    """Push this keyboard's Pianoteq reverb+tone overrides — but ONLY if its active
    preset is the one currently loaded in the shared engine. Non-loaded pads keep
    their stored overrides (pushed when they next become the loaded preset)."""
    with _lock:
        pad = config["pads"].get(config["akai_pad" if keyboard == "akai" else "casio_pad"], {})
    if pad.get("type") != "pianoteq" or pad.get("preset") != _pt_loaded:
        return
    _apply_pianoteq_settings(_pianoteq_entries(pad))

# Pianoteq settings are reset by the async preset load, so re-assert them a few
# times after a switch — with their OWN generation counter (a triple-tap fade
# bumps _vol_gen to cancel volume re-applies; Pianoteq settings must survive that).
_pt_gen = {}

def _reapply_pianoteq_later(keyboard, delays=(0.35, 0.9, 1.8, 3.2)):
    gen = _pt_gen.get(keyboard, 0) + 1
    _pt_gen[keyboard] = gen
    def worker():
        t0 = time.monotonic()
        for d in delays:
            rem = d - (time.monotonic() - t0)
            if rem > 0:
                time.sleep(rem)
            if _pt_gen.get(keyboard) != gen:
                return   # a newer pad switch supersedes this schedule
            _apply_pianoteq_for(keyboard)
    threading.Thread(target=worker, daemon=True).start()

def pianoteq_tone_state():
    """Live tone state for the web UI: the loaded preset name, and for each
    allowlisted param that is PRESENT and UNLOCKED on it, the current normalized
    value / display text / unit. The UI shows the Tone panel only in the card
    whose preset == loaded."""
    loaded = ""
    info = pianoteq_rpc("getInfo")
    try:
        loaded = info["result"][0]["current_preset"]["name"]
    except (KeyError, IndexError, TypeError):
        pass
    resp = pianoteq_rpc("getParameters")
    plist = resp.get("result", []) if isinstance(resp, dict) else []
    by_id = {x.get("id"): x for x in plist}
    out = []
    for pid, label in PIANOTEQ_TONE:
        x = by_id.get(pid)
        if not x or "(locked)" in (x.get("name") or ""):
            continue
        out.append({
            "id": pid, "label": label,
            "norm": round(float(x.get("normalized_value", 0.0)), 4),
            "text": str(x.get("text", "")),
            "unit": x.get("unit", ""),
        })
    return {"loaded": loaded, "params": out}


# ── Hammond organ tone (setBfree) ─────────────────────────────────────────────
# setBfree is driven live over MIDI (upper manual = channel 1, our organ_out).
# IMPORTANT: everything is **MIDI CC** — the jalv-hosted b_synth LV2 does NOT honor
# Program Change (the .pgm program table is a *standalone*-setBfree feature; PCs to
# the LV2 are silently ignored — that's why the effect buttons did nothing). CC
# does reach the plugin (the drawbars prove it), per setBfree's default CC map
# (`setBfree -d`). All on channel 1 (0xB0).
#   • 9 drawbars → CC 70-78, quantized to 9 positions and INVERSE (fader-style):
#     CC 0 = drawbar OUT/loud, 127 = in/off. Verified by capture.
#   • effects → their mapped CC. Binary functions: 0=off, 127=on (perc & overdrive
#     verified by capture). Leslie speed-preset CC1: 0=stop (verified flat),
#     64=slow, 127=fast. Vibrato = upper on/off (CC31) + type knob (CC92, 6 zones).
# One shared setBfree engine; _apply_organ_for only acts for a keyboard whose
# active pad is setbfree. Stored per preset key in preset_organ; a built-in default
# fills any unset field so the organ is always deterministic.

ORGAN_DRAWBAR_CC = list(range(70, 79))   # 16' 5⅓' 8' 4' 2⅔' 2' 1⅗' 1⅓' 1'
ORGAN_CC = {
    "leslie":     (1,  {"stop": 0, "slow": 64, "fast": 127}),
    "perc":       (80, {"off": 0, "on": 127}),
    "perc_vol":   (81, {"soft": 127, "normal": 0}),
    "perc_decay": (82, {"fast": 0, "slow": 127}),
    "overdrive":  (65, {"off": 0, "on": 127}),
}
ORGAN_VIB_CC = 92   # vibrato type knob; 6 zones across 0-127
ORGAN_VIB_VAL = {"v1": 10, "v2": 32, "v3": 53, "c1": 74, "c2": 95, "c3": 116}
ORGAN_FIELDS = set(ORGAN_CC) | {"drawbars", "vibrato"}
ORGAN_DEFAULT = {
    "drawbars": [8, 8, 8, 8, 0, 0, 0, 0, 0],   # classic full-ish jazz registration
    "leslie": "slow", "perc": "off", "perc_vol": "soft", "perc_decay": "fast",
    "vibrato": "off", "overdrive": "off",
}

def _organ_settings(pad):
    """Effective organ settings for a pad: built-in default merged with the stored
    per-preset override (so every field always has a defined value)."""
    with _lock:
        stored = dict(config.get("preset_organ", {}).get(_preset_key(pad), {}))
    return {**ORGAN_DEFAULT, **stored}

def _apply_organ_for(keyboard):
    """Push this keyboard's Hammond registration + effects to setBfree, all as MIDI
    CC on channel 1. Only if this keyboard's active pad is the organ. setBfree
    doesn't reset itself, so no re-apply worker is needed."""
    with _lock:
        pad = config["pads"].get(config["akai_pad" if keyboard == "akai" else "casio_pad"], {})
    if pad.get("type") != "setbfree":
        return
    st = _organ_settings(pad)
    for i, d in enumerate(st.get("drawbars", ORGAN_DEFAULT["drawbars"])[:9]):
        d = max(0, min(8, int(d)))
        organ_out.send_message([0xB0, ORGAN_DRAWBAR_CC[i], round((8 - d) / 8 * 127)])
    for field, (cc, table) in ORGAN_CC.items():
        v = st.get(field)
        if v in table:
            organ_out.send_message([0xB0, cc, table[v]])
    vib = st.get("vibrato")
    if vib == "off":
        organ_out.send_message([0xB0, 31, 0])                       # vibrato upper OFF
    elif vib in ORGAN_VIB_VAL:
        organ_out.send_message([0xB0, 31, 127])                     # vibrato upper ON
        organ_out.send_message([0xB0, ORGAN_VIB_CC, ORGAN_VIB_VAL[vib]])  # type


# ── Triple-tap fade-in ────────────────────────────────────────────────────────
# Triple-tap an upper pad → activate that preset AND arm a fade: the keyboard is
# silenced now and, from the first note played, ramps 0 → dial volume over 10 s.
FADE_SECONDS = 10.0
TRIPLE_TAP_WINDOW = 0.6   # max seconds between taps to count as part of a triple-tap
_tap = {"pad": None, "count": 0, "last": 0.0}
_fade = {}   # keyboard → {"armed": bool, "gen": int}

def _fade_state(keyboard):
    return _fade.setdefault(keyboard, {"armed": False, "gen": 0})

def _cancel_fade(keyboard):
    st = _fade_state(keyboard)
    st["armed"] = False
    st["gen"] += 1   # invalidates any in-flight fade worker

def arm_fade(keyboard):
    _vol_gen[keyboard] = _vol_gen.get(keyboard, 0) + 1   # cancel pending re-applies
    _cancel_fade(keyboard)
    _fade_state(keyboard)["armed"] = True
    _emit_volume(_get_type(keyboard), 0)   # silent until first note
    print(f"fade armed for {keyboard} (plays in over {int(FADE_SECONDS)}s)", flush=True)

def _fade_worker(keyboard, gen, itype):
    with _lock:
        dial = int(config.get("akai_vol" if keyboard == "akai" else "casio_vol", 100))
        pad  = config["pads"].get(config["akai_pad" if keyboard == "akai" else "casio_pad"], {})
        gn   = int(config.get("preset_gains", {}).get(_preset_key(pad), 100))
    target = dial * gn / 100.0   # fade up to the same level a normal note would hit
    steps = 50
    for i in range(1, steps + 1):
        if _fade_state(keyboard)["gen"] != gen:
            return   # superseded by another fade / cancel
        _emit_volume(itype, target * i / steps)
        time.sleep(FADE_SECONDS / steps)

def trigger_fade(keyboard):
    _vol_gen[keyboard] = _vol_gen.get(keyboard, 0) + 1   # cancel pending re-applies
    st = _fade_state(keyboard)
    st["armed"] = False
    st["gen"] += 1
    gen = st["gen"]
    threading.Thread(target=_fade_worker, args=(keyboard, gen, _get_type(keyboard)), daemon=True).start()


def activate_pad(keyboard, note_str):
    """Switch the active sound for one keyboard."""
    with _lock:
        pad_key  = "akai_pad" if keyboard == "akai" else "casio_pad"
        old_type = config["pads"].get(config[pad_key], {}).get("type")
        new_pad  = config["pads"].get(note_str, {})
        new_type = new_pad.get("type")
        if not new_type:
            return
        config[pad_key] = note_str
        save_config()

    if old_type and old_type != new_type:
        all_notes_off(old_type)

    if new_type == "pianoteq":
        load_preset_async(new_pad.get("preset", ""))
    elif new_type == "zyn" and new_pad.get("preset"):
        threading.Thread(target=zyn_load, args=(new_pad["preset"],), daemon=True).start()
    elif new_type == "fluid" and new_pad.get("preset"):
        try:
            fluid_out.send_message([0xC0, int(new_pad["preset"]) & 0x7F])  # GM program change
        except (ValueError, TypeError):
            pass
    elif new_type == "bristol" and new_pad.get("preset"):
        try:
            brist_out.send_message([0xC0, int(new_pad["preset"]) & 0x7F])  # memory select
        except (ValueError, TypeError):
            pass

    _cancel_fade(keyboard)             # a preset switch clears any pending fade
    apply_volume(keyboard, new_type)   # carry this keyboard's volume to the new engine
    _reapply_volume_later(keyboard)    # ...and re-assert it after the preset loads
    _apply_pianoteq_for(keyboard)      # per-preset reverb + tone (Pianoteq)
    _reapply_pianoteq_later(keyboard)  # ...survive the async preset-load reset
    _apply_organ_for(keyboard)         # Hammond registration + effects (setBfree)

    print(f"→ {keyboard}: {new_pad.get('name','?')} ({new_type})", flush=True)


def make_callback(keyboard):
    def on_midi(message, _):
        msg = message[0]
        if not msg:
            return
        status = msg[0] & 0xF0
        ch     = msg[0] & 0x0F
        d1     = msg[1] if len(msg) > 1 else 0
        d2     = msg[2] if len(msg) > 2 else 0

        # Pad presses (only from Akai — it has the pads)
        if keyboard == "akai" and status == 0x90 and d1 in PAD_NOTES and d2 > 0:
            target_kb = "akai" if d1 in AKAI_PADS else "casio"
            activate_pad(target_kb, str(d1))
            # Triple-tap an upper pad → arm a fade-in for the Akai keyboard
            if d1 in AKAI_PADS:
                now = time.monotonic()
                if _tap["pad"] == d1 and (now - _tap["last"]) <= TRIPLE_TAP_WINDOW:
                    _tap["count"] += 1
                else:
                    _tap["count"] = 1
                _tap["pad"], _tap["last"] = d1, now
                if _tap["count"] >= 3 and _get_type("akai"):
                    _tap["count"] = 0
                    arm_fade("akai")
            return

        # Volume knobs (both physical knobs live on the Akai/MPK)
        if keyboard == "akai" and status == 0xB0:
            if d1 == CC_VOL_AKAI:
                set_volume("akai", d2)
                return
            if d1 == CC_VOL_CASIO:
                set_volume("casio", d2)
                return

        # First note after a triple-tap → start the fade-in
        if keyboard == "akai" and status == 0x90 and d2 > 0 and _fade_state("akai")["armed"]:
            trigger_fade("akai")

        send_to(keyboard, msg)

    return on_midi


# ── Web UI (static files served from ./web) ──────────────────────────────────
# The page is plain HTML/CSS/JS in web/ — no framework, no build, no CDN, so it
# works offline on the field hotspot. Files are cached in RAM (by mtime) so a
# page load costs no SD reads after the first hit.

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
_STATIC_CT = {
    ".html": "text/html; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".ico":  "image/x-icon",
}
_static_cache = {}   # name -> (mtime, bytes)

def read_static(name):
    """(bytes, content_type) for a file under web/, cached in RAM by mtime.
    Returns (None, None) for a missing file or any path-traversal attempt."""
    name = name.lstrip("/") or "index.html"
    fp = os.path.normpath(os.path.join(WEB_DIR, name))
    if not (fp == WEB_DIR or fp.startswith(WEB_DIR + os.sep)):
        return None, None
    try:
        mtime = os.stat(fp).st_mtime
    except OSError:
        return None, None
    hit = _static_cache.get(name)
    if hit and hit[0] == mtime:
        data = hit[1]
    else:
        with open(fp, "rb") as f:
            data = f.read()
        _static_cache[name] = (mtime, data)
    ext = os.path.splitext(name)[1]
    return data, _STATIC_CT.get(ext, "application/octet-stream")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path == '/api/state':
            with _lock:
                data = json.dumps(config).encode()
            self._send(200, 'application/json', data)
        elif path == '/api/catalog':
            self._send(200, 'application/json',
                       json.dumps(get_preset_catalog()).encode())
        elif path == '/api/pianoteq_params':
            self._send(200, 'application/json',
                       json.dumps(pianoteq_tone_state()).encode())
        else:
            name = 'index.html' if path in ('/', '/index.html') else path
            data, ct = read_static(name)
            if data is None:
                self._send(404, 'text/plain', b'Not found')
            else:
                # no-cache so a UI edit shows up on the next refresh (the assets
                # are tiny and the RAM cache already spares the SD card); the
                # server has no ETag/Last-Modified, so this re-sends the body.
                self._send(200, ct, data, cache='no-cache')

    def do_POST(self):
        n    = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(n)) if n else {}

        if self.path == '/api/activate':
            note = body.get('pad', '')
            kb = "akai" if int(note or 0) in AKAI_PADS else "casio"
            activate_pad(kb, note)
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/assign':
            with _lock:
                note = body.get('pad', '')
                if note in config['pads']:
                    config['pads'][note].update({
                        'type':   body.get('type'),
                        'preset': body.get('preset', ''),
                        'name':   body.get('name', ''),
                    })
                    save_config()
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/gain':
            # Per-preset level trim. Stored against the sound's identity so it
            # follows the instrument if you move it to another pad.
            note = body.get('pad', '')
            gain = max(0, min(200, int(body.get('gain', 100))))
            with _lock:
                pad = config['pads'].get(note)
                if pad and pad.get('type'):
                    config.setdefault('preset_gains', {})[_preset_key(pad)] = gain
                    save_config()
                    kb = "akai" if int(note or 0) in AKAI_PADS else "casio"
                    active = config["akai_pad" if kb == "akai" else "casio_pad"] == note
                else:
                    kb, active = None, False
            if active:
                apply_volume(kb)   # hear the change immediately
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/reverb':
            # Per-preset reverb override for Pianoteq. reverb=null clears it back
            # to Auto (the preset's authored reverb). Stored against the sound's
            # identity, so it follows the instrument between pads.
            note = body.get('pad', '')
            rev  = body.get('reverb', None)
            kb = active = None
            with _lock:
                pad = config['pads'].get(note)
                if pad and pad.get('type') == 'pianoteq':
                    key = _preset_key(pad)
                    revmap = config.setdefault('preset_reverb', {})
                    if rev is None:
                        revmap.pop(key, None)
                    else:
                        revmap[key] = max(0, min(100, int(rev)))
                    save_config()
                    kb = "akai" if int(note or 0) in AKAI_PADS else "casio"
                    active = config["akai_pad" if kb == "akai" else "casio_pad"] == note
            if active:
                if rev is None:
                    activate_pad(kb, note)     # reload preset → restore authored reverb
                else:
                    _apply_pianoteq_for(kb)    # hear the change now (if it's the loaded preset)
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/pianoteq_param':
            # Per-preset Pianoteq tone param (allowlisted). value=null clears to Auto.
            note = body.get('pad', '')
            pid  = body.get('id', '')
            val  = body.get('value', None)
            kb = active = None
            if pid in PIANOTEQ_TONE_IDS:
                with _lock:
                    pad = config['pads'].get(note)
                    if pad and pad.get('type') == 'pianoteq':
                        key  = _preset_key(pad)
                        pmap = config.setdefault('preset_params', {})
                        d    = pmap.setdefault(key, {})
                        if val is None:
                            d.pop(pid, None)
                            if not d:
                                pmap.pop(key, None)
                        else:
                            d[pid] = max(0, min(100, int(val)))
                        save_config()
                        kb = "akai" if int(note or 0) in AKAI_PADS else "casio"
                        active = config["akai_pad" if kb == "akai" else "casio_pad"] == note
            if active:
                if val is None:
                    activate_pad(kb, note)     # reload → restore authored value
                else:
                    _apply_pianoteq_for(kb)    # live if this is the loaded preset
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/organ':
            # Hammond registration/effects. field ∈ ORGAN_FIELDS; 'drawbars' takes
            # a list of 9 ints (0-8), the discrete fields take their preset key.
            note  = body.get('pad', '')
            field = body.get('field', '')
            value = body.get('value')
            kb = active = None
            if field in ORGAN_FIELDS:
                with _lock:
                    pad = config['pads'].get(note)
                    if pad and pad.get('type') == 'setbfree':
                        d = config.setdefault('preset_organ', {}).setdefault(_preset_key(pad), {})
                        if field == 'drawbars':
                            try:
                                d['drawbars'] = [max(0, min(8, int(x))) for x in value][:9]
                            except (TypeError, ValueError):
                                pass
                        else:
                            d[field] = value
                        save_config()
                        kb = "akai" if int(note or 0) in AKAI_PADS else "casio"
                        active = config["akai_pad" if kb == "akai" else "casio_pad"] == note
            if active:
                _apply_organ_for(kb)
            self._send(200, 'application/json', b'{}')

        elif self.path == '/api/variant':
            preset = body.get('preset', '')
            if preset:
                sw_prefixes = ('NY Steinway', 'HB Steinway')
                with _lock:
                    target = next(
                        (n for n, p in config['pads'].items()
                         if any(p.get('preset', '').startswith(pfx) for pfx in sw_prefixes)),
                        '107'
                    )
                    config['pads'].setdefault(target, {})['preset'] = preset
                    config['pads'][target]['type'] = 'pianoteq'
                    save_config()
                activate_pad("akai", target)
            self._send(200, 'application/json', b'{}')

        else:
            self._send(404, 'text/plain', b'Not found')

    def _send(self, code, ct, body, cache=None):
        self.send_response(code)
        self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(body)))
        if cache:
            self.send_header('Cache-Control', cache)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    load_config()

    akai_in.open_virtual_port("padmap_akai")
    casio_in.open_virtual_port("padmap_casio")
    piano_out.open_virtual_port("padmap_piano")
    organ_out.open_virtual_port("padmap_organ")
    zyn_out.open_virtual_port("padmap_zyn")
    fluid_out.open_virtual_port("padmap_fluid")
    brist_out.open_virtual_port("padmap_bristol")

    akai_in.ignore_types(sysex=False, timing=False, active_sense=True)
    casio_in.ignore_types(sysex=False, timing=False, active_sense=True)
    akai_in.set_callback(make_callback("akai"))
    casio_in.set_callback(make_callback("casio"))

    threading.Thread(target=maintain_connections, daemon=True).start()

    def _apply_pad_preset(pad):
        t, p = pad.get("type"), pad.get("preset")
        if t == "pianoteq" and p:
            load_preset_async(p)
        elif t == "zyn" and p:
            zyn_load(p)
        elif t == "fluid" and p:
            try:
                fluid_out.send_message([0xC0, int(p) & 0x7F])
            except (ValueError, TypeError):
                pass
        elif t == "bristol" and p:
            try:
                brist_out.send_message([0xC0, int(p) & 0x7F])
            except (ValueError, TypeError):
                pass

    def startup_preset():
        time.sleep(6)
        with _lock:
            apad = config["pads"].get(config["akai_pad"], {})
            cpad = config["pads"].get(config["casio_pad"], {})
        # Load whatever each keyboard has active, whichever engine it is.
        _apply_pad_preset(apad)
        _apply_pad_preset(cpad)
        time.sleep(1)   # let engines load before setting volume
        apply_volume("akai",  apad.get("type"))
        apply_volume("casio", cpad.get("type"))
        _apply_pianoteq_for("akai")
        _apply_pianoteq_for("casio")
        _apply_organ_for("akai")
        _apply_organ_for("casio")
    threading.Thread(target=startup_preset, daemon=True).start()

    threading.Thread(
        target=lambda: HTTPServer(("", 8080), Handler).serve_forever(),
        daemon=True,
    ).start()
    print("padmap: web UI → http://patchbox.local:8080", flush=True)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for port in (akai_in, casio_in, piano_out, organ_out, zyn_out, fluid_out, brist_out):
            port.close_port()


if __name__ == "__main__":
    main()
