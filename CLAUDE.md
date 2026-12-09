# requestboard

A read-only status page for a household's Seerr requests. Seerr only shows approved → available. This page shows what's actually happening with each episode. The main users are housemates who aren't technical and are mostly on phones.

**UI rule:** mobile-first, but it has to look good and scale well on phones, laptops and big monitors.

**This repo is public.** Never commit keys, `.env*`, real API dumps (`samples/`), hostnames, or personal details. Deployment specifics and the owner's setup live in `CLAUDE.local.md` (gitignored). Read it if it exists.

## Stack
- Python with FastAPI and httpx, all in one container
- Frontend is plain HTML/CSS/JS served by the same app. No build step.
- No database.
- API keys never reach the browser. The browser only talks to this backend.
- **Design rule:** base URLs and API keys always come from env vars (`SEERR_URL`, `SONARR_URL`, `RADARR_URL` and their keys). Moving from dev to the server should only change config, never code. Keys are supplied at runtime by whoever runs the container. They're never baked into the image (`.dockerignore` excludes `.env*`) or committed (`.env.example` holds blank placeholders only).
- Image: built by a GitHub Actions workflow on push to `main` and published as `ghcr.io/apathized/requestboard:latest` (public).

## Layout (as of chunk 4)
- `app/main.py`: FastAPI app. Serves `static/` at `/`, plus `GET /api/board` (live data, or mock if `REQUESTBOARD_SOURCE=mock`), `GET /api/board/mock` (always fake), `POST /api/ping/{id}` and `POST /api/search/{id}`. Warms the cache at startup. Mock mode never calls Discord or the *arrs.
- `app/actions.py`: Discord payload + send, the search executor, and the in-memory limits (`Cooldown`, `Budget`).
- `app/ping_lines.py`: the joke lines (shuffle bag, no repeats).
- `app/mock.py`: fake board data. Its docstring documents the board JSON shape that both mock and live follow.
- `app/config.py`: env-var config (falls back to `.env.dev` in dev).
- `app/clients.py`: async Seerr/Sonarr/Radarr clients (only the endpoints used).
- `app/board.py`: the rules. The docstring lists every rule and the real-data quirk behind it. `assemble()` is pure. `Board` caches for 30s, then serves the cached board instantly while refreshing in the background (up to 10 min old). If a service is down it serves the last good board with `stale: true`.
- Optional env: `REQUESTBOARD_NAME_MAP` (rename Seerr display names, e.g. `admin=Jane`) and `REQUESTBOARD_SOURCE` (`live`/`mock`).
- `scripts/dump_samples.py`: saves real API responses to `samples/` (gitignored). Rerun it when a rule needs checking against real data.
- `Dockerfile`: python slim, non-root, `HEALTHCHECK` on `/healthz` (doesn't touch the *arrs), access logs off. `.dockerignore` keeps `.env*`, samples, tests and docs out.
- `.github/workflows/image.yml`: runs the tests, then builds `linux/amd64` and pushes `ghcr.io/apathized/requestboard` (`:latest` + `:sha-…` on main, semver on `v*` tags). PRs build without pushing.
- `tests/`: rules tests on synthetic fixtures. Run with `.venv/bin/python -m pytest -q` (dev deps in `requirements-dev.txt`).
- `static/`: `index.html`, `styles.css`, `app.js`, `img/` (header banner + icons).
- Dev setup: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- Run: `.venv/bin/uvicorn app.main:app --reload --port 8000`, then open http://localhost:8000
- Local config goes in `.env.dev` (gitignored; confirm with `git check-ignore` before putting keys in it).

## What the page shows
- **In progress** on top and **Recently completed** (last 14 days) below
- Seerr's request list decides which titles appear. Sonarr and Radarr supply episode detail. Only count seasons that were actually requested.
- Each card has a poster, title, season(s), progress bar and "7/10 downloaded"
- Hover on desktop or tap on mobile opens the episode breakdown (popover on desktop, bottom sheet on phones)
- A show that's caught up but still airing goes under completed with a "next ep <date>" badge
- Movies get the same card with a single row from Radarr
- Auto-refresh about every 60 seconds
- Gruvbox dark theme
- Posters: placeholders in the mockup, TMDB later (Seerr gives `posterPath`).

## Episode states
| State | Rule |
|---|---|
| Downloaded | Sonarr episode `hasFile` |
| Downloading | In Sonarr `/api/v3/queue`. Show % and ETA. |
| Stalled | Queue item carrying qBittorrent's stalled warning |
| Can't find | Aired, monitored, no file, not in the queue |
| Not aired | `airDateUtc` is in the future |

Decluttarr's `remove_stalled` job removes stalled torrents and then Sonarr searches again. So "stalled" is usually short-lived. That's expected.

## Ping button
- Only on cards with stalled or can't-find episodes
- **Just a button.** It says "Ping", and after it's pressed it says "Ryan's been pinged ✓". No name field or any other input (decided 2026-12-09).
- POSTs to a Discord webhook (`REQUESTBOARD_DISCORD_WEBHOOK`): a random joke line @-ing `REQUESTBOARD_DISCORD_USER_ID`, plus an embed (poster, stuck episodes, requester). `allowed_mentions` only ever allows that one user.
- **Joke rules:** every line is at the admin's expense. Swearing is fine. Never joke about anyone else (no "your mom" jokes; housemates use this).
- Cooldown is one ping per title per 24 hours, kept in memory on the server, so every device sees the pinged state. A failed send sets no cooldown.

## Search again button
- Next to Ping, on stuck cards. Separate from ping (decided 2026-12-09).
- What it does (plan built in `board.py` `tv_search_plan` / `build_movie_item`, run in `actions.run_search`):
  - stalled → replace the download: `DELETE /api/v3/queue/{id}?removeFromClient=true&blocklist=true&skipRedownload=false` (one per downloadId, since season packs are one queue record per episode)
  - a season whose aired episodes are all missing (2+) → one `SeasonSearch`; other missing episodes → one `EpisodeSearch`; movies → `MoviesSearch`
  - always acts on a freshly fetched board, never a cached one
- Limits (in memory): one search per title per 24h, starting from the first press on requestboard; at most 3 searches per rolling hour across the whole board. When the budget is used up, buttons become a live "Search in mm:ss" countdown.
- Warning dialog: shown on the first press per device (localStorage `rb-search-warned`), and **every** time the card has stalled downloads, with a note that Decluttarr already handles stalled downloads.

## Chunks: stop after each one and wait for the owner's "go"
The owner is working within a usage budget. Do one chunk per "go" and never start the next one on your own.
1. **Mockup:** a static page with fake data showing the cards, popover and ping button, served on localhost. Iterate on the look here. ✅ first pass 2026-12-09
2. **Backend:** Seerr, Sonarr and Radarr clients plus the state rules. First dump real API responses to `samples/` (gitignored) and write the code against those rather than the docs. ✅ 2026-12-09 (live at `/api/board/live`)
3. **Wire it up:** the page pulls live data from the backend and auto-refreshes. Point the page at live data (keep mock available for dev), and make ping validate against live items. Frontend additions: real posters (`poster` URLs from TVDB/TMDB, with the placeholder as fallback), "Queued" instead of 0% when `queued`, the stall `note` in the breakdown, a banner when `stale`/`errors`. Requester names come from Seerr, renamed via `REQUESTBOARD_NAME_MAP`. ✅ 2026-12-09
4. **Ping button:** webhook, cooldown, and the re-search if the owner wants it. ✅ 2026-12-09 (Search again is a separate button)
5. **Ship:** Dockerfile + GitHub Actions workflow building `ghcr.io/apathized/requestboard` (make sure the package is public after the first run). Test the container locally, then deploy per `CLAUDE.local.md`. ✅ 2026-12-09 (live; image rebuilds on every push to main)
