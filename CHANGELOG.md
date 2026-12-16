# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0-alpha] - 2026-12-14

First public alpha.

### Added

- Desktop app for Windows and macOS: start a room or join one with a code, share your project,
  see who's in the room. No command line needed.
- Live sync of tempo, mixer tracks, channels, plugin parameters (first 512), new patterns,
  pattern names and colors, channel rack steps, and playlist track names and colors.
- **Play together:** Play and Stop in one FL start everyone's FL from the same spot, clock-synced.
- **Follow:** your FL opens whatever pattern the person you follow opens.
- **Live keys jam:** share your MIDI keyboard, or your computer keyboard, so friends hear you
  live on the channel you have selected.
- Presence inside FL Studio: who changed what, in FL's hint bar and highlight box.
- **Use my version** to swap back to your own copy of the project, with undo.
- Notes sync through the **FLM Push notes** and **FLM Pull notes** piano roll scripts, with an
  alert in the app when there's something to pull.
- Room server with Docker, Docker Compose, Traefik and Fly.io setups. Rooms survive restarts.
- The app warns when the room server is older than it needs, when FL Studio is too old for some
  features, and when someone in the room runs a different app or FL script build.
- Works with older FL Studio versions (channel and plugin values no longer fail on older
  scripting APIs).
- Automatic builds of both apps on GitHub Actions; tagged versions publish a release.

### Known limits

- Notes and playlist clips aren't live (FL's scripting API doesn't allow it). See
  [Limits](README.md#limits).
- The apps aren't code-signed.

[Unreleased]: https://github.com/SimonStMichel/fl-multiplayer/compare/v0.1.0-alpha...HEAD
[0.1.0-alpha]: https://github.com/SimonStMichel/fl-multiplayer/releases/tag/v0.1.0-alpha
