# Contributing to FL Multiplayer

Thanks for helping! FL Multiplayer is alpha software, so bug reports from real sessions are the
most useful contribution right now. Code, docs and ideas are all welcome too.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Reporting bugs

[Open a bug report](https://github.com/SimonStMichel/fl-multiplayer/issues/new?template=bug_report.yml)
and include:

- Your OS and version (for example Windows 11 or macOS 15).
- Your FL Studio version (**Help > About** in FL).
- The FL Multiplayer version (in the app's window title).
- What you did, what you expected, and what happened instead.
- The app's log, `~/FLMultiplayer.log`:
  - **Windows:** `C:\Users\<you>\FLMultiplayer.log`
  - **macOS:** `/Users/<you>/FLMultiplayer.log` (in Finder: **Go > Home**)
- If FL Studio is involved, anything in FL's **View > Script output** window for
  "FL Multiplayer".

The log contains your name in the room and room codes, but no project contents. Look it over
before posting if you want.

**Security problems:** please don't open a public issue. See [SECURITY.md](SECURITY.md).

## Suggesting features

[Open a feature request](https://github.com/SimonStMichel/fl-multiplayer/issues/new?template=feature_request.yml).
Keep in mind what FL Studio's official scripting API can and can't do (see
[Limits](README.md#limits)); ideas that work within it are the easiest to ship.

## Setting up for development

```bash
git clone https://github.com/SimonStMichel/fl-multiplayer.git
cd fl-multiplayer
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt pytest
python -m pytest tests                               # should pass before you change anything
```

Run it locally:

```bash
python server/flm_server.py --port 8765              # terminal 1: a local room server
python bridge/flm_app.py                             # terminal 2: the app (Advanced > ws://localhost:8765)
```

[docs/architecture.md](docs/architecture.md) explains how the pieces fit together.

## Making a change

1. Fork the repo and create a branch from `main`.
2. Keep the change focused. One fix or feature per pull request is easiest to review.
3. Add or update a test in `tests/` when you change sync behavior. The tests use a simulated FL
   Studio (`tests/fake_fl.py`); extend it if your change uses an FL API it doesn't have yet.
4. Run `python -m pytest tests`.
5. If you changed something people will notice, add a line under **Unreleased** in
   [CHANGELOG.md](CHANGELOG.md).
6. Open a pull request and fill in the template. Say whether you tested in a real FL Studio,
   and on which OS.

### Things to know

- **`fl_scripts/device_FLMultiplayer.py` runs inside FL's embedded Python.** Only import FL's
  own modules (`channels`, `mixer`, `transport`, ...) and keep to the plain Python the file
  already uses, since FL's embedded Python doesn't ship the full standard library everywhere.
- **The SysEx format lives in two places:** `bridge/protocol.py` and the controller script.
  Keep them in step.
- **App and FL script builds:** when the app and the FL script must match, bump `BUILD` in
  `bridge/flm_bridge.py` and `SCRIPT_BUILD` in the FL script. The app warns people on a
  different build.
- **Protocol changes:** if the server must understand something new, bump `SERVER_VERSION` in
  `server/flm_server.py` and `NEEDS_SERVER_VERSION` in `bridge/flm_bridge.py`.
- **The app is for non-technical musicians.** Messages in the app should be plain language,
  without command lines or jargon.
- Code style: follow what's there (PEP 8, 4 spaces, lines up to about 120 characters).

## Releasing (maintainers)

1. Update `bridge/version.py` and move **Unreleased** in `CHANGELOG.md` under the new version.
2. Merge to `main`, then tag and push: `git tag v0.2.0-alpha && git push origin v0.2.0-alpha`.
3. The **Build apps** workflow builds both apps and publishes a GitHub release with the
   changelog section as its notes. Tags with a `-` (like `-alpha`, `-beta`) are marked as
   pre-releases.
