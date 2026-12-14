# FL Multiplayer (prototype)

Work on the same FL Studio project with other people at the same time, on **Windows and macOS**.
Each person runs their own FL Studio. Changes are mirrored through a small relay server.

It only uses FL Studio's official scripting API (no code injection), so it should keep working
across FL updates. The price is that FL's API can't touch notes or the playlist in the background,
so those sync in a different way (see "What syncs").

> Status: prototype. The apps are unsigned, so Windows and macOS warn on first open.
> The sync logic is tested against a simulated FL Studio, but it has **not yet
> been run inside a real FL Studio**. Expect rough edges and keep backups.

## What syncs

| Thing | How |
|---|---|
| Tempo | Live |
| Mixer tracks: volume, pan, mute, name, color | Live |
| Channels: volume, pan, pitch, mute, name, color, mixer track | Live |
| New patterns, pattern names and colors | Live (a new pattern shows up within ~2 s) |
| Step sequencer steps (channel rack) | Live for the pattern you're both on; others get them when they open that pattern |
| Playlist track names and colors (first 100) | Live |
| Plugin knobs (channel plugins and mixer effects, first 512 parameters) | Live, only when both people have the same plugin in that spot |
| Notes in a pattern | One click: **FLM Push notes** in the piano roll sends them, **FLM Pull notes** loads them |
| Playlist clips, new channels/plugins, samples, automation clips | Share the project again, everyone reopens it |
| Who's in the room, which FL window and pattern they're in | Live, in the app |
| Play / Stop | Press Play in your FL and everyone's FL plays from the same spot, in time (clock-synced). Toggle "Play/Stop together" in the app |
| Follow mode | Pick a person under "Follow" and your FL opens whatever pattern they open |
| What your friend just changed | Inside FL, like a hardware controller: their name and the change in FL's hint bar, and FL's highlight box on the mixer track or channel they touched |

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

## Getting started (no command line)

1. Download the app for your computer from the latest build (Windows .zip or Mac .zip) and unzip it.
2. Windows only: install loopMIDI and make two ports (the app links to it).
3. Open **FL Multiplayer**, then FL Studio, and do the one-time FL MIDI setting
   ([docs/first-time-setup.md](docs/first-time-setup.md), also inside the app).
4. Type your name, click **Start a new room**, and send the code (like `ZEPHYR-ORBIT-42`) to friends.
   They type it and click **Join**.
5. Click **Share my project...** to send everyone the song; they get a pop-up to open it in FL.
6. Make music. Knobs, faders and tempo move live. For notes, use **FLM Push notes** /
   **FLM Pull notes** in the piano roll; the app shows a yellow alert when there's something to pull.
7. **Live keys jam:** pick your MIDI keyboard in the app and click **Share** (turn it off in FL's MIDI
   settings first). You still hear and record yourself in FL; friends hear you live, on the channel
   you have selected, with "Alex is playing Bass" in their FL hint bar.

Someone has to run the room server once: see [docs/hosting.md](docs/hosting.md).

## For developers

```
pip install -r requirements.txt
python bridge/flm_app.py                     # the app window
python server/flm_server.py --port 8765      # a local room server
python bridge/flm_bridge.py run --server ws://localhost:8765            # command-line bridge, new room
python bridge/flm_bridge.py run --server ws://localhost:8765 --room ZEPHYR-ORBIT-42
```

Command-line bridge commands: `share <file>`, `get`, `publish`, `resync`, `quit`.
To build the app yourself: `./scripts/build_mac.sh` on a Mac, or
`powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1` on Windows.

Apps for Windows and Mac are also built by GitHub Actions (`.github/workflows/build-apps.yml`) on every
push to `main`; tag `v0.1.0` etc. to publish a release.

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
