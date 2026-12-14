"""FL Multiplayer bridge: runs next to FL Studio on each computer.

It connects FL Studio (through a virtual MIDI port and the FL Multiplayer
controller script) to the relay server, and moves notes between the server and
the piano roll Push/Pull scripts through files in the exchange folder.

    python flm_bridge.py install                       # copy the FL scripts into FL's settings
    python flm_bridge.py run --server ws://HOST:8765 --room jam --password pw --name Simon
"""

import argparse
import asyncio
import base64
import json
import os
import platform
import shutil
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from protocol import SEP, SysexCodec, clean, make_pull_file, read_push_file  # noqa: E402

TO_FL = "FLM to FL"
NEEDS_SERVER_VERSION = 3
# Build of the app + FL script. Bump it (and SCRIPT_BUILD in the FL script) on
# every change to what they send each other or the server.
BUILD = 4
# Scripting API version from which every feature works (channel global index).
OLDEST_FULL_API = 33
FROM_FL = "FLM from FL"
DEFAULT_HOME = os.path.join(os.path.expanduser("~"), "Documents", "FLMultiplayer")


def say(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------
# Core logic (no MIDI or network specifics, so it can be tested)
# ---------------------------------------------------------------------------

class Bridge:
    def __init__(self, fl_send, home=DEFAULT_HOME, name="me"):
        self.fl_send_raw = fl_send     # function(bytes) that sends one SysEx to FL
        self.codec_out = SysexCodec()
        self.codec_in = SysexCodec()
        self.name = name
        self.home = home
        self.exchange = os.path.join(home, "exchange")
        self.received = os.path.join(home, "received")
        os.makedirs(self.exchange, exist_ok=True)
        os.makedirs(self.received, exist_ok=True)
        self.ws = None
        self.me = None
        self.welcomed = False
        self.first = False
        self.mirror = {}     # key -> [value, meta]: room state in server order
        self.notes = {}      # "pat.ch" -> entry
        self.pending = {}    # key -> value we sent and haven't seen echoed yet
        self.fl_ready = False
        self.synced = False
        self.ctx = None      # dict from FL: pat, ch, pat_name, ch_name, ppq, window
        self.script_build = None  # SCRIPT_BUILD reported by the FL script
        self.version_warnings = set()
        self.fl_api = 0       # FL's MIDI scripting API version (general.getVersion())
        self.fl_version = ""  # FL Studio's own version, e.g. 21.2.3.4004
        self.people = {}     # client id -> name, to label others' changes in FL
        self.fl_note_out = None  # function(note, velocity): plain MIDI note into FL
        self.link_transport = True   # pressing Play/Stop in FL does it for everyone
        self.follow_id = None        # person whose pattern this FL follows
        self._followed_pat = None
        self.clock_offset = 0.0      # server time - local time
        self._best_rtt = None
        self.events = []     # human-readable log, also used by tests
        self.room = None
        self.fatal = None    # set when the server refuses us (bad code): stop retrying
        self.listener = None  # function(kind, payload) for the app window

    def emit(self, kind, payload):
        if self.listener:
            try:
                self.listener(kind, payload)
            except Exception as e:  # never let the window break syncing
                say("listener error:", e)

    def note(self, text):
        self.events.append(text)
        say(text)
        self.emit("log", text)

    # -- to FL ---------------------------------------------------------------

    def fl(self, *fields):
        for msg in self.codec_out.encode(SEP.join(clean(f) for f in fields)):
            self.fl_send_raw(msg)

    # -- to server -------------------------------------------------------------

    async def server(self, msg):
        if self.ws is not None:
            await self.ws.send(json.dumps(msg))

    # -- sync ------------------------------------------------------------------

    def try_sync(self):
        if not (self.welcomed and self.fl_ready) or self.synced:
            return
        self.pending.clear()
        if not self.mirror:
            self.note("You're first in this room: sending your project's values.")
            self.fl("sync", "publish")
        else:
            self.note("Loading the room's %d values into FL..." % len(self.mirror))
            for key, (value, meta) in self.mirror.items():
                self.fl("set", key, value, meta)
            self.fl("sync", "adopt")
        self.synced = True

    # -- messages from FL -------------------------------------------------------

    async def on_fl_sysex(self, data):
        text = self.codec_in.decode(data)
        if text is None:
            return
        parts = text.split(SEP)
        cmd = parts[0]
        if cmd == "hello":
            if self.synced:
                self.note("FL reloaded a project: syncing it again.")
            else:
                self.fl_api = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
                self.fl_version = parts[3] if len(parts) > 3 else ""
                self.note("FL Studio %s is connected (scripting API %s)."
                          % (self.fl_version or "", self.fl_api or "?"))
                self.check_fl_api()
            build = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
            if build != self.script_build:
                self.script_build = build
                if build != BUILD:
                    text = ("The FL Multiplayer script in FL Studio is %s (this app is build %d). "
                            "In FL: Options > MIDI settings > Update MIDI scripts, or restart FL Studio."
                            % ("an older build" if build < BUILD else "a newer build", BUILD))
                    self.note(text)
                    self.emit("alert", text)
                asyncio.ensure_future(self.send_ctx())
            self.fl_ready = True
            self.synced = False
            self.emit("fl", True)
            self.try_sync()
        elif cmd == "synced":
            self.note("In sync. Watching %s values." % (parts[1] if len(parts) > 1 else "?"))
        elif cmd == "set" and len(parts) >= 3:
            if not self.synced:
                return
            key, value = parts[1], parts[2]
            meta = parts[3] if len(parts) > 3 else ""
            self.pending[key] = value
            await self.server({"t": "set", "key": key, "value": value, "meta": meta})
        elif cmd == "ctx" and len(parts) >= 6:
            self.ctx = {"pat": parts[1], "ch": parts[2], "pat_name": parts[3],
                        "ch_name": parts[4], "ppq": parts[5], "window": parts[6] if len(parts) > 6 else ""}
            self.write_pull()
            await self.send_ctx()
        elif cmd == "transport" and len(parts) >= 2:
            if self.synced and self.link_transport and self.ws is not None:
                msg = {"t": "transport", "action": parts[1], "t0": self.server_now()}
                if parts[1] == "play" and len(parts) >= 7:
                    msg.update(pos=float(parts[2]), mode=int(parts[3]), pat=int(parts[4]),
                               tempo=float(parts[5]), ppq=int(parts[6]))
                await self.server(msg)
        elif cmd == "bye":
            self.fl_ready = False
            self.synced = False
            self.emit("fl", False)
            self.note("FL Studio closed or the script was unloaded.")

    def check_fl_api(self):
        """Says what an older FL Studio can't do (see docs/fl-versions.md)."""
        api = self.fl_api
        if not api or api >= OLDEST_FULL_API:
            return
        missing = []
        if api < 4:
            missing.append("Play together")
        if api < 7:
            missing.append("tempo sync")
        if api < 8:
            missing.append("plugin knobs and channel pitch")
        if api < 13:
            missing.append("highlights of what others change")
        text = "Your FL Studio is older (scripting API %d)." % api
        if missing:
            text += " These won't work: %s." % ", ".join(missing)
        if api < 33:
            text += " Keep the Channel rack's group filter on \"All\" so channels line up."
        text += " Updating FL Studio fixes this."
        self.note(text)
        self.emit("alert", text)

    async def send_ctx(self):
        """Tells the room where we are in FL and which build we run."""
        ctx = {"app": BUILD, "script": self.script_build, "fl": self.fl_version, "api": self.fl_api}
        if self.ctx:
            ctx.update(pattern=self.ctx["pat_name"], channel=self.ctx["ch_name"], pat=self.ctx["pat"],
                       window=self.ctx["window"])
        if self.ws is not None:
            await self.server({"t": "ctx", "ctx": ctx})

    def check_versions(self, people):
        """Warns once per person whose app or FL script build differs from ours."""
        for p in people:
            if p["id"] == self.me:
                continue
            ctx = p.get("ctx") or {}
            app = ctx.get("app")
            script = ctx.get("script")
            if app is None and not ctx:
                continue  # just joined, hasn't reported yet
            problem = None
            if app != BUILD:
                problem = "app build %s (yours is %d)" % (app if app is not None else "older than 4", BUILD)
            elif script is not None and script != BUILD:
                problem = "FL script build %s (yours is %d)" % (script, BUILD)
            if problem is None:
                continue
            key = (p["id"], problem)
            if key in self.version_warnings:
                continue
            self.version_warnings.add(key)
            text = ("%s is on a different version: %s. Some sync won't work until you both run the "
                    "same build (get the latest app, then Update MIDI scripts in FL)." % (p["name"], problem))
            self.note(text)
            self.emit("alert", text)

    # -- messages from the server ------------------------------------------------

    async def on_server(self, msg):
        t = msg.get("t")
        if t == "welcome":
            self.me = msg["you"]
            self.first = msg["first"]
            self.mirror = dict(msg.get("state", {}))
            self.notes = dict(msg.get("notes", {}))
            self.welcomed = True
            self.synced = False
            self.room = msg.get("room", self.room)
            self.people = {p["id"]: p["name"] for p in msg.get("people", [])}
            self.emit("room", self.room)
            asyncio.ensure_future(self.sync_clock())
            asyncio.ensure_future(self.send_ctx())
            self.emit("people", msg.get("people", []))
            names = ", ".join(p["name"] for p in msg.get("people", []))
            self.note("Joined the room. Here now: %s" % names)
            if int(msg.get("version", 1)) < NEEDS_SERVER_VERSION:
                text = ("The room server is out of date, so Play together and Live keys won't work. "
                        "Whoever runs it: pull the latest code and redeploy it.")
                self.note(text)
                self.emit("alert", text)
            if msg.get("project"):
                p = msg["project"]
                if p["by"] != self.name:
                    self.note("Downloading the shared project %s (from %s)..." % (p["name"], p["by"]))
                    await self.server({"t": "get_project"})
            if not self.fl_ready:
                # Ask the script to introduce itself in case FL was already open.
                self.fl("ping")
            self.try_sync()
        elif t == "set":
            key, value, meta = msg["key"], msg["value"], msg.get("meta", "")
            self.mirror[key] = [value, meta]
            if msg.get("by") == self.me:
                if self.pending.get(key) == value:
                    del self.pending[key]
                return
            if key in self.pending:
                # Our newer edit is on its way and the server will order it after this one.
                return
            if self.synced:
                self.fl("set", key, value, meta, self.people.get(msg.get("by"), ""))
        elif t == "time":
            import time as _t
            now = _t.time()
            rtt = now - float(msg["c"])
            if self._best_rtt is None or rtt < self._best_rtt:
                self._best_rtt = rtt
                self.clock_offset = float(msg["s"]) - (float(msg["c"]) + rtt / 2)
        elif t == "transport":
            if msg.get("by") == self.me or not (self.synced and self.link_transport):
                return
            who = self.people.get(msg.get("by"), "")
            if msg.get("action") == "play":
                # They started a moment ago: start where their song is *now*.
                elapsed = max(0.0, min(5.0, self.server_now() - float(msg.get("t0") or 0)))
                ticks = float(msg["pos"]) + elapsed * float(msg["tempo"]) / 60.0 * int(msg["ppq"])
                self.fl("transport", "play", int(ticks), msg["mode"], msg["pat"], who)
            else:
                self.fl("transport", "stop", "", "", "", who)
            self.emit("log", "%s pressed %s" % (who, "Play" if msg.get("action") == "play" else "Stop"))
        elif t == "note":
            if msg.get("by") != self.me and self.synced:
                who = self.people.get(msg.get("by"), "")
                self.fl("note", msg.get("ch", -1), msg["n"], msg["v"], who)
                if msg["v"] and who:
                    self.emit("playing", who)
        elif t == "notes":
            key = msg["key"]
            self.notes[key] = msg
            if msg.get("by") != self.name:
                text = "%s sent new notes for %s. Open that piano roll and run 'FLM Pull notes'." % (
                    msg["by"], msg.get("label", key))
                self.note(text)
                self.emit("alert", text)
            self.write_pull()
        elif t == "people":
            self.people = {p["id"]: p["name"] for p in msg["people"]}
            self.apply_follow(msg["people"])
            self.check_versions(msg["people"])
            names = ", ".join(p["name"] for p in msg["people"])
            if names != getattr(self, "_last_names", None):
                self._last_names = names
                self.note("In the room: %s" % names)
            self.emit("people", msg["people"])
        elif t == "project":
            path = os.path.join(self.received, os.path.basename(msg["name"]))
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(msg["data"]))
            self.note("Project from %s saved to %s. Open it in FL to work on the same song." % (msg["by"], path))
            self.emit("project", {"path": path, "by": msg["by"], "mine": msg["by"] == self.name})
        elif t == "reset":
            self.save_snapshot(msg.get("by", "someone"))
            self.mirror.clear()
            self.notes.clear()
            self.pending.clear()
            self.note("%s made their project the room's version. You'll get their values automatically. "
                      "If you don't have that same project open, ask them to share it." % msg["by"])
        elif t == "error":
            self.fatal = msg["msg"]
            self.note("Server said: %s" % msg["msg"])
            self.emit("error", msg["msg"])

    # -- together: clock, follow -------------------------------------------------------

    def server_now(self):
        import time as _t
        return _t.time() + self.clock_offset

    async def sync_clock(self):
        import time as _t
        self._best_rtt = None
        for _ in range(5):
            await self.server({"t": "time", "c": _t.time()})
            await asyncio.sleep(0.2)

    def set_follow(self, person_id):
        self.follow_id = person_id
        self._followed_pat = None

    def apply_follow(self, people):
        if self.follow_id is None or not self.synced:
            return
        for p in people:
            if p["id"] == self.follow_id:
                pat = (p.get("ctx") or {}).get("pat")
                if pat and pat != self._followed_pat:
                    self._followed_pat = pat
                    self.fl("follow", pat, p["name"])

    # -- swap snapshots -------------------------------------------------------------------

    def save_snapshot(self, by):
        """Keeps the room's values from before a 'Use my version' swap, so it can be undone."""
        if not self.mirror or getattr(self, "_snap_for", None) == (by, len(self.mirror)):
            return
        self._snap_for = (by, len(self.mirror))
        import time
        self.snapshot = dict(self.mirror)
        folder = os.path.join(self.home, "snapshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("before-swap-%Y%m%d-%H%M%S.json"))
        with open(path, "w") as fh:
            json.dump({"by": by, "values": self.snapshot}, fh)
        self.note("Saved the values from before %s's swap. Click 'Undo swap' to bring them back." % by)
        self.emit("snapshot", path)

    async def undo_swap(self):
        snap = getattr(self, "snapshot", None)
        if not snap:
            self.note("There's no swap to undo yet.")
            return
        for key, (value, meta) in snap.items():
            self.fl("set", key, value, meta)
            self.pending[key] = value
            await self.server({"t": "set", "key": key, "value": value, "meta": meta})
        self.note("Brought back %d values from before the swap, for everyone." % len(snap))

    # -- live keys ---------------------------------------------------------------------

    async def local_note(self, note, velocity):
        """A key on this person's keyboard: play it in their FL and send it to the room."""
        if self.fl_note_out:
            self.fl_note_out(note, velocity)  # plain MIDI, so FL plays and records it like a keyboard
        ch = int(self.ctx["ch"]) if self.ctx and self.ctx["ch"].lstrip("-").isdigit() else -1
        await self.server({"t": "note", "n": note, "v": velocity, "ch": ch})

    # -- notes through the exchange folder ----------------------------------------

    def ctx_key(self):
        return None if not self.ctx else "%s.%s" % (self.ctx["pat"], self.ctx["ch"])

    def write_pull(self):
        key = self.ctx_key()
        entry = self.notes.get(key) if key else None
        if entry:
            text = make_pull_file(entry["ppq"], "%s, %s" % (entry["by"], entry.get("label", "")), entry["lines"])
        else:
            text = make_pull_file(None, "", [])
        tmp = os.path.join(self.exchange, "pull.tmp")
        with open(tmp, "w") as fh:
            fh.write(text)
        os.replace(tmp, os.path.join(self.exchange, "pull.txt"))

    async def check_push(self):
        path = os.path.join(self.exchange, "push.txt")
        if not os.path.exists(path):
            return
        try:
            with open(path) as fh:
                parsed = read_push_file(fh.read())
        except OSError:
            return
        if parsed is None:
            return  # still being written
        os.remove(path)
        if not self.ctx or not self.synced:
            self.note("Got notes from the piano roll, but FL isn't linked yet, so they weren't sent.")
            return
        ppq, lines = parsed
        label = "%s / %s" % (self.ctx["pat_name"], self.ctx["ch_name"])
        await self.server({"t": "notes", "key": self.ctx_key(), "ppq": ppq, "lines": lines, "label": label})
        self.note("Sent %d notes for %s." % (len(lines), label))

    # -- typed commands -------------------------------------------------------------

    async def command(self, line):
        parts = line.strip().split(maxsplit=1)
        if not parts:
            return
        cmd = parts[0].lower()
        if cmd == "share" and len(parts) == 2:
            path = os.path.expanduser(parts[1].strip('"'))
            with open(path, "rb") as fh:
                data = base64.b64encode(fh.read()).decode("ascii")
            await self.server({"t": "project", "name": os.path.basename(path), "data": data})
            self.note("Shared %s with the room." % path)
        elif cmd == "get":
            await self.server({"t": "get_project"})
        elif cmd == "undo-swap":
            await self.undo_swap()
        elif cmd == "publish":
            # Make this FL's project the room's truth.
            self.save_snapshot(self.name)
            await self.server({"t": "reset"})
            self.mirror.clear()
            self.synced = False
            self.fl_ready and self.try_sync()
        elif cmd == "resync":
            self.synced = False
            self.try_sync()
        else:
            self.note("Commands: share <file.flp or .zip>, get, publish, undo-swap, resync, quit")


# ---------------------------------------------------------------------------
# MIDI and network plumbing
# ---------------------------------------------------------------------------

def open_ports():
    import mido
    if platform.system() == "Darwin":
        # macOS can create virtual ports itself.
        out_port = mido.open_output(TO_FL, virtual=True)
        in_name = FROM_FL
        in_port = lambda cb: mido.open_input(in_name, virtual=True, callback=cb)  # noqa: E731
        return out_port, in_port

    def find(names, want):
        for n in names:
            if n.startswith(want):
                return n
        raise RuntimeError("Can't find the MIDI port '%s'. Create it in loopMIDI (see README). Ports seen: %s"
                         % (want, ", ".join(names) or "none"))

    out_port = mido.open_output(find(mido.get_output_names(), TO_FL))
    in_name = find(mido.get_input_names(), FROM_FL)
    return out_port, (lambda cb: mido.open_input(in_name, callback=cb))


class MidiLink:
    """Opens the virtual MIDI ports and feeds FL's SysEx into an asyncio queue."""

    def __init__(self, loop):
        import mido
        self.mido = mido
        self.incoming = asyncio.Queue()
        self.out_port, open_in = open_ports()

        def on_midi(msg):
            if msg.type == "sysex":
                loop.call_soon_threadsafe(self.incoming.put_nowait, bytes([0xF0] + list(msg.data) + [0xF7]))

        self.in_port = open_in(on_midi)

    def send(self, data):
        self.out_port.send(self.mido.Message("sysex", data=list(data[1:-1])))

    def send_note(self, note, velocity):
        kind = "note_on" if velocity else "note_off"
        self.out_port.send(self.mido.Message(kind, note=note & 127, velocity=velocity & 127))

    def close(self):
        for p in (self.in_port, self.out_port):
            try:
                p.close()
            except Exception:
                pass


async def run_bridge(bridge, link, url, room, password="", create=False, create_if_missing=False):
    """Runs one session: MIDI pump, notes pump and the server connection."""

    async def pump_fl():
        while True:
            await bridge.on_fl_sysex(await link.incoming.get())

    async def pump_push():
        while True:
            await asyncio.sleep(0.3)
            try:
                await bridge.check_push()
            except Exception as e:
                say("Could not send notes:", e)

    async def pump_ping():
        # FL drops messages sent before its controller is fully set up, so keep
        # asking the script to say hello until it does.
        while True:
            await asyncio.sleep(2)
            if bridge.welcomed and not bridge.fl_ready:
                bridge.fl("ping")

    tasks = [asyncio.create_task(pump_fl()), asyncio.create_task(pump_push()), asyncio.create_task(pump_ping())]
    try:
        await connect_loop(bridge, url, room, password, bridge.name, create=create,
                           create_if_missing=create_if_missing)
    finally:
        for t in tasks:
            t.cancel()


async def run(args):
    loop = asyncio.get_running_loop()
    link = MidiLink(loop)
    bridge = Bridge(link.send, home=args.home, name=args.name)
    say("MIDI ports open. Exchange folder: %s" % bridge.exchange)

    lines = asyncio.Queue()

    def read_stdin():
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, "quit")

    threading.Thread(target=read_stdin, daemon=True).start()

    async def pump_cmds():
        while True:
            line = await lines.get()
            if line.strip().lower() == "quit":
                raise KeyboardInterrupt
            try:
                await bridge.command(line)
            except Exception as e:
                say("Command failed:", e)

    cmds = asyncio.create_task(pump_cmds())
    try:
        await run_bridge(bridge, link, args.server, args.room, args.password,
                         create=args.room is None, create_if_missing=True)
    finally:
        cmds.cancel()
        link.close()


async def connect_loop(bridge, url, room, password, name, retry=3, create=False, create_if_missing=False):
    """Stays connected to the server, reconnecting after drops, until refused or cancelled."""
    import websockets
    # Packaged builds ship a Python without the system CA store, so verify wss://
    # against certifi's bundle. ws:// (local, no TLS) needs no context, and keeping
    # the import in this branch means local/test runs don't require certifi.
    ssl_ctx = None
    if url.startswith("wss://"):
        import ssl
        try:
            import certifi
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:  # fall back to the system's certificates
            ssl_ctx = ssl.create_default_context()
    while True:
        try:
            async with websockets.connect(url, ssl=ssl_ctx, max_size=256 * 1024 * 1024, open_timeout=10) as ws:
                bridge.ws = ws
                bridge.emit("server", True)
                await ws.send(json.dumps({"t": "join", "room": room, "password": password, "name": name,
                                          "create": create, "create_if_missing": create_if_missing}))
                async for raw in ws:
                    await bridge.on_server(json.loads(raw))
                    if bridge.room and create:
                        # Reconnect to the room we made, don't make another.
                        room, create = bridge.room, False
        except (OSError, websockets.ConnectionClosed, websockets.InvalidURI, websockets.InvalidHandshake,
                asyncio.TimeoutError) as e:
            reason = str(e) or type(e).__name__
            if url.startswith("wss://"):
                reason += " (if this server has no HTTPS in front of it, use ws://ADDRESS:8765 instead)"
            elif "refused" in reason.lower():
                reason += " (is the server running, and is the port right?)"
            bridge.note("Can't reach the server at %s: %s. Retrying in %d s..." % (url, reason, retry))
        bridge.ws = None
        bridge.welcomed = False
        bridge.synced = False
        bridge.emit("server", False)
        if bridge.fatal:
            return
        await asyncio.sleep(retry)


# ---------------------------------------------------------------------------
# Installing the FL scripts
# ---------------------------------------------------------------------------

def scripts_dir():
    """The fl_scripts folder, next to this file or inside a packaged app."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "fl_scripts")
    return os.path.join(os.path.dirname(HERE), "fl_scripts")


def documents_dirs():
    """Possible Documents folders. On Windows the real one is often moved into OneDrive."""
    dirs = []
    if platform.system() == "Windows":
        try:
            import ctypes
            from ctypes import wintypes
            import uuid

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

            u = uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")  # FOLDERID_Documents
            g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                dirs.append(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:
            pass
        home = os.path.expanduser("~")
        for name in os.listdir(home) if os.path.isdir(home) else []:
            if name.lower().startswith("onedrive"):
                for docs in ("Documents", "Documenten", "Dokumente", "Documentos"):
                    dirs.append(os.path.join(home, name, docs))
    dirs.append(os.path.join(os.path.expanduser("~"), "Documents"))
    return dirs


def fl_settings_dir(override=None):
    """FL Studio's user-data Settings folder (it holds Hardware and Piano roll scripts)."""
    if override:
        return override
    candidates = [os.path.join(d, "Image-Line", "FL Studio", "Settings") for d in documents_dirs()]
    for c in candidates:
        if os.path.isdir(c):
            return c
    return candidates[0]


def install(args):
    settings = fl_settings_dir(args.fl_settings)
    if not os.path.isdir(settings):
        raise SystemExit("Can't find FL's settings folder at %s. Pass --fl-settings with the folder "
                         "that has 'Hardware' and 'Piano roll scripts' in it." % settings)
    install_scripts(settings, args.home)


def install_scripts(settings, home=DEFAULT_HOME):
    """Copies the FL scripts into FL's settings folder. Returns the folders written."""
    src = scripts_dir()
    hw = os.path.join(settings, "Hardware", "FL Multiplayer")
    os.makedirs(hw, exist_ok=True)
    shutil.copy(os.path.join(src, "device_FLMultiplayer.py"), hw)
    pr = os.path.join(settings, "Piano roll scripts")
    os.makedirs(pr, exist_ok=True)
    exchange = os.path.join(home, "exchange").replace("\\", "/")
    os.makedirs(exchange, exist_ok=True)
    for fn in ("FLM Push notes.pyscript", "FLM Pull notes.pyscript"):
        with open(os.path.join(src, fn)) as fh:
            text = fh.read().replace("__FLM_EXCHANGE__", exchange)
        with open(os.path.join(pr, fn), "w") as fh:
            fh.write(text)
    say("Installed the controller script to %s" % hw)
    say("Installed the piano roll scripts to %s" % pr)
    say("Exchange folder: %s" % exchange)
    return hw, pr


def main():
    ap = argparse.ArgumentParser(description="FL Multiplayer bridge")
    ap.add_argument("--home", default=DEFAULT_HOME, help="where exchange and received files go")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install", help="copy the scripts into FL Studio's settings folder")
    i.add_argument("--fl-settings", default=None)
    r = sub.add_parser("run", help="connect FL Studio to a room")
    r.add_argument("--server", required=True, help="e.g. ws://192.168.1.20:8765")
    r.add_argument("--room", default=None, help="room code; leave out to start a new room")
    r.add_argument("--password", default="")
    r.add_argument("--name", default=platform.node()[:24] or "someone")
    args = ap.parse_args()
    if args.cmd == "install":
        install(args)
    else:
        try:
            asyncio.run(run(args))
        except KeyboardInterrupt:
            say("Bye.")


if __name__ == "__main__":
    main()
