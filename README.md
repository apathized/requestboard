# requestboard

[![image](https://github.com/apathized/requestboard/actions/workflows/image.yml/badge.svg)](https://github.com/apathized/requestboard/actions/workflows/image.yml)
[![ghcr.io](https://img.shields.io/badge/ghcr.io-apathized%2Frequestboard-2496ED?logo=docker&logoColor=white)](https://github.com/apathized/requestboard/pkgs/container/requestboard)
[![docker](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](#setup-docker)
[![python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![fastapi](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
![no build step](https://img.shields.io/badge/frontend-plain%20HTML%2FCSS%2FJS-fabd2f)
[![built with claude code](https://img.shields.io/badge/built%20with-Claude%20Code-D97757?logo=claude&logoColor=white)](https://claude.com/claude-code)

seerr only tells the homelab admin what is approved and then available. this attempts to solve that, allowing other users on my network to see their requests episode by episode, and what has successfully downloaded.

this was also used as a test of claude code's capabilities, which was fascinating to see, essentially, besides design elements i wished for, this is all vibe-coded. was really cool to see this project happen on the go. i don't intend this to be used by other people, given its vibe-coded nature and possible security holes, but if you wish to fork it or try it locally only, go right ahead!

## screenshots

<p align="center">
  <img src="docs/screenshots/phone.webp" alt="phone view" width="32%">
  &nbsp;
  <img src="docs/screenshots/phone-breakdown.webp" alt="episode breakdown on a phone" width="32%">
</p>
<p align="center">
  <img src="docs/screenshots/desktop.webp" alt="requestboard on desktop" width="100%">
</p>
<p align="center">
  <img src="docs/screenshots/desktop-breakdown.webp" alt="episode breakdown popover on desktop" width="100%">
</p>

<sub>screenshots using mock data.</sub>

## what it does

- shows every request from seerr: **in progress** up top, **recently completed** below
- tap a card (or hover on desktop) to see every episode and where it's at
- a **ping** button that @'s me on discord when something's stuck
- a **search again** button that makes sonarr/radarr look again (rate limited so nobody gets the server banned from indexers)
- refreshes itself every minute, works on phones, laptops and big monitors

| state | what it means |
|---|---|
| 🟢 downloaded | sonarr has the file |
| 🔵 downloading | in the queue, shows % and ETA |
| 🟠 stalled | the torrent is stuck |
| 🔴 can't find | it aired, but nothing's been found to download |
| ⚫ not aired | not out yet |

*only the seasons people actually requested in seerr count. a show someone asked for season 2 of doesn't show up as "3/80 downloaded" because of the other seasons.*

## setup (docker)

you need seerr (or jellyseerr/overseerr, same api), sonarr and radarr. requestboard only needs their urls and api keys.

```yaml
services:
  requestboard:
    image: ghcr.io/apathized/requestboard:latest
    container_name: requestboard
    restart: unless-stopped
    ports:
      - "8000:8000"          # or skip this and put it behind your reverse proxy
    environment:
      SEERR_URL: http://seerr:5055
      SEERR_API_KEY: ${SEERR_API_KEY}
      SONARR_URL: http://sonarr:8989
      SONARR_API_KEY: ${SONARR_API_KEY}
      RADARR_URL: http://radarr:7878
      RADARR_API_KEY: ${RADARR_API_KEY}
      # optional, see the table below
      REQUESTBOARD_DISCORD_WEBHOOK: ${REQUESTBOARD_DISCORD_WEBHOOK}
      REQUESTBOARD_DISCORD_USER_ID: ${REQUESTBOARD_DISCORD_USER_ID}
    # if your *arrs live on a shared docker network, join it so the urls above resolve:
    # networks: [proxy]

# networks:
#   proxy:
#     external: true
```

```sh
docker compose up -d
# then open http://<your server>:8000
```

or the one-liner:

```sh
docker run -d --name requestboard -p 8000:8000 \
  -e SEERR_URL=http://seerr:5055 -e SEERR_API_KEY=... \
  -e SONARR_URL=http://sonarr:8989 -e SONARR_API_KEY=... \
  -e RADARR_URL=http://radarr:7878 -e RADARR_API_KEY=... \
  ghcr.io/apathized/requestboard:latest
```

> [!WARNING]
> **there's no login.** anyone who can open the page can see what's being requested and press the buttons. keep it on your LAN / tailscale / behind your reverse proxy's access list. don't port-forward it to the internet.

## environment variables

nothing is baked into the image, everything comes from env vars when the container starts. api keys and the webhook stay on the server, the browser never sees them.

| variable | required | what it does |
|---|---|---|
| `SEERR_URL` | ✅ | base url of seerr, e.g. `http://seerr:5055` |
| `SEERR_API_KEY` | ✅ | seerr → settings → general → api key |
| `SONARR_URL` | ✅ | e.g. `http://sonarr:8989` |
| `SONARR_API_KEY` | ✅ | sonarr → settings → general → api key |
| `RADARR_URL` | ✅ | e.g. `http://radarr:7878` |
| `RADARR_API_KEY` | ✅ | radarr → settings → general → api key |
| `REQUESTBOARD_DISCORD_WEBHOOK` | for ping | discord channel → edit → integrations → webhooks → copy url. without it the ping button just errors |
| `REQUESTBOARD_DISCORD_USER_ID` | for ping | who gets @'d. discord settings → advanced → developer mode on, then right click yourself → copy user id. it's the only mention the message is ever allowed to make, so no surprise @everyone |
| `REQUESTBOARD_PUBLIC_URL` | no | makes the discord message title link back to the board |
| `REQUESTBOARD_NAME_MAP` | no | rename seerr display names on the cards, e.g. `admin=Jane,olduser=Sam` |
| `REQUESTBOARD_SOURCE` | no | `live` (default) or `mock` for fake data. handy for messing with the look without touching your server |

there's a copy of all of these in [`.env.example`](.env.example).

## local dev

```sh
git clone https://github.com/apathized/requestboard.git
cd requestboard
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt

cp .env.example .env.dev      # fill in your urls + keys. it's gitignored
.venv/bin/uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

- `REQUESTBOARD_SOURCE=mock` in `.env.dev` gives you fake data, nothing touches your server (pings and searches are no-ops too)
- `.venv/bin/python -m pytest -q` runs the tests
- `.venv/bin/python -m scripts.dump_samples` saves real api responses to `samples/` (gitignored), handy for checking the rules against your own data
- phone view in a chromium browser: `ctrl+shift+i`, then `ctrl+shift+m`, then reload so it picks up touch mode

## credits

- built with [claude code](https://claude.com/claude-code)
- colors are [gruvbox](https://github.com/morhetz/gruvbox)
- header art is a gruvbox pixel-art wallpaper i found online, if it is yours and you wish for credits or to be changed please contact me!
