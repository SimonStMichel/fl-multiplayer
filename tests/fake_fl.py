"""A tiny in-memory stand-in for FL Studio's scripting modules.

It's enough to load fl_scripts/device_FLMultiplayer.py outside FL and drive it
like FL would (OnInit, OnIdle, OnSysEx), so the sync logic can be tested.
"""

import importlib.util
import os
import sys
import types

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "fl_scripts", "device_FLMultiplayer.py")


def _limit(module, max_args):
    """Makes functions raise TypeError on extra arguments, as older FL does."""
    for name, n in max_args.items():
        fn = getattr(module, name)

        def strict(*a, _fn=fn, _n=n, _name=name):
            if len(a) > _n:
                raise TypeError("%s() takes at most %d arguments (%d given)" % (_name, _n, len(a)))
            return _fn(*a)
        setattr(module, name, strict)


class FakeFL:
    def __init__(self, n_tracks=4, n_channels=3, n_patterns=2, plugin_params=8, api=37, version="25.2.4.4960"):
        self.api = api  # scripting API version; older ones reject newer arguments like FL does
        self.version = version
        self.tempo = 140000  # FL reports tempo * 1000
        self.tracks = [{"vol": 0.8, "pan": 0.0, "mute": False, "name": "Insert %d" % i, "color": 0}
                       for i in range(n_tracks)]
        self.channels = [{"vol": 0.78, "pan": 0.0, "pitch": 0.0, "mute": False, "name": "Chan %d" % i,
                          "color": 0, "fx": 0} for i in range(n_channels)]
        self.patterns = {i: {"name": "Pattern %d" % i, "color": 0} for i in range(1, n_patterns + 1)}
        # channel 0 has a plugin, mixer track 1 slot 0 has an effect
        self.ch_plugins = {0: {"name": "FLEX", "params": [0.5] * plugin_params}}
        self.fx_plugins = {(1, 0): {"name": "Fruity Reverb 2", "params": [0.25] * plugin_params}}
        self.current_pattern = 1
        self.steps = {}  # (pattern, channel, pos) -> bool
        self.pl_tracks = [{"name": "Track %d" % i, "color": 0} for i in range(1, 6)]
        self.selected_channel = 0
        self.sent = []  # SysEx messages the script sent
        self.hints = []
        self.flashes = []
        self.played = []
        self.playing = False
        self.song_pos = 0
        self.loop_mode = 0  # 0 pattern, 1 song  # (channel, note, velocity) from channels.midiNoteOn
        self.script = self._load()

    # -- build fake modules -------------------------------------------------

    def _modules(self):
        fl = self
        m = {}

        midi = types.ModuleType("midi")
        midi.REC_Tempo = 0x20005
        midi.REC_Control = 1 << 0
        midi.REC_UpdateControl = 1 << 4
        midi.REC_GetValue = 1 << 1
        midi.PIM_None = 0
        midi.SONGLENGTH_ABSTICKS = 2
        m["midi"] = midi

        device = types.ModuleType("device")
        device.isAssigned = lambda: True
        device.midiOutSysex = lambda data: fl.sent.append(bytes(data))
        m["device"] = device

        general = types.ModuleType("general")
        general.getVersion = lambda: fl.api
        general.getRecPPQ = lambda: 96

        def processRECEvent(event, value, flags):
            if event == midi.REC_Tempo:
                if flags & midi.REC_GetValue:
                    return fl.tempo
                fl.tempo = value
            return value
        general.processRECEvent = processRECEvent
        m["general"] = general

        mixer = types.ModuleType("mixer")
        mixer.trackCount = lambda: len(fl.tracks)
        mixer.getCurrentTempo = lambda asInt=False: fl.tempo // 1000 if asInt else fl.tempo / 1000
        mixer.getTrackVolume = lambda i, mode=0: fl.tracks[i]["vol"]
        mixer.setTrackVolume = lambda i, v, pick=0: fl.tracks[i].__setitem__("vol", round(v, 4))
        mixer.getTrackPan = lambda i: fl.tracks[i]["pan"]
        mixer.setTrackPan = lambda i, v, pick=0: fl.tracks[i].__setitem__("pan", v)
        mixer.isTrackMuted = lambda i: fl.tracks[i]["mute"]
        mixer.muteTrack = lambda i, v=-1: fl.tracks[i].__setitem__("mute", (not fl.tracks[i]["mute"]) if v == -1 else bool(v))
        mixer.getTrackName = lambda i: fl.tracks[i]["name"]
        mixer.setTrackName = lambda i, n: fl.tracks[i].__setitem__("name", n)
        mixer.getTrackColor = lambda i: fl.tracks[i]["color"]
        mixer.setTrackColor = lambda i, c: fl.tracks[i].__setitem__("color", c)
        m["mixer"] = mixer

        ch = types.ModuleType("channels")
        ch.channelCount = lambda g=False: len(fl.channels)
        ch.getChannelVolume = lambda i, mode=False, g=False: fl.channels[i]["vol"]
        ch.setChannelVolume = lambda i, v, pick=0, g=False: fl.channels[i].__setitem__("vol", v)
        ch.getChannelPan = lambda i, g=False: fl.channels[i]["pan"]
        ch.setChannelPan = lambda i, v, pick=0, g=False: fl.channels[i].__setitem__("pan", v)
        ch.getChannelPitch = lambda i, mode=0, g=False: fl.channels[i]["pitch"]
        ch.setChannelPitch = lambda i, v, mode=0, pick=0, g=False: fl.channels[i].__setitem__("pitch", v)
        ch.isChannelMuted = lambda i, g=False: fl.channels[i]["mute"]
        ch.muteChannel = lambda i, v=-1, g=False: fl.channels[i].__setitem__("mute", bool(v))
        ch.getChannelName = lambda i, g=False: fl.channels[i]["name"]
        ch.setChannelName = lambda i, n, g=False: fl.channels[i].__setitem__("name", n)
        ch.getChannelColor = lambda i, g=False: fl.channels[i]["color"]
        ch.setChannelColor = lambda i, c, g=False: fl.channels[i].__setitem__("color", c)
        ch.getTargetFxTrack = lambda i, g=False: fl.channels[i]["fx"]
        ch.setTargetFxTrack = lambda i, t, g=False: fl.channels[i].__setitem__("fx", t)
        ch.getGridBit = lambda i, pos, g=False: fl.steps.get((fl.current_pattern, i, pos), False)
        ch.setGridBit = lambda i, pos, v, g=False: fl.steps.__setitem__((fl.current_pattern, i, pos), bool(v))
        ch.midiNoteOn = lambda i, n, v, c=-1: fl.played.append((i, n, v))
        ch.selectedChannel = lambda canBeNone=False, offset=0, indexGlobal=False: fl.selected_channel
        m["channels"] = ch

        pat = types.ModuleType("patterns")
        pat.patternCount = lambda: len(fl.patterns)
        pat.patternNumber = lambda: fl.current_pattern
        pat.getPatternName = lambda i: fl.patterns[i]["name"]
        pat.setPatternName = lambda i, n: fl.patterns[i].__setitem__("name", n)
        pat.getPatternColor = lambda i: fl.patterns[i]["color"]
        pat.setPatternColor = lambda i, c: fl.patterns[i].__setitem__("color", c)
        pat.getPatternLength = lambda i: 4

        def jumpToPattern(i):
            if i not in fl.patterns:
                fl.patterns[i] = {"name": "Pattern %d" % i, "color": 0}
            fl.current_pattern = i
        pat.jumpToPattern = jumpToPattern
        m["patterns"] = pat

        pl_mod = types.ModuleType("playlist")
        pl_mod.trackCount = lambda: len(fl.pl_tracks)
        pl_mod.getTrackName = lambda i: fl.pl_tracks[i - 1]["name"]
        pl_mod.setTrackName = lambda i, n: fl.pl_tracks[i - 1].__setitem__("name", n)
        pl_mod.getTrackColor = lambda i: fl.pl_tracks[i - 1]["color"]
        pl_mod.setTrackColor = lambda i, c: fl.pl_tracks[i - 1].__setitem__("color", c)
        m["playlist"] = pl_mod

        ui = types.ModuleType("ui")
        ui.setHintMsg = lambda msg: fl.hints.append(msg)
        ui.miDisplayRect = lambda a, b, ms, flags=0: fl.flashes.append(("mix", a))
        ui.crDisplayRect = lambda l, t, w, h, ms, flags=0: fl.flashes.append(("ch", t))
        ui.getFocusedFormCaption = lambda: "Mixer"
        ui.getVersion = lambda mode=4: fl.version
        m["ui"] = ui

        tr = types.ModuleType("transport")
        tr.isPlaying = lambda: fl.playing
        tr.start = lambda: setattr(fl, "playing", True)
        tr.stop = lambda: setattr(fl, "playing", False)
        tr.getLoopMode = lambda: fl.loop_mode
        tr.setLoopMode = lambda: setattr(fl, "loop_mode", 1 - fl.loop_mode)
        tr.getSongPos = lambda mode=-1: fl.song_pos
        tr.setSongPos = lambda pos, mode=-1: setattr(fl, "song_pos", pos)
        m["transport"] = tr

        pl = types.ModuleType("plugins")

        def get(index, slot=-1, g=False):
            return fl.ch_plugins.get(index) if slot == -1 else fl.fx_plugins.get((index, slot))
        pl.isValid = lambda index, slot=-1, g=False: get(index, slot, g) is not None
        pl.getPluginName = lambda index, slot=-1, user=False, g=False: get(index, slot, g)["name"]
        pl.getParamCount = lambda index, slot=-1, g=False: len(get(index, slot, g)["params"])
        pl.getParamName = lambda p, index, slot=-1, g=False: "Param %d" % p
        pl.getParamValue = lambda p, index, slot=-1, g=False: get(index, slot, g)["params"][p]

        def setParamValue(v, p, index, slot=-1, pick=0, g=False):
            get(index, slot, g)["params"][p] = v
        pl.setParamValue = setParamValue
        m["plugins"] = pl
        if fl.api < 33:  # no useGlobalIndex on channel functions
            _limit(ch, {"getChannelVolume": 2, "setChannelVolume": 3, "getChannelPan": 1, "setChannelPan": 3,
                        "getChannelPitch": 2, "setChannelPitch": 4, "isChannelMuted": 1, "muteChannel": 2,
                        "getChannelName": 1, "setChannelName": 2, "getChannelColor": 1, "setChannelColor": 2,
                        "getTargetFxTrack": 1, "setTargetFxTrack": 2, "getGridBit": 2, "setGridBit": 3})
        if fl.api < 26:  # no useGlobalIndex on plugin functions
            _limit(pl, {"isValid": 2, "getPluginName": 3, "getParamCount": 2, "getParamName": 3,
                        "getParamValue": 3, "setParamValue": 5})
        return m

    def _load(self):
        saved = {k: sys.modules.get(k) for k in ("midi", "device", "general", "mixer", "channels", "patterns", "plugins", "playlist", "ui", "transport")}
        sys.modules.update(self._modules())
        try:
            spec = importlib.util.spec_from_file_location("flm_device_%d" % id(self), SCRIPT)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    # -- drive it like FL would ---------------------------------------------

    def sysex_in(self, data):
        ev = types.SimpleNamespace(sysex=bytes(data), handled=False)
        self.script.OnSysEx(ev)

    def idle(self, n=1):
        for _ in range(n):
            self.script.OnIdle()

    def take_sent(self):
        out, self.sent = self.sent, []
        return out
