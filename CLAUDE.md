# requestboard

A read-only status page for a household's Seerr requests. Seerr only shows approved → available. This page shows what's actually happening with each episode. The main users are housemates who aren't technical and are mostly on phones.

**UI rule:** mobile-first, but it has to look good and scale well on phones, laptops and big monitors.

**This repo is public.** Never commit keys, `.env*`, real API dumps (`samples/`), hostnames, or personal details. Deployment specifics and the owner's setup live in `CLAUDE.local.md` (gitignored). Read it if it exists.

## Stack
- Python with FastAPI and httpx, all in one container
- Frontend is plain HTML/CSS/JS served by the same app. No build step.
- No database.
- API keys never reach the browser. The browser only talks to this backend.
- **Design rule:** base URLs and API keys always come from env vars (`SEERR_URL`, `SONARR_URL`, `RADARR_URL` and their keys). Moving from dev to the server should only change config, never code.
- Image: built by a GitHub Actions workflow on push to `main` and published as `ghcr.io/apathized/requestboard:latest` (public).

## Layout (as of chunk 1)
- `app/main.py`: FastAPI app. Serves `static/` at `/`, plus `GET /api/board` and `POST /api/ping/{id}`.
- `app/mock.py`: fake board data (chunk 1). Chunk 2 replaces it with real Seerr/Sonarr/Radarr data in the **same JSON shape** (documented at the top of `mock.py`), so the frontend doesn't change.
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
- POSTs to a Discord webhook (`REQUESTBOARD_DISCORD_WEBHOOK`) with the title and the stuck episodes
- Cooldown is one ping per title per 24 hours, kept in memory on the server, so every device sees the pinged state
- Optional: the same click triggers a Sonarr `EpisodeSearch` (or Radarr `MoviesSearch`) for the stuck items. Ask the owner during chunk 4.

## Chunks: stop after each one and wait for the owner's "go"
The owner is working within a usage budget. Do one chunk per "go" and never start the next one on your own.
1. **Mockup:** a static page with fake data showing the cards, popover and ping button, served on localhost. Iterate on the look here. ✅ first pass 2026-12-09
2. **Backend:** Seerr, Sonarr and Radarr clients plus the state rules. First dump real API responses to `samples/` (gitignored) and write the code against those rather than the docs.
3. **Wire it up:** the page pulls live data from the backend and auto-refreshes.
4. **Ping button:** webhook, cooldown, and the re-search if the owner wants it.
5. **Ship:** Dockerfile + GitHub Actions workflow building `ghcr.io/apathized/requestboard` (make sure the package is public after the first run). Test the container locally, then deploy per `CLAUDE.local.md`.
