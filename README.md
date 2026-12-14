<div align="center">

# FL Multiplayer

**Make music in the same FL Studio project with your friends, live, on Windows and macOS.**

[![Build](https://github.com/SimonStMichel/fl-multiplayer/actions/workflows/build-apps.yml/badge.svg)](https://github.com/SimonStMichel/fl-multiplayer/actions/workflows/build-apps.yml)
[![Tests](https://github.com/SimonStMichel/fl-multiplayer/actions/workflows/ci.yml/badge.svg)](https://github.com/SimonStMichel/fl-multiplayer/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/SimonStMichel/fl-multiplayer?include_prereleases&label=release)](https://github.com/SimonStMichel/fl-multiplayer/releases)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange)](#project-status)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS-blue)](#quickstart)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](#building-from-source)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

</div>

<!--
  Screenshot / demo GIF goes here. Save it as docs/images/demo.gif (or screenshot.png)
  and replace this comment with:
  <p align="center"><img src="docs/images/demo.gif" alt="Two FL Studios in sync" width="720"></p>
-->

Everyone runs their own copy of FL Studio. FL Multiplayer mirrors what each person changes
(tempo, mixer, channels, plugin knobs, patterns, steps) to everyone else in the room within a
moment, and lets you press Play together and jam on each other's instruments.

It only uses FL Studio's official MIDI scripting API. Nothing is injected into FL, so it should
keep working across FL updates.

> [!WARNING]
> **This is alpha software.** It works day to day for a small group, but expect bugs, and
> **keep backups of your projects**. The apps are not code-signed yet, so Windows and macOS
> warn the first time you open them. Bug reports are very welcome:
> [open an issue](https://github.com/SimonStMichel/fl-multiplayer/issues/new/choose).

## Contents

- [What syncs](#what-syncs)
- [Quickstart](#quickstart)
- [Self-hosting the room server](#self-hosting-the-room-server)
- [Building from source](#building-from-source)
- [How it works](#how-it-works)
- [Limits](#limits)
- [Project status and roadmap](#project-status)
- [Contributing](#contributing)
- [License and disclaimer](#license)

## What syncs

| Thing | How |
|---|---|
| Tempo | Live |
| Mixer tracks: volume, pan, mute, name, color | Live |
| Channels: volume, pan, pitch, mute, name, color, mixer track | Live |
| Plugin knobs (channel plugins and mixer effects, first 512 parameters) | Live, when everyone has the same plugin in that spot |
| New patterns, pattern names and colors | Live (a new pattern shows up within about 2 s) |
| Channel rack steps | Live for the pattern you're both on; others get them when they open that pattern |
| Playlist track names and colors (first 100) | Live |
| **Play together** | Press Play in your FL and everyone's FL plays from the same spot, clock-synced |
| **Follow** | Pick a person and your FL opens whatever pattern they open |
| **Live keys jam** | Play your MIDI keyboard (or your computer keyboard) and friends hear it live on the channel you have selected |
| **Presence** | Who's in the room and what they just changed, shown in FL's hint bar and highlight box |
| **Undo swap** | "Use my version" swaps back to your copy of the project, and you can undo it |
| Notes in a pattern | One click: **FLM Push notes** in the piano roll sends them, **FLM Pull notes** loads them |
| Playlist clips, new channels or plugins, samples, automation | Share the project again from the app; everyone reopens it |

When two people move the same knob at the same moment, everyone ends up with the same value:
the server's order decides (last write wins).

## Quickstart

You need FL Studio (Windows or macOS) and the FL Multiplayer app. Everyone in the room does
steps 1 to 3 once.

1. **Download the app** from the [latest release](https://github.com/SimonStMichel/fl-multiplayer/releases)
   (`FL-Multiplayer-Windows.zip` or `FL-Multiplayer-Mac.zip`) and unzip it.
   - **Mac:** right-click **FL Multiplayer.app** > **Open** the first time (it isn't signed yet).
   - **Windows:** if SmartScreen appears, click **More info** > **Run anyway**.
2. **Windows only:** install the free [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html)
   and make two ports named **FLM to FL** and **FLM from FL**. The app walks you through it.
3. **Open FL Multiplayer, then FL Studio,** and do the one-time MIDI setting in FL
   ([step-by-step guide](docs/first-time-setup.md), also shown inside the app).
4. Type your name and click **Start a new room**. Send the room code (like `ZEPHYR-ORBIT-42`)
   to your friends. They type it and click **Join**.
5. Click **Share my project...** to send everyone the song. They get a pop-up to open it in FL.
6. Make music. Knobs, faders, tempo and steps move live. For notes, use **FLM Push notes** and
   **FLM Pull notes** in the piano roll's script menu; the app shows a yellow alert when
   there's something to pull.

The apps connect to a public room server, `wss://flm.simonstmichel.dev`, run by the maintainer
on a best-effort basis, with no uptime promise. Anyone with a room code can join that room. The
server keeps each room's latest state and shared project so people can rejoin, and deletes rooms
unused for 30 days. If you'd rather run your own, see below.

Having trouble? The app writes a log to `~/FLMultiplayer.log` (your home folder). Attach it to a
[bug report](https://github.com/SimonStMichel/fl-multiplayer/issues/new?template=bug_report.yml).

## Self-hosting the room server

The room server is one small Python process (about 50 MB of memory). The quickest way to run
it is Docker:

```bash
git clone https://github.com/SimonStMichel/fl-multiplayer.git
cd fl-multiplayer
docker compose up -d          # listens on port 8765, rooms kept in a Docker volume
```

Then, in the app, open **Advanced** and type `ws://<your computer's IP>:8765` (or `wss://` with
your own domain behind HTTPS). To give your friends an app with your server built in, set it in
`bridge/default_server.txt` or the `FLM_SERVER` repository variable and build the app (see below).

[docs/hosting.md](docs/hosting.md) covers Fly.io, plain Python, Tailscale, and running behind
Traefik and a Cloudflare tunnel.

## Building from source

Requires Python 3.10 or newer with Tk.

```bash
pip install -r requirements.txt
python bridge/flm_app.py                     # the app window
python server/flm_server.py --port 8765      # a local room server
```

Build the desktop app yourself:

```bash
./scripts/build_mac.sh                                            # macOS
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1   # Windows
```

Add `FLM_SERVER=wss://your.server` in front to build in a different server. GitHub Actions also
builds both apps on every push to `main`; pushing a tag like `v0.1.0-alpha` publishes a release.

Run the tests (a real server and two bridges against two simulated FL Studios):

```bash
pip install pytest
python -m pytest tests
```

There is also a command-line bridge for debugging:
`python bridge/flm_bridge.py run --server ws://localhost:8765 [--room CODE]`
(commands: `share <file>`, `get`, `publish`, `resync`, `quit`).

## How it works

```
FL Studio ── virtual MIDI port (SysEx) ── bridge (the app) ── WebSocket ── room server ── other people
   │  controller script (live values)          │
   └─ piano roll scripts ── exchange folder ───┘  (notes)
```

FL Studio's Python can't open network connections, so a MIDI controller script
(`fl_scripts/device_FLMultiplayer.py`) talks to the app over a virtual MIDI port, the same way a
hardware controller does. The app relays changes to the room server over a WebSocket, and the
server fans them out to everyone else in the room. See [docs/architecture.md](docs/architecture.md)
for the details.

| Folder | What's in it |
|---|---|
| `bridge/` | The desktop app (`flm_app.py`), the bridge (`flm_bridge.py`) and the wire format (`protocol.py`) |
| `fl_scripts/` | The FL Studio controller script and the piano roll Push / Pull scripts |
| `server/` | The WebSocket room server and its Dockerfile |
| `tests/` | End-to-end tests against a simulated FL Studio |
| `scripts/` | Local build scripts for the apps |
| `docs/` | Setup, hosting and architecture docs |

## Limits

These come from what FL Studio's official scripting API allows today:

- **Notes and the playlist aren't live.** The API has no background access to them, so notes go
  through the Push / Pull piano roll scripts and the playlist syncs by re-sharing the project.
  If Image-Line adds that access, they can sync live like everything else.
- **Everyone needs the same project open.** Channels, mixer tracks and plugin slots are matched
  by position. After structural changes (new channels, plugins, mixer routing), re-share.
- **Audio isn't streamed.** Everyone hears their own FL, so everyone needs the same plugins and
  samples installed.
- Plugin parameters past the first 512 aren't synced (wrapped VSTs can list thousands).
- If FL stutters on a big project, lower `SCAN_BUDGET` in `fl_scripts/device_FLMultiplayer.py`.

## Project status

**Alpha (v0.1.0-alpha).** The features above work in real FL Studio sessions on Windows and
macOS for a small group of testers. The protocol may still change between versions, so
everyone in a room should use the same app version.

### Roadmap to beta

- [ ] Fix the bugs found by the first wave of testers
- [ ] Signed and notarized macOS app, signed Windows app
- [ ] In-app update check and a clear "versions don't match" message
- [ ] Smoother first-run setup (fewer manual MIDI settings in FL)
- [ ] Faster note sharing (auto-pull option, per-pattern history)
- [ ] Room passwords in the app (the server and command-line bridge already support them)
- [ ] Demo video and a full user guide

Ideas and votes are welcome in [issues](https://github.com/SimonStMichel/fl-multiplayer/issues).
See [CHANGELOG.md](CHANGELOG.md) for what changed in each release.

## Contributing

Contributions are welcome, from bug reports to code. Read [CONTRIBUTING.md](CONTRIBUTING.md) to
get started, and please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Security issues go
through [SECURITY.md](SECURITY.md), not public issues.

### Related projects

If everyone in your group is on Windows with FL Studio 2026,
[Pulp](https://github.com/thatrandomalt/Pulp) syncs notes and the playlist live by running code
inside FL. It is unofficial and takes a different approach (and different risks) from this project.

## License

[MIT](LICENSE) © 2026 Simon St-Michel

### Disclaimer

FL Multiplayer is an independent, unofficial project. It is **not affiliated with, endorsed by,
or sponsored by Image-Line Software**. FL Studio is a trademark of Image-Line Software. All other
trademarks belong to their respective owners.
