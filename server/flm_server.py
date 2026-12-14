"""FL Multiplayer relay server.

Holds rooms. Each room keeps the latest value of every synced key, the latest
notes pushed for each pattern/channel, and the last shared project file, so
people who join late (or reconnect) catch up. The server decides the order of
edits: every edit is broadcast to everyone in the room, sender included, which
lets each client converge on the same "last write wins" result.

Run:  python flm_server.py --port 8765 [--data ./rooms]
"""

import argparse
import asyncio
import hmac
import itertools
import json
import logging
import os
import re
import secrets
import time

import websockets

log = logging.getLogger("flm-server")

# Bumped whenever clients need new server features (apps warn when the server is older).
SERVER_VERSION = 3  # 2: live keys; 3: play together (clock sync, transport)
MAX_MESSAGE = 256 * 1024 * 1024  # project files can be large
ROOM_NAME = re.compile(r"^[A-Za-z0-9 _.-]{1,40}$")
ROOM_IDLE_DAYS = 30
MAX_BAD_JOINS = 10  # per address per 10 minutes

WORDS = (
    "AMBER BASS BEAT BLUE BOLD BRASS BRIGHT CALM CEDAR CHORD CLOUD COAST COPPER CORAL CRISP DAWN "
    "DEEP DELTA DRUM DUSK ECHO EMBER FERN FIRE FLUTE FOX FROST GLOW GOLD GROOVE HARBOR HAZE "
    "HONEY IRON IVORY JADE JAZZ KEY LAKE LEMON LUNAR MAPLE MARBLE METRO MINT MIST MOON NEON "
    "NOVA OAK OCEAN OLIVE ONYX ORBIT PEARL PINE PIXEL PLUM POLAR PULSE QUARTZ RAIN RAVEN REED "
    "RHYTHM RIVER ROBIN ROSE RUBY SAGE SALT SILK SILVER SKY SLATE SNARE SOLAR SONIC SPARK STONE "
    "STORM SUGAR SUMMIT SUN SWIFT TEMPO THUNDER TIDE TIGER TOPAZ TRACK TULIP VELVET VINYL VIOLET "
    "WAVE WILLOW WIND WINTER WOLF ZEN ZEPHYR APEX ARROW ATLAS AURA BLAZE BLOOM CANYON CIPHER COMET "
    "CROWN CRYSTAL DUNE FALCON FLARE GLACIER HALO HAVEN INDIGO LOTUS MESA NECTAR OASIS PRISM"
).split()


def new_code(taken):
    while True:
        code = "%s-%s-%02d" % (secrets.choice(WORDS), secrets.choice(WORDS), secrets.randbelow(100))
        if code not in taken:
            return code


class Room:
    def __init__(self, name, password):
        self.name = name
        self.password = password
        self.state = {}    # key -> [value, meta]
        self.notes = {}    # "pat.ch" -> {"ppq", "lines", "label", "by"}
        self.project = None  # {"name", "data" (base64), "by", "at"}
        self.clients = {}  # client id -> Client
        self.dirty = False
        self.last_used = time.time()

    def to_json(self):
        return {"password": self.password, "state": self.state, "notes": self.notes, "project": self.project,
                "last_used": self.last_used}

    @classmethod
    def from_json(cls, name, d):
        r = cls(name, d.get("password", ""))
        r.state = d.get("state", {})
        r.notes = d.get("notes", {})
        r.project = d.get("project")
        r.last_used = d.get("last_used", time.time())
        return r


class Client:
    def __init__(self, ws, cid, name):
        self.ws = ws
        self.id = cid
        self.name = name
        self.ctx = {}


class Server:
    def __init__(self, data_dir=None):
        self.rooms = {}
        self.ids = itertools.count(1)
        self.bad_joins = {}  # address -> [timestamps]
        self.data_dir = data_dir
        if data_dir:
            os.makedirs(data_dir, exist_ok=True)
            for fn in os.listdir(data_dir):
                if fn.endswith(".json"):
                    try:
                        with open(os.path.join(data_dir, fn)) as fh:
                            name = fn[:-5]
                            self.rooms[name] = Room.from_json(name, json.load(fh))
                    except Exception as e:
                        log.warning("could not load room %s: %s", fn, e)

    # -- persistence -------------------------------------------------------

    async def saver(self):
        while True:
            await asyncio.sleep(5)
            self.save_dirty()

    def expire(self):
        cutoff = time.time() - ROOM_IDLE_DAYS * 86400
        for name in [n for n, r in self.rooms.items() if not r.clients and r.last_used < cutoff]:
            del self.rooms[name]
            if self.data_dir:
                try:
                    os.remove(os.path.join(self.data_dir, name + ".json"))
                except OSError:
                    pass

    def too_many_bad_joins(self, addr):
        now = time.time()
        recent = [t for t in self.bad_joins.get(addr, []) if now - t < 600]
        self.bad_joins[addr] = recent
        return len(recent) >= MAX_BAD_JOINS

    def save_dirty(self):
        self.expire()
        if not self.data_dir:
            return
        for room in self.rooms.values():
            if room.dirty:
                room.dirty = False
                path = os.path.join(self.data_dir, room.name + ".json")
                with open(path + ".tmp", "w") as fh:
                    json.dump(room.to_json(), fh)
                os.replace(path + ".tmp", path)

    # -- helpers -----------------------------------------------------------

    @staticmethod
    async def send(client, msg):
        try:
            await client.ws.send(json.dumps(msg))
        except websockets.ConnectionClosed:
            pass

    async def broadcast(self, room, msg):
        data = json.dumps(msg)
        await asyncio.gather(*(self._raw(c, data) for c in list(room.clients.values())))

    @staticmethod
    async def _raw(client, data):
        try:
            await client.ws.send(data)
        except websockets.ConnectionClosed:
            pass

    def people(self, room):
        return [{"id": c.id, "name": c.name, "ctx": c.ctx} for c in room.clients.values()]

    # -- connection handler -------------------------------------------------

    async def handler(self, ws):
        client = room = None
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if hello.get("t") != "join":
                await ws.send(json.dumps({"t": "error", "msg": "expected join"}))
                return
            addr = (ws.remote_address or ("?",))[0]
            if self.too_many_bad_joins(addr):
                await ws.send(json.dumps({"t": "error", "msg": "Too many wrong room codes. Wait 10 minutes."}))
                return
            password = str(hello.get("password", ""))
            if hello.get("create"):
                name = new_code(self.rooms)
                room = self.rooms[name] = Room(name, password)
                room.dirty = True
            else:
                name = str(hello.get("room", "")).strip().upper().replace(" ", "-")
                room = self.rooms.get(name)
                if room is None and hello.get("create_if_missing") and ROOM_NAME.match(name):
                    room = self.rooms[name] = Room(name, password)
                    room.dirty = True
                if room is None or not hmac.compare_digest(room.password, password):
                    self.bad_joins.setdefault(addr, []).append(time.time())
                    msg = "No room with that code." if room is None else "Wrong password."
                    await ws.send(json.dumps({"t": "error", "msg": msg}))
                    return
            client = Client(ws, next(self.ids), str(hello.get("name", "someone"))[:24])
            first = not room.clients and not room.state
            room.clients[client.id] = client
            room.last_used = time.time()
            await self.send(client, {
                "t": "welcome", "you": client.id, "first": first, "room": room.name, "version": SERVER_VERSION,
                "state": room.state, "notes": room.notes,
                "project": {k: v for k, v in room.project.items() if k != "data"} if room.project else None,
                "people": self.people(room),
            })
            log.info("%s joined %s (%d here)", client.name, room.name, len(room.clients))
            await self.broadcast(room, {"t": "people", "people": self.people(room)})

            async for raw in ws:
                msg = json.loads(raw)
                await self.on_message(room, client, msg)
        except (asyncio.TimeoutError, websockets.ConnectionClosed, json.JSONDecodeError):
            pass
        finally:
            if room is not None and client is not None and client.id in room.clients:
                del room.clients[client.id]
                log.info("%s left %s", client.name, room.name)
                await self.broadcast(room, {"t": "people", "people": self.people(room)})

    async def on_message(self, room, client, msg):
        t = msg.get("t")
        if t == "set":
            key, value, meta = str(msg["key"]), str(msg["value"]), str(msg.get("meta", ""))
            room.state[key] = [value, meta]
            room.dirty = True
            await self.broadcast(room, {"t": "set", "key": key, "value": value, "meta": meta, "by": client.id})
        elif t == "notes":
            key = str(msg["key"])
            entry = {"ppq": int(msg["ppq"]), "lines": list(msg["lines"]), "label": str(msg.get("label", "")),
                     "by": client.name, "at": time.time()}
            room.notes[key] = entry
            room.dirty = True
            await self.broadcast(room, {"t": "notes", "key": key, **entry})
        elif t == "note":
            # Live keys: relay to everyone else right away; nothing is stored.
            msg = json.dumps({"t": "note", "n": int(msg["n"]) & 127, "v": int(msg["v"]) & 127,
                              "ch": int(msg.get("ch", -1)), "by": client.id})
            await asyncio.gather(*(self._raw(c, msg) for c in list(room.clients.values()) if c is not client))
        elif t == "time":
            await self.send(client, {"t": "time", "c": msg.get("c"), "s": time.time()})
        elif t == "transport":
            out = {k: msg.get(k) for k in ("action", "pos", "mode", "pat", "tempo", "ppq", "t0")}
            out.update(t="transport", by=client.id)
            data = json.dumps(out)
            await asyncio.gather(*(self._raw(c, data) for c in list(room.clients.values()) if c is not client))
        elif t == "ctx":
            client.ctx = msg.get("ctx", {})
            await self.broadcast(room, {"t": "people", "people": self.people(room)})
        elif t == "project":
            room.project = {"name": os.path.basename(str(msg["name"])), "data": msg["data"],
                            "by": client.name, "at": time.time()}
            room.dirty = True
            await self.broadcast(room, {"t": "project", **room.project})
        elif t == "get_project":
            if room.project:
                await self.send(client, {"t": "project", **room.project})
        elif t == "reset":
            # Someone loaded a new project: forget old values so they republish.
            room.state.clear()
            room.notes.clear()
            room.dirty = True
            await self.broadcast(room, {"t": "reset", "by": client.name})


async def main(host, port, data_dir):
    server = Server(data_dir)
    async with websockets.serve(server.handler, host, port, max_size=MAX_MESSAGE):
        log.info("FL Multiplayer server on ws://%s:%d", host, port)
        await server.saver()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="FL Multiplayer relay server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    ap.add_argument("--data", default=os.environ.get("FLM_DATA"), help="folder to keep rooms in between restarts")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main(a.host, a.port, a.data))
