# FL Multiplayer (prototype)

Work on the same FL Studio project with other people at the same time, on **Windows and macOS**.
Each person runs their own FL Studio. Changes are mirrored through a small relay server.

It only uses FL Studio's official scripting API (no code injection), so it should keep working
across FL updates. The price is that FL's API can't touch notes or the playlist in the background,
so those sync in a different way (see "What syncs").

> Status: prototype. The sync logic is tested against a simulated FL Studio, but it has **not yet
> been run inside a real FL Studio**. Expect rough edges and keep backups.

## What syncs

| Thing | How |
|---|---|
| Tempo | Live |
| Mixer tracks: volume, pan, mute, name, color | Live |
| Channels: volume, pan, pitch, mute, name, color, mixer track | Live |
| Pattern names and colors | Live |
| Plugin knobs (channel plugins and mixer effects, first 512 parameters) | Live, only when both people have the same plugin in that spot |
| Notes in a pattern | One click: **FLM Push notes** in the piano roll sends them, **FLM Pull notes** loads them |
| Playlist, new channels/patterns/plugins, samples, automation clips | Share the project file (`share` command), everyone reopens it |
| Who's in the room and which pattern they're on | Live, in the bridge window |

Edits to the same knob at the same moment end the same for everyone: the server's order decides
(last write wins).

## How it fits together

```
FL Studio ── virtual MIDI port (SysEx) ── flm_bridge.py ── WebSocket ── flm_server.py ── ... other people
   │  controller script (live values)          │
   └─ piano roll scripts ── exchange folder ───┘  (notes)
```

FL's Python can't open network connections, so the controller script talks to the bridge over a
virtual MIDI port, the same way hardware controllers talk to FL.

## Setup (each person)

1. Install Python 3.9 or newer, then in this folder:
   `pip install -r requirements.txt`
2. Install the FL scripts:
   `python bridge/flm_bridge.py install`
   (If FL's user data folder isn't in the default place, add
   `--fl-settings "<path to ...\Image-Line\FL Studio\Settings>"`.)
3. Virtual MIDI ports:
   - **Windows:** install [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) and create
     two ports named exactly `FLM to FL` and `FLM from FL`.
   - **macOS:** nothing to do. The bridge creates the ports itself, so **start the bridge before FL Studio**
     (or re-open FL's MIDI settings after starting it).
4. In FL Studio, open **Options > MIDI settings**:
   - Input: select `FLM to FL`, enable it, set **Controller type** to **FL Multiplayer**, set **Port** to `10`.
   - Output: select `FLM from FL`, set **Port** to `10` (the same number).

## Hosting the server (one person, or any always-on machine)

```
python server/flm_server.py --port 8765 --data rooms
```

Others connect to `ws://<host IP>:8765`. On the same network use the LAN IP. Over the internet the
easiest option is [Tailscale](https://tailscale.com) on every machine (use the host's Tailscale IP);
otherwise forward TCP port 8765 on the host's router. Traffic is not encrypted; use Tailscale or put
the server behind an HTTPS reverse proxy (then connect with `wss://`).

## A session

1. Everyone starts the bridge:
   ```
   python bridge/flm_bridge.py run --server ws://100.64.1.2:8765 --room jam --password secret --name Simon
   ```
2. The person whose project you'll use exports it with samples (**File > Export > Project data files**,
   which makes a .zip), then types in their bridge window:
   `share C:\path\to\Song.zip`
   Everyone else types `get`, then opens the received file (saved in `Documents/FLMultiplayer/received`).
3. The first person to connect to an empty room sends their values to the room; everyone after them
   takes the room's values. If the project owner wasn't first, they type `publish` to make their
   project the room's version.
4. Make music. Knobs, faders, tempo and names move on everyone's screen.
5. **Notes:** after editing a pattern, open its piano roll, run **Tools > Scripting > FLM Push notes**.
   Others select the same pattern and channel, open the piano roll and run **FLM Pull notes**.
   The bridge window tells them when there are new notes to pull.
6. **Bigger changes** (new channels, plugins, playlist arrangement): the person who made them saves,
   exports and `share`s again; others `get` and reopen; then that person types `publish`.

Bridge commands: `share <file>`, `get`, `publish`, `resync`, `quit`.

## Limits

- Notes and the playlist aren't live. FL's official scripting has no background access to them.
  If FL adds it, the controller script can sync them like everything else.
- Channels, mixer tracks and plugin slots are matched by position, so everyone must have the same
  project open. After structural changes, re-share the project.
- Audio isn't streamed. Everyone hears their own FL; everyone needs the same plugins installed.
- Plugin parameters beyond the first 512 (wrapped VSTs list thousands of slots) aren't synced.
- Rooms are saved to `--data` on the server, so they survive restarts.

## Not yet checked in a real FL Studio

- That the piano roll scripts can read and write files with `open()`.
- How many values per tick the controller script can read without slowing FL (`SCAN_BUDGET` in
  `device_FLMultiplayer.py`; lower it if FL stutters).
- SysEx delivery through loopMIDI / macOS virtual ports with FL's output port numbering.

## Tests

```
pip install pytest
python -m pytest tests
```

The tests run a real server and two bridges against two simulated FL Studios (`tests/fake_fl.py`).

## Alternative for Windows-only groups

If everyone is on Windows with FL Studio 2026, [Pulp](https://github.com/thatrandomalt/Pulp) syncs
notes and the playlist live by running code inside FL. It is unofficial and can crash FL.
