## What this changes

<!-- One or two sentences. Link the issue it fixes, e.g. "Fixes #12". -->

## How it was tested

- [ ] `python -m pytest tests` passes
- [ ] Tested in a real FL Studio (OS and FL version: )
- [ ] Tested with two or more people in a room

## Checklist

- [ ] Added a line under **Unreleased** in `CHANGELOG.md` (if people will notice the change)
- [ ] Kept `bridge/protocol.py` and `fl_scripts/device_FLMultiplayer.py` in step (if the SysEx format changed)
- [ ] Bumped `SERVER_VERSION` / `NEEDS_SERVER_VERSION` (if the server must understand something new)
