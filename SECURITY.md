# Security policy

## Supported versions

FL Multiplayer is in alpha. Only the latest release gets fixes.

| Version | Supported |
|---|---|
| Latest `0.x` release | Yes |
| Older releases | No |

## Reporting a vulnerability

Please **don't** open a public issue for security problems.

Report it privately through GitHub:
[Report a vulnerability](https://github.com/SimonStMichel/fl-multiplayer/security/advisories/new)
(the **Security** tab > **Report a vulnerability**).

Include what's affected (the app, the FL scripts or the room server), how to reproduce it, and
what an attacker could do with it. You should get a reply within a week. Once a fix is out,
you'll be credited in the release notes unless you'd rather not be.

## What's in scope

- The room server: anything that lets someone read or change a room they don't have the code
  for, crash the server, or reach the machine it runs on.
- The app: anything a malicious server or room member could do to another person's computer,
  for example through a shared project file or notes.
- The FL scripts: anything that makes FL Studio run code it shouldn't.

## Things to know

- Anyone with a room code can join that room. Treat room codes like a link to a shared document.
- The public server `wss://flm.simonstmichel.dev` is run on a best-effort basis. Rooms, including
  the last shared project, are stored there until they go unused for 30 days. If that matters
  for your music, [run your own server](docs/hosting.md).
- The apps aren't code-signed yet. Only download them from this repository's
  [Releases](https://github.com/SimonStMichel/fl-multiplayer/releases) page.
