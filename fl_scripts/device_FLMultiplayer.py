# name=FL Multiplayer
# url=https://github.com/SimonStMichel/fl-multiplayer
#
# FL Studio MIDI controller script for FL Multiplayer.
#
# It talks to the local bridge (flm_bridge.py) over a virtual MIDI port using
# SysEx messages, and mirrors mixer, channel, pattern, tempo and plugin
# parameter values between collaborators.
#
# It only uses FL's official scripting API, so it runs on Windows and macOS.
# It imports nothing outside FL's own modules on purpose: FL's embedded Python
# does not ship the full standard library on every version.

import channels
import device
import general
import midi
import mixer
import patterns
import playlist
import plugins
import transport
import ui

# Bump together with BUILD in bridge/flm_bridge.py whenever either changes.
SCRIPT_BUILD = 4

# FL's scripting API version. Newer FL versions take an extra "global index"
# argument on channel (API 33) and plugin (API 26) functions; older ones raise
# TypeError if we pass it. Without it, older FL numbers channels within the
# current channel group, which is the same thing when the "All" group is shown.
API = general.getVersion()
CH_G = (True,) if API >= 33 else ()
CH_ALL = API >= 33
PL_G = (True,) if API >= 26 else ()


def fl_version():
    try:
        return str(ui.getVersion())
    except Exception:
        return "?"


def hello():
    return "hello" + SEP + str(API) + SEP + str(SCRIPT_BUILD) + SEP + fl_version()

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

# How many values to read per OnIdle tick (OnIdle runs roughly every 20 ms).
SCAN_BUDGET = 400
# Rebuild the list of things to watch every N idle ticks (structure changes).
REBUILD_EVERY = 100
# Largest SysEx text chunk we send in one message.
CHUNK = 200
# Plugins with more parameters than this only have their first N synced.
# Wrapped VSTs report thousands of slots, most of them unused.
MAX_PARAMS = 512
# Step sequencer: most steps synced per channel in the current pattern.
MAX_STEPS = 64
# Playlist tracks whose name and color are synced.
MAX_PLAYLIST_TRACKS = 100

SYSEX_HEAD = bytes([0xF0, 0x7D, 0x46, 0x4D])  # 0x7D = non-commercial, then "FM"
SEP = "\t"

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

linked = False      # True once the bridge told us how to sync
known = {}          # key -> last value text we saw or applied
keys = []           # list of keys to scan, rebuilt periodically
scan_pos = 0
idle_ticks = 0
out_seq = 0
in_parts = {}       # seq -> {idx: text}
last_ctx = ""
publishing = False  # True while doing a full "publish" scan
pending_steps = {}  # pattern -> {key: value}: steps for patterns that aren't open here
last_pattern = -1
last_playing = None   # transport state we last saw
expect_playing = None  # state a collaborator's Play/Stop is about to cause (don't echo it)
last_flash = {}     # highlight target -> idle tick it was last shown
FLASH_MS = 1500


def clean(text):
    """Make a string safe for our tab-separated, 7-bit protocol."""
    out = []
    for c in str(text):
        o = ord(c)
        if c in "\t\r\n":
            out.append(" ")
        elif o < 128:
            out.append(c)
        else:
            out.append("?")
    return "".join(out)


def fmt(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return "%.6f" % value
    return clean(value)


# ---------------------------------------------------------------------------
# SysEx transport (chunked ASCII text)
# ---------------------------------------------------------------------------

def send(text):
    global out_seq
    if not device.isAssigned():
        return
    # Fields are already cleaned by the caller; tabs here are separators.
    data = "".join(c if ord(c) < 128 else "?" for c in text).encode("ascii")
    parts = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)] or [b""]
    out_seq = (out_seq + 1) % 16384
    for idx, part in enumerate(parts):
        msg = SYSEX_HEAD + bytes([out_seq >> 7, out_seq & 0x7F, idx, len(parts)]) + part + bytes([0xF7])
        device.midiOutSysex(msg)


def receive_sysex(data):
    """Returns a full text message once all its chunks have arrived."""
    data = bytes(data)
    if len(data) < 9 or data[:4] != SYSEX_HEAD:
        return None
    seq = (data[4] << 7) | data[5]
    idx, count = data[6], data[7]
    body = data[8:-1].decode("ascii", "replace")
    parts = in_parts.setdefault(seq, {})
    parts[idx] = body
    if len(parts) < count:
        return None
    del in_parts[seq]
    return "".join(parts[i] for i in range(count))


# ---------------------------------------------------------------------------
# What we sync: every key maps to a reader and a writer
# ---------------------------------------------------------------------------

def plugin_meta(index, slot):
    try:
        if slot < 0:
            return clean(plugins.getPluginName(index, -1, False, *PL_G))
        return clean(plugins.getPluginName(index, slot))
    except Exception:
        return ""


def read_tempo():
    """The project tempo as BPM * 1000, the unit REC_Tempo uses.

    Read straight from the tempo control. mixer.getCurrentTempo(True) is whole BPM
    (not * 1000), which made tempo changes arrive 1000x too small.
    """
    try:
        v = int(general.processRECEvent(midi.REC_Tempo, 0, midi.REC_GetValue))
        if 10000 <= v <= 1000000:
            return v
    except Exception:
        pass
    return int(round(mixer.getCurrentTempo(False) * 1000))


def read(key):
    """Returns (value_text, meta) for a key, or None if it no longer exists."""
    p = key.split(".")
    kind = p[0]
    if kind == "tempo":
        return str(read_tempo()), ""
    if kind == "mix":
        i = int(p[2])
        attr = p[1]
        if attr == "vol":
            return fmt(mixer.getTrackVolume(i)), ""
        if attr == "pan":
            return fmt(mixer.getTrackPan(i)), ""
        if attr == "mute":
            return fmt(mixer.isTrackMuted(i)), ""
        if attr == "name":
            return fmt(mixer.getTrackName(i)), ""
        if attr == "color":
            return fmt(mixer.getTrackColor(i)), ""
    if kind == "ch":
        i = int(p[2])
        attr = p[1]
        if attr == "vol":
            return fmt(channels.getChannelVolume(i, False, *CH_G)), ""
        if attr == "pan":
            return fmt(channels.getChannelPan(i, *CH_G)), ""
        if attr == "pitch":
            return fmt(channels.getChannelPitch(i, 0, *CH_G)), ""
        if attr == "mute":
            return fmt(channels.isChannelMuted(i, *CH_G)), ""
        if attr == "name":
            return fmt(channels.getChannelName(i, *CH_G)), ""
        if attr == "color":
            return fmt(channels.getChannelColor(i, *CH_G)), ""
        if attr == "fx":
            return fmt(channels.getTargetFxTrack(i, *CH_G)), ""
    if kind == "pat":
        i = int(p[2])
        if p[1] == "name":
            return fmt(patterns.getPatternName(i)), ""
        if p[1] == "color":
            return fmt(patterns.getPatternColor(i)), ""
    if kind == "pl":  # playlist track: pl.<attr>.<track>
        i = int(p[2])
        if p[1] == "name":
            return fmt(playlist.getTrackName(i)), ""
        if p[1] == "color":
            return fmt(playlist.getTrackColor(i)), ""
    if kind == "step":  # step sequencer: step.<pattern>.<channel>.<position>
        pat, ch, pos = int(p[1]), int(p[2]), int(p[3])
        if pat != patterns.patternNumber() or ch >= channels.channelCount(CH_ALL):
            return None  # FL only exposes the steps of the pattern that's open
        return fmt(bool(channels.getGridBit(ch, pos, *CH_G))), ""
    if kind == "pc":  # channel plugin parameter: pc.<channel>.<param>
        i, param = int(p[1]), int(p[2])
        if not plugins.isValid(i, -1, *PL_G):
            return None
        return fmt(plugins.getParamValue(param, i, -1, *PL_G)), plugin_meta(i, -1)
    if kind == "pm":  # mixer effect parameter: pm.<track>.<slot>.<param>
        t, s, param = int(p[1]), int(p[2]), int(p[3])
        if not plugins.isValid(t, s):
            return None
        return fmt(plugins.getParamValue(param, t, s)), plugin_meta(t, s)
    return None


def write(key, value, meta):
    p = key.split(".")
    kind = p[0]
    if kind == "tempo":
        general.processRECEvent(midi.REC_Tempo, int(float(value)), midi.REC_Control | midi.REC_UpdateControl)
    elif kind == "mix":
        i = int(p[2])
        attr = p[1]
        if attr == "vol":
            mixer.setTrackVolume(i, float(value))
        elif attr == "pan":
            mixer.setTrackPan(i, float(value))
        elif attr == "mute":
            mixer.muteTrack(i, int(value))
        elif attr == "name":
            mixer.setTrackName(i, value)
        elif attr == "color":
            mixer.setTrackColor(i, int(value))
    elif kind == "ch":
        i = int(p[2])
        if i >= channels.channelCount(CH_ALL):
            return
        attr = p[1]
        if attr == "vol":
            channels.setChannelVolume(i, float(value), midi.PIM_None, *CH_G)
        elif attr == "pan":
            channels.setChannelPan(i, float(value), midi.PIM_None, *CH_G)
        elif attr == "pitch":
            channels.setChannelPitch(i, float(value), 0, midi.PIM_None, *CH_G)
        elif attr == "mute":
            channels.muteChannel(i, int(value), *CH_G)
        elif attr == "name":
            channels.setChannelName(i, value, *CH_G)
        elif attr == "color":
            channels.setChannelColor(i, int(value), *CH_G)
        elif attr == "fx":
            channels.setTargetFxTrack(i, int(value), *CH_G)
    elif kind == "pat":
        i = int(p[2])
        ensure_pattern(i)
        if p[1] == "name":
            patterns.setPatternName(i, value)
        elif p[1] == "color":
            patterns.setPatternColor(i, int(value))
    elif kind == "pl":
        i = int(p[2])
        if p[1] == "name":
            playlist.setTrackName(i, value)
        elif p[1] == "color":
            playlist.setTrackColor(i, int(value))
    elif kind == "step":
        pat, ch, pos = int(p[1]), int(p[2]), int(p[3])
        ensure_pattern(pat)
        if pat != patterns.patternNumber():
            # Apply when this person opens that pattern.
            pending_steps.setdefault(pat, {})[key] = value
        elif ch < channels.channelCount(CH_ALL):
            channels.setGridBit(ch, pos, value == "1", *CH_G)
    elif kind == "pc":
        i, param = int(p[1]), int(p[2])
        # Only apply if the same plugin sits in this channel here.
        if plugins.isValid(i, -1, *PL_G) and plugin_meta(i, -1) == meta:
            plugins.setParamValue(float(value), param, i, -1, midi.PIM_None, *PL_G)
    elif kind == "pm":
        t, s, param = int(p[1]), int(p[2]), int(p[3])
        if plugins.isValid(t, s) and plugin_meta(t, s) == meta:
            plugins.setParamValue(float(value), param, t, s)


def ensure_pattern(index):
    """Creates pattern `index` (and any before it) if someone else made it."""
    count = patterns.patternCount()
    if index <= count or index > count + 50:
        return
    current = patterns.patternNumber()
    for i in range(count + 1, index + 1):
        patterns.jumpToPattern(i)  # FL creates a pattern when jumping to a new index
    patterns.jumpToPattern(current)


def apply_pending_steps(pat):
    for key, value in pending_steps.pop(pat, {}).items():
        try:
            write(key, value, "")
            got = read(key)
            if got is not None:
                known[key] = got[0]
        except Exception as e:
            print("FLM: could not apply", key, e)


LABELS = {"vol": "volume", "pan": "pan", "mute": "mute", "name": "name", "color": "color",
          "pitch": "pitch", "fx": "mixer track"}


def describe(key, value):
    """A short, FL-style description of a change, for the hint bar."""
    p = key.split(".")
    try:
        if p[0] == "tempo":
            return "Tempo %.2f" % (float(value) / 1000)
        if p[0] == "mix":
            return "%s %s" % (mixer.getTrackName(int(p[2])), LABELS.get(p[1], p[1]))
        if p[0] == "ch":
            return "%s %s" % (channels.getChannelName(int(p[2]), *CH_G), LABELS.get(p[1], p[1]))
        if p[0] == "pat":
            return "Pattern %s %s" % (p[2], LABELS.get(p[1], p[1]))
        if p[0] == "pl":
            return "Playlist track %s %s" % (p[2], LABELS.get(p[1], p[1]))
        if p[0] == "step":
            return "%s step %d" % (channels.getChannelName(int(p[2]), *CH_G), int(p[3]) + 1)
        if p[0] == "pc":
            return "%s: %s" % (plugins.getPluginName(int(p[1]), -1, False, *PL_G),
                               plugins.getParamName(int(p[2]), int(p[1]), -1, *PL_G))
        if p[0] == "pm":
            return "%s: %s" % (plugins.getPluginName(int(p[1]), int(p[2])),
                               plugins.getParamName(int(p[3]), int(p[1]), int(p[2])))
    except Exception:
        pass
    return key


def show_activity(author, key, value):
    """Shows a collaborator's change the way FL shows a controller's: hint bar + highlight."""
    if not author:
        return
    try:
        ui.setHintMsg("%s: %s" % (author, describe(key, value)))
    except Exception:
        pass
    p = key.split(".")
    target = None
    try:
        if p[0] == "mix":
            target = ("mix", int(p[2]))
        elif p[0] in ("ch", "pc"):
            target = ("ch", int(p[2] if p[0] == "ch" else p[1]))
        elif p[0] == "step":
            target = ("ch", int(p[2]))
        elif p[0] == "pm":
            target = ("mix", int(p[1]))
        if target is None or idle_ticks - last_flash.get(target, -999) < 10:
            return
        last_flash[target] = idle_ticks
        if target[0] == "mix":
            ui.miDisplayRect(target[1], target[1], FLASH_MS)
        else:
            # Rows are global channel indexes: right when the rack shows "All" (the default).
            ui.crDisplayRect(0, target[1], 16, 1, FLASH_MS)
    except Exception:
        pass


def show_playing(author, ch):
    target = ("ch", ch)
    if idle_ticks - last_flash.get(target, -999) < 25:
        return
    last_flash[target] = idle_ticks
    try:
        ui.setHintMsg("%s is playing %s" % (author, channels.getChannelName(ch, *CH_G)))
        ui.crDisplayRect(0, ch, 16, 1, FLASH_MS)
    except Exception:
        pass


def remote_transport(parts):
    """A collaborator pressed Play or Stop: do the same here, at the same spot."""
    global expect_playing
    action = parts[1]
    who = parts[5] if len(parts) > 5 else ""
    if action == "play":
        pos, mode, pat = int(float(parts[2])), int(parts[3]), int(parts[4])
        if transport.getLoopMode() != mode:
            transport.setLoopMode()  # toggles between pattern and song
        if mode == 0 and pat != patterns.patternNumber() and pat <= patterns.patternCount():
            patterns.jumpToPattern(pat)
        transport.setSongPos(pos, midi.SONGLENGTH_ABSTICKS)
        if not transport.isPlaying():
            expect_playing = True
            transport.start()
        hint = "%s pressed Play" % who
    else:
        if transport.isPlaying():
            expect_playing = False
            transport.stop()
        hint = "%s pressed Stop" % who
    try:
        if who:
            ui.setHintMsg(hint)
    except Exception:
        pass


def watch_transport():
    """Tells the room when this person presses Play or Stop in FL."""
    global last_playing, expect_playing
    playing = bool(transport.isPlaying())
    if playing == last_playing:
        return
    last_playing = playing
    if expect_playing is not None and playing == expect_playing:
        expect_playing = None  # we caused this one
        return
    expect_playing = None
    if playing:
        send(SEP.join(("transport", "play", str(transport.getSongPos(midi.SONGLENGTH_ABSTICKS)),
                       str(transport.getLoopMode()), str(patterns.patternNumber()),
                       "%.3f" % mixer.getCurrentTempo(False), str(general.getRecPPQ()))))
    else:
        send(SEP.join(("transport", "stop")))


def build_keys():
    global keys
    k = ["tempo"]
    for i in range(mixer.trackCount()):
        for attr in ("vol", "pan", "mute", "name", "color"):
            k.append("mix.%s.%d" % (attr, i))
    for i in range(channels.channelCount(CH_ALL)):
        for attr in ("vol", "pan", "pitch", "mute", "name", "color", "fx"):
            k.append("ch.%s.%d" % (attr, i))
    for i in range(1, patterns.patternCount() + 1):
        k.append("pat.name.%d" % i)
        k.append("pat.color.%d" % i)
    for i in range(1, min(playlist.trackCount(), MAX_PLAYLIST_TRACKS) + 1):
        k.append("pl.name.%d" % i)
        k.append("pl.color.%d" % i)
    pat = patterns.patternNumber()
    steps = min(patterns.getPatternLength(pat) * 4, MAX_STEPS)
    for ch in range(channels.channelCount(CH_ALL)):
        for pos in range(steps):
            k.append("step.%d.%d.%d" % (pat, ch, pos))
    for i in range(channels.channelCount(CH_ALL)):
        try:
            if plugins.isValid(i, -1, *PL_G):
                n = min(plugins.getParamCount(i, -1, *PL_G), MAX_PARAMS)
                for param in range(n):
                    k.append("pc.%d.%d" % (i, param))
        except Exception:
            pass
    for t in range(mixer.trackCount()):
        for s in range(10):
            try:
                if plugins.isValid(t, s):
                    n = min(plugins.getParamCount(t, s), MAX_PARAMS)
                    for param in range(n):
                        k.append("pm.%d.%d.%d" % (t, s, param))
            except Exception:
                pass
    keys = k


# ---------------------------------------------------------------------------
# Scanning for local changes
# ---------------------------------------------------------------------------

def scan(budget, emit=True):
    """Reads up to `budget` keys; sends the ones that changed."""
    global scan_pos
    if not keys:
        return True
    done = False
    for _ in range(min(budget, len(keys))):
        if scan_pos >= len(keys):
            scan_pos = 0
            done = True
        key = keys[scan_pos]
        scan_pos += 1
        try:
            got = read(key)
        except Exception:
            got = None
        if got is None:
            continue
        value, meta = got
        if known.get(key) != value:
            had = key in known
            known[key] = value
            # Things seen for the first time after syncing (a new pattern, say) are news too,
            # except steps and plugin knobs, which are first seen whenever a pattern or plugin opens.
            new_is_news = not key.startswith(("step.", "pc.", "pm."))
            if emit and (had or publishing or new_is_news):
                send(SEP.join(("set", key, value, meta)))
    return done


def full_scan(emit):
    global scan_pos
    scan_pos = 0
    scan(len(keys), emit)
    scan_pos = 0


def send_context():
    global last_ctx
    try:
        pat = patterns.patternNumber()
        ch = channels.selectedChannel(True, 0, CH_ALL)
        name_p = patterns.getPatternName(pat)
        name_c = channels.getChannelName(ch, *CH_G) if ch >= 0 else ""
        ppq = general.getRecPPQ()
    except Exception:
        return
    try:
        window = ui.getFocusedFormCaption()
    except Exception:
        window = ""
    ctx = SEP.join(("ctx", str(pat), str(ch), clean(name_p), clean(name_c), str(ppq), clean(window)))
    if ctx != last_ctx:
        last_ctx = ctx
        send(ctx)


# ---------------------------------------------------------------------------
# Messages from the bridge
# ---------------------------------------------------------------------------

def handle(text):
    global linked, publishing
    parts = text.split(SEP)
    cmd = parts[0]
    if cmd == "ping":
        send(hello())
    elif cmd == "set" and len(parts) >= 3:
        key, value = parts[1], parts[2]
        meta = parts[3] if len(parts) > 3 else ""
        author = parts[4] if len(parts) > 4 else ""
        try:
            write(key, value, meta)
            if linked:
                show_activity(author, key, value)
            got = read(key)
            # Remember what FL actually holds now, so we don't echo it back.
            if got is not None:
                known[key] = got[0]
        except Exception as e:
            print("FLM: could not apply", key, e)
    elif cmd == "note" and len(parts) >= 4:
        # A collaborator's keyboard: play it on the channel they have selected.
        ch, note, vel = int(parts[1]), int(parts[2]), int(parts[3])
        author = parts[4] if len(parts) > 4 else ""
        if ch < 0 or ch >= channels.channelCount(CH_ALL):
            ch = channels.selectedChannel(False, 0, CH_ALL)
        channels.midiNoteOn(ch, note, vel)
        if vel and author:
            show_playing(author, ch)
    elif cmd == "transport" and len(parts) >= 2:
        remote_transport(parts)
    elif cmd == "follow" and len(parts) >= 2:
        pat = int(parts[1])
        who = parts[2] if len(parts) > 2 else ""
        if pat != patterns.patternNumber() and pat <= patterns.patternCount():
            patterns.jumpToPattern(pat)
            try:
                ui.setHintMsg("Following %s: %s" % (who, patterns.getPatternName(pat)))
            except Exception:
                pass
    elif cmd == "sync":
        # "sync adopt": we already received the room's values, take FL as-is
        #               from here on (no echo of the whole project).
        # "sync publish": we're first in the room, send everything we have.
        build_keys()
        publishing = len(parts) > 1 and parts[1] == "publish"
        known.clear()
        full_scan(emit=publishing)
        publishing = False
        linked = True
        global last_playing
        last_playing = bool(transport.isPlaying())
        send("synced" + SEP + str(len(keys)))
        send_context()
    elif cmd == "unlink":
        linked = False


# ---------------------------------------------------------------------------
# FL callbacks
# ---------------------------------------------------------------------------

def OnInit():
    print("FL Multiplayer script loaded. Output port assigned: %s. Waiting for the app..." % device.isAssigned())
    send(hello())


def OnDeInit():
    send("bye")


def OnSysEx(event):
    text = receive_sysex(event.sysex)
    if text is not None:
        try:
            handle(text)
        except Exception as e:
            print("FLM: error handling message:", e)
    event.handled = True


def OnIdle():
    global idle_ticks
    if not linked:
        # Say hello every ~2 s until the bridge answers: a hello sent from OnInit
        # can be lost if the output port wasn't ready yet.
        idle_ticks += 1
        if idle_ticks % 100 == 0:
            send(hello())
        return
    global last_pattern
    idle_ticks += 1
    pat = patterns.patternNumber()
    if pat != last_pattern:
        last_pattern = pat
        apply_pending_steps(pat)
        build_keys()
        # Steps of the newly opened pattern: learn them without sending.
        for key in keys:
            if key.startswith("step.") and key not in known:
                got = read(key)
                if got is not None:
                    known[key] = got[0]
    elif idle_ticks % REBUILD_EVERY == 0:
        build_keys()
    watch_transport()
    scan(SCAN_BUDGET)
    if idle_ticks % 10 == 0:
        send_context()


def OnProjectLoad(status):
    global linked
    if status == 0:  # load started
        linked = False
        known.clear()
    elif status == 100:  # loaded OK: ask the bridge to sync us again
        send(hello())


def OnRefresh(flags):
    if linked:
        send_context()
