"""End-to-end tests: real relay server, real bridges, two simulated FL Studios."""

import asyncio
import os
import socket
import sys

import pytest
import websockets

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "bridge"))
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.dirname(__file__))

import flm_bridge  # noqa: E402
import flm_server  # noqa: E402
from fake_fl import FakeFL  # noqa: E402
from protocol import SysexCodec  # noqa: E402


server_ports = []
TMP = []


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Peer:
    def __init__(self, name, home, **fl_kwargs):
        self.fl = FakeFL(**fl_kwargs)
        self.bridge = flm_bridge.Bridge(self.fl.sysex_in, home=home, name=name)
        self.name = name
        self.task = None

    async def pump(self):
        self.fl.idle()
        for msg in self.fl.take_sent():
            await self.bridge.on_fl_sysex(msg)
        await self.bridge.check_push()


async def settle(peers, rounds=30):
    for _ in range(rounds):
        for p in peers:
            await p.pump()
        await asyncio.sleep(0.01)


@pytest.fixture
def run(tmp_path):
    def runner(coro_fn):
        async def main():
            port = free_port()
            server_ports[:] = [port]
            TMP[:] = [tmp_path / "x"]
            server = flm_server.Server(data_dir=str(tmp_path / "rooms"))
            async with websockets.serve(server.handler, "127.0.0.1", port):
                peers = []

                async def join(name, **kw):
                    p = Peer(name, str(tmp_path / name), **kw)
                    p.task = asyncio.create_task(flm_bridge.connect_loop(
                        p.bridge, "ws://127.0.0.1:%d" % port, "jam", "pw", name, retry=0.1, create_if_missing=True))
                    p.fl.script.OnInit()
                    peers.append(p)
                    await settle(peers)
                    return p

                try:
                    await coro_fn(join, lambda: settle(peers), server)
                finally:
                    for p in peers:
                        p.task.cancel()
        asyncio.run(main())
    return runner


def test_codec_roundtrip_long_message():
    c = SysexCodec()
    text = "set\t" + "x" * 1000
    msgs = c.encode(text)
    assert len(msgs) > 1
    assert all(b < 0x80 for m in msgs for b in m[1:-1])
    out = None
    d = SysexCodec()
    for m in msgs:
        out = d.decode(m) or out
    assert out == text


def test_first_person_publishes_and_joiner_adopts(run):
    async def body(join, settle, server):
        a = await join("A")
        a.fl.tracks[2]["vol"] = 0.5
        a.fl.tempo = 128000
        await settle()  # A's edits after linking reach the server
        b = await join("B")
        await settle()
        assert b.fl.tracks[2]["vol"] == 0.5
        assert b.fl.tempo == 128000
        # B's values that A never changed still come from A's publish
        assert b.fl.channels[1]["name"] == "Chan 1"
    run(body)


def test_live_edits_both_ways(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.tracks[1]["pan"] = -0.3
        b.fl.channels[2]["vol"] = 0.33
        b.fl.patterns[2]["name"] = "Drop"
        a.fl.fx_plugins[(1, 0)]["params"][3] = 0.9
        await settle()
        assert b.fl.tracks[1]["pan"] == -0.3
        assert a.fl.channels[2]["vol"] == 0.33
        assert a.fl.patterns[2]["name"] == "Drop"
        assert b.fl.fx_plugins[(1, 0)]["params"][3] == 0.9
    run(body)


def test_simultaneous_edits_converge(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.tracks[0]["vol"] = 0.1
        b.fl.tracks[0]["vol"] = 0.9
        for _ in range(3):
            await settle()
        assert a.fl.tracks[0]["vol"] == b.fl.tracks[0]["vol"]
        room = server.rooms["JAM"]
        assert float(room.state["mix.vol.0"][0]) == a.fl.tracks[0]["vol"]
    run(body)


def test_plugin_params_skip_when_plugin_differs(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        b.fl.ch_plugins[0]["name"] = "Sytrus"  # B has a different synth on channel 0
        await settle()
        a.fl.ch_plugins[0]["params"][1] = 0.77
        await settle()
        assert b.fl.ch_plugins[0]["params"][1] == 0.5
    run(body)


def test_notes_push_and_pull(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        push = os.path.join(a.bridge.exchange, "push.txt")
        with open(push, "w") as fh:
            fh.write("ppq\t96\n60\t0\t48\t0.8\t0.0\t0.5\t0\t0.5\t0.5\t0\t0\t0\n64\t48\t48\t0.8\t0.0\t0.5\t0\t0.5\t0.5\t0\t0\t0\nend\n")
        await settle()
        assert not os.path.exists(push)
        with open(os.path.join(b.bridge.exchange, "pull.txt")) as fh:
            pulled = fh.read().splitlines()
        assert pulled[0].startswith("from\t96\tA")
        assert len(pulled) == 4 and pulled[-1] == "end"
        # B switches to another channel: nothing pushed there yet
        b.fl.selected_channel = 2
        await settle()
        with open(os.path.join(b.bridge.exchange, "pull.txt")) as fh:
            assert fh.read().startswith("none")
    run(body)


def test_room_survives_server_restart_state(run, tmp_path):
    async def body(join, settle, server):
        a = await join("A")
        a.fl.tracks[3]["name"] = "Bass bus"
        await settle()
        server.save_dirty()
    run(body)
    again = flm_server.Server(data_dir=str(tmp_path / "rooms"))
    assert again.rooms["JAM"].state["mix.name.3"][0] == "Bass bus"


def test_wrong_password_rejected(run):
    async def body(join, settle, server):
        await join("A")
        port = next(iter(server_ports))
        async with websockets.connect("ws://127.0.0.1:%d" % port) as ws:
            await ws.send('{"t": "join", "room": "jam", "password": "nope", "name": "X"}')
            reply = await ws.recv()
        assert "Wrong password" in reply
    run(body)


def test_room_codes_create_and_join(run):
    async def body(join, settle, server):
        port = server_ports[0]
        import json
        async with websockets.connect("ws://127.0.0.1:%d" % port) as ws:
            await ws.send(json.dumps({"t": "join", "create": True, "name": "Host"}))
            welcome = json.loads(await ws.recv())
            code = welcome["room"]
            assert welcome["first"] is True
            assert len(code.split("-")) == 3
            async with websockets.connect("ws://127.0.0.1:%d" % port) as ws2:
                # People type codes in any case, with spaces
                await ws2.send(json.dumps({"t": "join", "room": code.lower().replace("-", " "), "name": "Guest"}))
                w2 = json.loads(await ws2.recv())
                assert w2["t"] == "welcome" and w2["room"] == code and w2["first"] is False
        async with websockets.connect("ws://127.0.0.1:%d" % port) as ws3:
            await ws3.send(json.dumps({"t": "join", "room": "NOPE-NOPE-00", "name": "X"}))
            assert "No room" in await ws3.recv()
    run(body)


def test_bridge_stops_retrying_on_bad_code(run):
    async def body(join, settle, server):
        b = flm_bridge.Bridge(lambda d: None, home=str(TMP[0]), name="X")
        await asyncio.wait_for(flm_bridge.connect_loop(
            b, "ws://127.0.0.1:%d" % server_ports[0], "NOPE-NOPE-00", "", "X", retry=0.1), 5)
        assert b.fatal == "No room with that code."
    run(body)


def test_new_pattern_appears_on_other_pc(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.patterns[3] = {"name": "Chorus", "color": 0x123456}
        for _ in range(5):  # the script looks for new patterns every ~2 s (100 idle ticks)
            await settle()
        assert 3 in b.fl.patterns
        assert b.fl.patterns[3]["name"] == "Chorus"
        assert b.fl.patterns[3]["color"] == 0x123456
        assert b.fl.current_pattern == 1  # B stays where they were
    run(body)


def test_step_sequencer_syncs(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.steps[(1, 0, 4)] = True
        a.fl.steps[(1, 2, 12)] = True
        await settle()
        assert b.fl.steps.get((1, 0, 4)) is True
        assert b.fl.steps.get((1, 2, 12)) is True
        # A edits pattern 2 while B is still on pattern 1: B gets it on opening pattern 2
        a.fl.current_pattern = 2
        await settle()
        a.fl.steps[(2, 1, 0)] = True
        await settle()
        assert (2, 1, 0) not in b.fl.steps
        b.fl.current_pattern = 2
        await settle()
        assert b.fl.steps.get((2, 1, 0)) is True
        # and opening a pattern doesn't send B's old steps back over A's
        assert a.fl.steps.get((2, 1, 0)) is True
    run(body)


def test_playlist_track_names_sync(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.pl_tracks[2]["name"] = "Vocals"
        await settle()
        assert b.fl.pl_tracks[2]["name"] == "Vocals"
    run(body)


def test_collaborator_changes_show_in_fl_hint_and_highlight(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        b.fl.hints.clear()
        a.fl.tracks[2]["vol"] = 0.42
        a.fl.channels[1]["pan"] = 0.5
        await settle()
        assert any(h.startswith("A: Insert 2 volume") for h in b.fl.hints)
        assert ("mix", 2) in b.fl.flashes and ("ch", 1) in b.fl.flashes
        assert not a.fl.flashes  # your own edits don't flash on your screen
        people = server.rooms["JAM"].clients.values()
        assert all(c.ctx.get("window") == "Mixer" for c in people)
    run(body)


def test_live_keys_jam(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        local = []
        a.bridge.fl_note_out = lambda n, v: local.append((n, v))
        a.fl.selected_channel = 2  # A plays on channel 2 (say, the bass)
        await settle()
        b.fl.hints.clear()
        await a.bridge.local_note(60, 100)
        await a.bridge.local_note(60, 0)
        await settle()
        assert local == [(60, 100), (60, 0)]          # A hears themselves through FL
        assert b.fl.played == [(2, 60, 100), (2, 60, 0)]  # B hears A on A's channel
        assert a.fl.played == []                      # no echo back to A
        assert any(h.startswith("A is playing Chan 2") for h in b.fl.hints)
    run(body)


def test_use_my_version_can_be_undone(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        b.fl.tracks[3]["name"] = "B's bass"
        await settle()
        assert a.fl.tracks[3]["name"] == "B's bass"
        # A's FL drifts without syncing (e.g. A reopened an older copy of the song)
        a.fl.tracks[3]["name"] = "Old bass"
        a.fl.script.known["mix.name.3"] = "Old bass"
        await a.bridge.command("publish")
        await settle()
        assert b.fl.tracks[3]["name"] == "Old bass"  # the swap overwrote B's value
        assert b.bridge.snapshot["mix.name.3"][0] == "B's bass"
        await b.bridge.command("undo-swap")
        await settle()
        assert b.fl.tracks[3]["name"] == "B's bass"
        assert a.fl.tracks[3]["name"] == "B's bass"
        assert os.listdir(os.path.join(b.bridge.home, "snapshots"))
    run(body)


def test_play_together(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        await settle()
        a.fl.loop_mode = 1
        a.fl.song_pos = 384
        a.fl.playing = True  # A presses Play
        await settle()
        assert b.fl.playing is True
        assert b.fl.loop_mode == 1
        # B starts where A's song is now: at least A's start, plus the time the message took
        assert 384 <= b.fl.song_pos < 384 + 5 * 140 / 60 * 96
        assert not a.fl.played  # and A isn't told to start again
        b.fl.playing = False  # B presses Stop
        await settle()
        assert a.fl.playing is False
    run(body)


def test_follow_me(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        b.bridge.set_follow(a.bridge.me)
        a.fl.current_pattern = 2
        for _ in range(2):
            await settle()
        assert b.fl.current_pattern == 2
        assert any(h.startswith("Following A") for h in b.fl.hints)
    run(body)


def test_tempo_both_ways_including_decimals(run):
    async def body(join, settle, server):
        a = await join("A")
        b = await join("B")
        a.fl.tempo = 128500  # A sets 128.5 BPM
        await settle()
        assert b.fl.tempo == 128500
        b.fl.tempo = 90000  # then B sets 90
        await settle()
        assert a.fl.tempo == 90000
    run(body)


def test_older_fl_still_syncs_channels_and_plugins(run):
    """FL before scripting API 33 has no 'global index' argument on channel calls."""
    async def body(join, settle, server):
        a = await join("A")  # current FL
        b = await join("B", api=25, version="21.2.3.4004")
        b.fl.channels[1]["vol"] = 0.41
        b.fl.channels[2]["name"] = "Kick"
        a.fl.ch_plugins[0]["params"][2] = 0.7
        a.fl.steps[(1, 0, 4)] = True
        await settle()
        assert a.fl.channels[1]["vol"] == 0.41
        assert a.fl.channels[2]["name"] == "Kick"
        assert b.fl.ch_plugins[0]["params"][2] == 0.7
        assert b.fl.steps.get((1, 0, 4)) is True
        assert b.bridge.fl_version == "21.2.3.4004" and b.bridge.fl_api == 25
        # A's people list shows B's FL version
        ctx = {c.name: c.ctx for c in server.rooms["JAM"].clients.values()}
        assert ctx["B"]["fl"] == "21.2.3.4004" and ctx["B"]["app"] == flm_bridge.BUILD
    run(body)
