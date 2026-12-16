# Hosting the room server

The app needs one always-on room server that everyone in a room connects to. The released apps
use the public server `wss://flm.simonstmichel.dev`, which is run on a best-effort basis. You can
run your own instead: it's tiny (one Python process, about 50 MB of memory), and you only set it
up once.

After it's running, either type its address under **Advanced** in the app, or build the app with
your address baked in so friends never type it:

- **Your own build:** `FLM_SERVER=wss://your.server ./scripts/build_mac.sh` (or set
  `$env:FLM_SERVER` before `scripts\build_windows.ps1`), or edit `bridge/default_server.txt`.
- **Your fork's GitHub Actions builds:** add a repository variable `FLM_SERVER` (see Option A, step 4).

Use `wss://` (with HTTPS in front) for anything reachable from the internet, and `ws://` only on
a private network such as your LAN or Tailscale.

## Option A: Fly.io (recommended, about $2-5/month)

1. Make an account at https://fly.io and install `flyctl`.
2. In the `server` folder:
   ```
   fly launch --copy-config --no-deploy      # pick a unique app name when asked
   fly volumes create flm_data --size 1
   fly deploy
   ```
3. Your server address is `wss://<app-name>.fly.dev`.
4. In GitHub: **Settings > Secrets and variables > Actions > Variables**, add `FLM_SERVER`
   with that address. Every app built after that has it built in, so friends never type it.

## Option B: any computer that stays on

```
pip install websockets
python server/flm_server.py --port 8765 --data rooms
```
Then use `ws://<that computer's IP>:8765` (Tailscale makes this work over the internet without
router changes). Type the address under **Advanced** in the app.

## Option B2: your own laptop with Docker

From the repo folder: `docker compose up -d` (stop with `docker compose down`).
Rooms are kept in a Docker volume, so they survive restarts. Friends use `ws://<IP>:8765`.

## Option B3: behind Traefik (and a Cloudflare tunnel)

```
docker compose -f docker-compose.yml -f docker-compose.traefik.yml up -d --build
```
Point the tunnel at Traefik over plain http (e.g. `http://traefik:80`). **Set `FLM_HOST` to your
own hostname** (in the environment or a `.env` file next to the compose files; the default is the
maintainer's). Set `FLM_ENTRYPOINT` and `FLM_NETWORK` too if yours differ from `web` and `proxy`.
With Portainer, add these as stack environment variables.

## Option C: Docker anywhere

```
docker build -t flm-server server
docker run -p 8080:8080 -v flm_data:/data flm-server
```
Put it behind HTTPS (Caddy, nginx, a cloud load balancer) and use `wss://`.

## Good to know

- Rooms not used for 30 days are deleted. Wrong room codes are rate-limited per address.
- Rooms, including the last shared project, are stored in the data folder (`--data`, `FLM_DATA`,
  or the `flm_data` Docker volume). Back it up if you care about keeping rooms.
- After updating the server code, redeploy it (for example Portainer's **Pull and redeploy**,
  or `docker compose up -d --build`). The app warns people when the server is too old for it.
