# Architecture

FL Multiplayer has three parts. Each person runs the first two; one room server is shared.

```
┌──────────── one person's computer ────────────┐
│                                               │
│  FL Studio                                    │
│   ├─ controller script  ◄── virtual MIDI ──►  FL Multiplayer app (bridge)  ◄── WebSocket ──►  room server  ◄──►  everyone else
│   └─ piano roll scripts ◄── exchange folder ─►        │
│                                               │
└───────────────────────────────────────────────┘
```

## 1. FL Studio scripts (`fl_scripts/`)

- **`device_FLMultiplayer.py`** is a MIDI controller script. FL calls it about every 20 ms
  (`OnIdle`). Each tick it reads up to `SCAN_BUDGET` values (tempo, mixer, channels, patterns,
  plugin parameters, steps), sends the ones that changed, and applies changes that arrived from
  others. It also shows presence in FL's hint bar and handles Play together and Follow.
- It only imports FL's own modules, because FL's embedded Python doesn't ship the full standard
  library on every version. It carries its own copy of the SysEx framing for the same reason.
- **`FLM Push notes.pyscript` / `FLM Pull notes.pyscript`** run from the piano roll's script
  menu. FL's API only lets scripts touch notes when the user runs them, so notes travel through
  text files in an exchange folder (`~/Documents/FLMultiplayer`) that the app watches.

## 2. The app and bridge (`bridge/`)

- **`flm_bridge.py`** opens the two virtual MIDI ports (loopMIDI on Windows, created by the app
  itself on macOS), decodes SysEx from FL, and keeps a WebSocket connection to the room server.
  It also installs the FL scripts into FL's Settings folder.
- **`flm_app.py`** is the Tk window people actually use: start or join a room, share the
  project, see who's there, Follow, Play together, Live keys jam. It logs to
  `~/FLMultiplayer.log`.
- **`protocol.py`** documents and implements the wire formats shared by the bridge and the tests.
- **`default_server.txt`** is the room server baked into builds.

### FL ↔ bridge: SysEx

FL's Python can't open sockets, so text messages travel as SysEx over a virtual MIDI port:

```
F0 7D 46 4D <seq_hi> <seq_lo> <index> <count> <7-bit ASCII text...> F7
```

The text is tab-separated, for example `set<TAB>key<TAB>value<TAB>meta`. Long messages are split
into chunks of 200 bytes and reassembled by sequence number.

## 3. Room server (`server/flm_server.py`)

- Holds rooms. Each room keeps the latest value of every synced key, the latest notes pushed for
  each pattern and channel, and the last shared project, so late joiners catch up.
- **Ordering:** every edit is broadcast to everyone in the room, the sender included. Clients
  apply edits in the server's order, so everyone converges on the same "last write wins" value.
- Rooms are saved to `--data` (or `FLM_DATA`) and survive restarts. Rooms unused for 30 days are
  deleted. Wrong room codes are rate-limited per address.
- `SERVER_VERSION` lets the app warn when the server is older than it needs
  (`NEEDS_SERVER_VERSION` in the bridge). Bump both when the protocol changes.

## Tests (`tests/`)

`tests/fake_fl.py` simulates FL Studio's scripting modules, so `tests/test_sync.py` can run a
real server and two real bridges against two simulated FL Studios, end to end. They don't need
FL, MIDI hardware or a network connection.
