# requestboard

[![image](https://github.com/apathized/requestboard/actions/workflows/image.yml/badge.svg)](https://github.com/apathized/requestboard/actions/workflows/image.yml)
[![ghcr.io](https://img.shields.io/badge/ghcr.io-apathized%2Frequestboard-2496ED?logo=docker&logoColor=white)](https://github.com/apathized/requestboard/pkgs/container/requestboard)
[![docker](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](#setup-docker)
[![python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![fastapi](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![no build step](https://img.shields.io/badge/frontend-plain%20HTML%2FCSS%2FJS-fabd2f)](#how-it-works)
[![built with claude code](https://img.shields.io/badge/built%20with-Claude%20Code-D97757?logo=claude&logoColor=white)](https://claude.com/claude-code)

testing claude-code, built a status page for the jellyfin users at my house so they can see what's actually going on with their requests.

seerr only really tells you "approved" and then eventually "available". everything in between is a black box, so my housemates would just ask me "hey is my show downloading??" a lot lol. requestboard shows every requested show and movie, episode by episode: what's downloaded, what's downloading (with % and ETA), what's stalled, what can't be found, and what hasn't aired yet. there's also a button to ping me on discord when something's stuck, and a (rate-limited) button to make sonarr/radarr search again.

it's mobile-first since everyone checks it on their phone, but it scales up fine to laptops and big monitors. gruvbox dark, because obviously.

<p align="center">
  <img src="docs/screenshots/desktop.webp" alt="requestboard on desktop" width="100%">
</p>
<p align="center">
  <img src="docs/screenshots/phone.webp" alt="phone view" width="32%">
  &nbsp;
  <img src="docs/screenshots/phone-breakdown.webp" alt="episode breakdown on a phone" width="32%">
</p>
<p align="center">
  <img src="docs/screenshots/desktop-breakdown.webp" alt="episode breakdown popover on desktop" width="100%">
</p>

<sub>screenshots are the built-in mock data, not my actual server.</sub>

## what it does

- **in progress** up top, **recently completed** (last 14 days) underneath
- each card shows the poster, season(s), a colored progress bar and "7/10 downloaded"
- tap a card on your phone (or hover on desktop) for the full episode breakdown. long runs of downloaded episodes fold up so the stuck ones are easy to find
- shows that are caught up but still airing land in completed with a "next ep sat" badge
- movies get the same card, just one row
- auto-refreshes every ~60s, no reload needed
- **ping**: sends a discord message (a random roast of the admin, never repeats until it's used every line) that @'s you, with the poster and exactly which episodes are stuck. once per title per day
- **search again**: tells sonarr/radarr to look again. stalled downloads get swapped for a different release. heavily rate-limited, see below
- if sonarr or whatever goes down, the page keeps showing the last good data and says so instead of just dying

### episode states

| state | what it means |
|---|---|
| 🟢 downloaded | sonarr has the file |
| 🔵 downloading | it's in the queue, shows % and ETA. "queued" if it's waiting on a delay profile |
| 🟠 stalled | the torrent is stuck (qbittorrent's "stalled with no connections" warning, or a blocked import) |
| 🔴 can't find | it aired, it's monitored, there's no file and nothing in the queue |
| ⚫ not aired | air date is in the future (or unreleased movie) |

only the seasons people actually requested in seerr count. a show someone asked for season 2 of doesn't show up as "3/80 downloaded" because of the other seasons.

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

the image has a healthcheck on `/healthz` (doesn't hit your *arrs), so `docker ps` will tell you if it's happy. it's `linux/amd64` only right now.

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

## the buttons (and why they're rate limited)

**ping** shows up on cards with stalled or can't-find episodes. it posts to your discord webhook, then the button turns into "Ryan's been pinged ✓" for everyone for 24h. (yes it says Ryan, it's my board lol. change it in `static/app.js` if you're not also named ryan.)

**search again** is right next to it. what it actually does:

- **stalled** → removes the stuck download from the client, blocklists that release, and sonarr/radarr grabs a different one (same thing [decluttarr](https://github.com/ManiMatter/decluttarr) does on its schedule, this just does it now)
- **a whole season missing** → one season search (one query per indexer instead of one per episode)
- **some episodes missing** → one episode search for just those
- **movie missing** → a movie search

searching hammers your indexers, and too much of it can get you rate-limited or banned, so:

- each title can be searched **once per 24h**
- the whole board gets **3 searches per rolling hour**. when they're used up every button turns into a little "search in 41:12" countdown
- the first press on each device shows a "please don't spam this" warning, and cards with stalled downloads warn **every** time (decluttarr already handles those, are you sure?)

limits live in memory, so restarting the container resets them. no database on purpose.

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
- `.venv/bin/python -m scripts.dump_samples` saves real api responses to `samples/` (gitignored). the rules were written against real responses, not the docs, and this is how you check them against yours
- phone view in a chromium browser: `ctrl+shift+i`, then `ctrl+shift+m`, then reload so it picks up touch mode

## how it works

```
phone ──► requestboard (fastapi) ──► seerr    which titles were requested, by who, which seasons
                                 ├─► sonarr   series, episodes, queue, history
                                 ├─► radarr   movies, queue, history
                                 └─► discord  pings (only when someone presses the button)
```

- one container. fastapi backend, plain html/css/js frontend, no build step, no database
- the backend fetches everything in parallel and caches it for 30s. after that it serves the cached board instantly and refreshes in the background, so phones never wait on the ~4s it takes to talk to everything. the cache warms up when the container starts
- episode lists are only fetched for shows that could actually be on the board (incomplete, in the queue, or imported recently), not your whole library

some fun stuff that only showed up once it was pointed at real data:

- **quality upgrades look like new downloads.** an upgrade replaces the file and resets its date, so a mass upgrade (hi profilarr) made half my library show up as "recently completed". completed now comes from sonarr/radarr history and skips imports that were upgrades
- **season packs** show up as one queue item per episode, all sharing one torrent. progress is the pack's, and "search again" only removes the torrent once
- **stalled** isn't a tracked-download status, it's a queue `warning` with qbittorrent's message in it
- **radarr release dates** are midnight UTC, which is the day before for anyone in the americas, so they're shown as plain dates
- requests for deleted media, declined requests and pending ones are skipped

### api

| endpoint | what |
|---|---|
| `GET /api/board` | the board as JSON (shape documented at the top of [`app/mock.py`](app/mock.py)) |
| `GET /api/board/mock` | same shape, fake data |
| `POST /api/ping/{id}` | ping discord about a stuck title |
| `POST /api/search/{id}` | search again (429 with the limit info when you're over) |
| `GET /healthz` | `{"ok": true}`, for docker / uptime kuma |

### project layout

```
app/
  main.py         routes, limits wiring, cache warmup
  board.py        all the rules: requests + episodes + queue + history -> board
  clients.py      seerr / sonarr / radarr clients (just the endpoints it uses)
  actions.py      discord ping, search again, rate limits
  ping_lines.py   the roasts
  config.py       env vars
  mock.py         fake data + the JSON shape docs
static/           index.html, styles.css, app.js, images
tests/            rules, actions and endpoint tests
scripts/          dump_samples.py
```

## credits

- built with [claude code](https://claude.com/claude-code) as a "can it actually do this" experiment. it could
- colors are [gruvbox](https://github.com/morhetz/gruvbox)
- header art is a gruvbox pixel-art wallpaper from my wallpaper folder. if it's yours, lmk and i'll credit you or swap it
