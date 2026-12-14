# Hosting the room server

The app needs one always-on room server that everyone connects to. It's tiny: one Python
process, about 50 MB of memory. You do this once.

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
Point the tunnel at Traefik over plain http (e.g. `http://traefik:80`). Set `FLM_HOST`,
`FLM_ENTRYPOINT` and `FLM_NETWORK` if yours differ from `flm.simonstmichel.dev`, `web`, `proxy`.

## Option C: Docker anywhere

```
docker build -t flm-server server
docker run -p 8080:8080 -v flm_data:/data flm-server
```
Put it behind HTTPS (Caddy, nginx, a cloud load balancer) and use `wss://`.

Rooms not used for 30 days are deleted. Wrong room codes are rate-limited per address.
