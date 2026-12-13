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
        self.ctx = None      # dict from FL: pat, ch, pat_name, ch_name, ppq
        self.events = []     # human-readable log, also used by tests

    def note(self, text):
        self.events.append(text)
        say(text)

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
                self.note("FL Studio is connected (version %s)." % (parts[1] if len(parts) > 1 else "?"))
            self.fl_ready = True
            self.synced = False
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
                        "ch_name": parts[4], "ppq": parts[5]}
            self.write_pull()
            await self.server({"t": "ctx", "ctx": {"pattern": parts[3], "channel": parts[4]}})
        elif cmd == "bye":
            self.fl_ready = False
            self.synced = False
            self.note("FL Studio closed or the script was unloaded.")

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
            names = ", ".join(p["name"] for p in msg.get("people", []))
            self.note("Joined the room. Here now: %s" % names)
            if msg.get("project"):
                p = msg["project"]
                self.note("Shared project in this room: %s (from %s). Type 'get' to download it." % (p["name"], p["by"]))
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
                self.fl("set", key, value, meta)
        elif t == "notes":
            key = msg["key"]
            self.notes[key] = msg
            if msg.get("by") != self.name:
                self.note("%s pushed notes for %s. Open that piano roll and run 'FLM Pull notes'." % (msg["by"], msg.get("label", key)))
            self.write_pull()
        elif t == "people":
            names = ", ".join(
                p["name"] + (" (%s)" % p["ctx"].get("pattern", "") if p.get("ctx") else "") for p in msg["people"])
            self.note("In the room: %s" % names)
        elif t == "project":
            path = os.path.join(self.received, os.path.basename(msg["name"]))
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(msg["data"]))
            self.note("Project from %s saved to %s. Open it in FL to work on the same song." % (msg["by"], path))
        elif t == "reset":
            self.mirror.clear()
            self.notes.clear()
            self.pending.clear()
            self.note("%s started fresh with their project. Open the same project, then type 'resync'." % msg["by"])
        elif t == "error":
            self.note("Server said: %s" % msg["msg"])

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
        elif cmd == "publish":
            # Make this FL's project the room's truth.
            await self.server({"t": "reset"})
            self.mirror.clear()
            self.synced = False
            self.fl_ready and self.try_sync()
        elif cmd == "resync":
            self.synced = False
            self.try_sync()
        else:
            self.note("Commands: share <file.flp or .zip>, get, publish, resync, quit")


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
        raise SystemExit("Can't find the MIDI port '%s'. Create it in loopMIDI (see README). Ports seen: %s"
                         % (want, ", ".join(names) or "none"))

    out_port = mido.open_output(find(mido.get_output_names(), TO_FL))
    in_name = find(mido.get_input_names(), FROM_FL)
    return out_port, (lambda cb: mido.open_input(in_name, callback=cb))


async def run(args):
    import mido

    loop = asyncio.get_running_loop()
    out_port, open_in = open_ports()

    def fl_send(data):
        out_port.send(mido.Message("sysex", data=list(data[1:-1])))

    bridge = Bridge(fl_send, home=args.home, name=args.name)
    incoming = asyncio.Queue()

    def on_midi(msg):
        if msg.type == "sysex":
            loop.call_soon_threadsafe(incoming.put_nowait, bytes([0xF0] + list(msg.data) + [0xF7]))

    in_port = open_in(on_midi)  # noqa: F841 (keep a reference so it stays open)
    say("MIDI ports open. Exchange folder: %s" % bridge.exchange)

    lines = asyncio.Queue()

    def read_stdin():
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, "quit")

    threading.Thread(target=read_stdin, daemon=True).start()

    async def pump_fl():
        while True:
            await bridge.on_fl_sysex(await incoming.get())

    async def pump_push():
        while True:
            await asyncio.sleep(0.3)
            await bridge.check_push()

    async def pump_cmds():
        while True:
            line = await lines.get()
            if line.strip().lower() == "quit":
                raise KeyboardInterrupt
            try:
                await bridge.command(line)
            except Exception as e:
                say("Command failed:", e)

    tasks = [asyncio.create_task(pump_fl()), asyncio.create_task(pump_push()), asyncio.create_task(pump_cmds())]
    try:
        await connect_loop(bridge, args.server, args.room, args.password, args.name)
    finally:
        for t in tasks:
            t.cancel()


async def connect_loop(bridge, url, room, password, name, retry=3):
    import websockets
    while True:
        try:
            async with websockets.connect(url, max_size=256 * 1024 * 1024) as ws:
                bridge.ws = ws
                await ws.send(json.dumps({"t": "join", "room": room, "password": password, "name": name}))
                async for raw in ws:
                    await bridge.on_server(json.loads(raw))
        except (OSError, websockets.ConnectionClosed) as e:
            say("Lost the server (%s). Retrying in %d s..." % (e, retry))
        bridge.ws = None
        bridge.welcomed = False
        bridge.synced = False
        await asyncio.sleep(retry)


# ---------------------------------------------------------------------------
# Installing the FL scripts
# ---------------------------------------------------------------------------

def fl_settings_dir(override=None):
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), "Documents", "Image-Line", "FL Studio", "Settings")


def install(args):
    settings = fl_settings_dir(args.fl_settings)
    if not os.path.isdir(settings):
        raise SystemExit("Can't find FL's settings folder at %s. Pass --fl-settings with the folder "
                         "that has 'Hardware' and 'Piano roll scripts' in it." % settings)
    src = os.path.join(os.path.dirname(HERE), "fl_scripts")
    hw = os.path.join(settings, "Hardware", "FL Multiplayer")
    os.makedirs(hw, exist_ok=True)
    shutil.copy(os.path.join(src, "device_FLMultiplayer.py"), hw)
    pr = os.path.join(settings, "Piano roll scripts")
    os.makedirs(pr, exist_ok=True)
    exchange = os.path.join(args.home, "exchange").replace("\\", "/")
    os.makedirs(exchange, exist_ok=True)
    for fn in ("FLM Push notes.pyscript", "FLM Pull notes.pyscript"):
        with open(os.path.join(src, fn)) as fh:
            text = fh.read().replace("__FLM_EXCHANGE__", exchange)
        with open(os.path.join(pr, fn), "w") as fh:
            fh.write(text)
    say("Installed the controller script to %s" % hw)
    say("Installed the piano roll scripts to %s" % pr)
    say("Exchange folder: %s" % exchange)


def main():
    ap = argparse.ArgumentParser(description="FL Multiplayer bridge")
    ap.add_argument("--home", default=DEFAULT_HOME, help="where exchange and received files go")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install", help="copy the scripts into FL Studio's settings folder")
    i.add_argument("--fl-settings", default=None)
    r = sub.add_parser("run", help="connect FL Studio to a room")
    r.add_argument("--server", required=True, help="e.g. ws://192.168.1.20:8765")
    r.add_argument("--room", required=True)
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
