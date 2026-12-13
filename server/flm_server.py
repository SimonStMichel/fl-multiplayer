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
import time

import websockets

log = logging.getLogger("flm-server")

MAX_MESSAGE = 256 * 1024 * 1024  # project files can be large
ROOM_NAME = re.compile(r"^[A-Za-z0-9 _.-]{1,40}$")


class Room:
    def __init__(self, name, password):
        self.name = name
        self.password = password
        self.state = {}    # key -> [value, meta]
        self.notes = {}    # "pat.ch" -> {"ppq", "lines", "label", "by"}
        self.project = None  # {"name", "data" (base64), "by", "at"}
        self.clients = {}  # client id -> Client
        self.dirty = False

    def to_json(self):
        return {"password": self.password, "state": self.state, "notes": self.notes, "project": self.project}

    @classmethod
    def from_json(cls, name, d):
        r = cls(name, d.get("password", ""))
        r.state = d.get("state", {})
        r.notes = d.get("notes", {})
        r.project = d.get("project")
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

    def save_dirty(self):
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
            name = str(hello.get("room", ""))
            if not ROOM_NAME.match(name):
                await ws.send(json.dumps({"t": "error", "msg": "room names use letters, digits, space, _ . - (max 40)"}))
                return
            password = str(hello.get("password", ""))
            room = self.rooms.get(name)
            if room is None:
                room = self.rooms[name] = Room(name, password)
                room.dirty = True
            elif not hmac.compare_digest(room.password, password):
                await ws.send(json.dumps({"t": "error", "msg": "wrong password"}))
                return
            client = Client(ws, next(self.ids), str(hello.get("name", "someone"))[:24])
            first = not room.clients and not room.state
            room.clients[client.id] = client
            await self.send(client, {
                "t": "welcome", "you": client.id, "first": first,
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
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=None, help="folder to keep rooms in between restarts")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main(a.host, a.port, a.data))
