# Watch Later Digest

Paste the links you copied from your YouTube **Watch Later** page and get a thumbnail, title and a
3–5 bullet summary for every video — with the sponsor reads, VPN pitches and "use code" junk removed.

Summaries are stored in **your browser's local storage**, so re-pasting an updated list only
summarises what is new — pasting never deletes a summary you already have.

![Publish container](https://github.com/clove3am/yt-summarizer/actions/workflows/docker.yml/badge.svg)

## Features

- **Paste-and-go** — drop the whole copied Watch Later page, a `.txt` file, or a list of links. Only
  video links are extracted; channel links, duplicates and trailing `&list=…&index=…` noise are ignored.
- **Server-side transcript + summary** — [yt-dlp](https://github.com/yt-dlp/yt-dlp) fetches metadata
  and captions, [Mistral Small](https://mistral.ai/) writes the summary.
- **Inferred summaries are labelled** — if a video has no usable captions, the description is used
  instead and the card is badged *Inferred from description*.
- **DeArrow titles (thumbnails opt-in)** — where the community has submitted a better title on
  [DeArrow](https://dearrow.ajay.app), the card uses it and shows the original title; the summariser
  is told both so the bullets stay accurate. Crowd thumbnails are available but **off by default**
  (`DEARROW_THUMBNAILS=true` to enable). DeArrow being down never blocks a summary.
- **No ads in the summary** — the prompt explicitly drops sponsor segments, promo codes, affiliate
  links, merch plugs and "like and subscribe" filler, and a second filter removes any leftovers.
- **Local-first** — summaries never leave the browser; the server is stateless, holds no database
  and keeps your API key private.
- **Additive pastes** — videos already in the library are reused without another API call, and
  videos missing from the new paste stay put. Nothing is deleted unless you say so.
- **Favourites** — star a card to pin it for the ★ Favourites filter; the star survives reloads.
- **Housekeeping** — copy a video's URL, delete a single summary (with an 8-second **Undo**), or
  delete everything from the ⋮ menu.
- **Export** — ⋮ → *Export summaries (.txt)* downloads the whole library as plain text.
- **Polite pacing** — yt-dlp lookups start 1–10 s apart (random, configurable) so a long list does not
  hammer YouTube; extractions and summaries still overlap.
- **Home-server ready** — one small multi-arch container (amd64/arm64), health endpoint, optional
  basic auth, and CI that republishes the image as soon as a new yt-dlp release appears on PyPI.

## How it works

```
browser (localStorage)                 server (stateless)              upstream
┌────────────────────┐   1 video id   ┌──────────────────────┐   yt-dlp   ┌──────────┐
│ paste → extract ids │ ─────────────▶ │ metadata + captions  │ ─────────▶ │ YouTube  │
│ merge / save        │ ◀───────────── │ DeArrow branding     │ ─────────▶ │ DeArrow  │
│                     │                │ Mistral Small summary│ ─────────▶ │ Mistral  │
└────────────────────┘  card record   └──────────────────────┘            └──────────┘
```

1. The page extracts unique video ids from whatever you paste and keeps their order.
2. Anything already in `localStorage` is rendered immediately — it is never re-summarised.
3. New ids are sent to `POST /api/summarize` one at a time (3 in flight) so cards appear progressively.
4. The server runs yt-dlp, picks the best English caption track (`json3` → `vtt` → `srv1`), then asks
   Mistral for 3–5 bullets in JSON. If captions are unavailable it retries with another YouTube
   player client, then falls back to the description.
5. DeArrow is queried for the same id. Locked titles/thumbnails win, then votes; if the community
   prefers the original, YouTube's version stays. Failures or empty results are ignored silently.
6. The finished card (metadata + summary + source + model + timestamp) is saved in the browser.
7. The paste is merged into the library: new ids are added in paste order and every older summary
   stays (the paste's ids come first, then the rest). Deleting is always an explicit action.

## Quick start

Requirements: Docker with Compose, and a Mistral API key from <https://console.mistral.ai/api-keys>.

```bash
git clone https://github.com/clove3am/yt-summarizer.git
cd yt-summarizer
cp .env.example .env        # then put your key in MISTRAL_API_KEY
docker compose pull
docker compose up -d
```

Open <http://localhost:8080>, paste your Watch Later list and press **Summarise**.

The first video takes a few seconds (yt-dlp extraction + one Mistral call). Progress is shown at the
top; the queue can be stopped at any time and resumed by pressing **Summarise** again.

## Deploying on your home server

The published image is `ghcr.io/clove3am/yt-summarizer:latest` for `linux/amd64` and `linux/arm64`
(Raspberry Pi 4/5, most NAS boxes).

```bash
# on the server
mkdir -p /opt/yt-summarizer && cd /opt/yt-summarizer
curl -fsSLO https://raw.githubusercontent.com/clove3am/yt-summarizer/main/docker-compose.yml
curl -fsSLO https://raw.githubusercontent.com/clove3am/yt-summarizer/main/.env.example
cp .env.example .env        # add MISTRAL_API_KEY
docker compose up -d
```

> The compose file expects `.env` in the same directory. Keep the container on a trusted LAN, or put
> it behind your reverse proxy — see *Access control* below.

### Updating

There is no auto-updater in the compose file — update whenever it suits your setup:

```bash
docker compose pull && docker compose up -d
```

Your summaries live in the browser, so replacing or restarting the container loses nothing. Hook the
two commands into whatever updater you already run.

### Access control

For anything reachable from outside your LAN, set both:

```dotenv
APP_USERNAME=me
APP_PASSWORD=a-long-random-password
```

All routes then require HTTP Basic auth (the browser prompts automatically). `GET /api/health` stays
open so container health checks keep working.

A reverse proxy works out of the box, including under a sub-path like `https://home.example/yt/`, because
the UI uses relative URLs. No CORS configuration is needed — the API is same-origin.

### Private image (optional)

If you make the repository/package private, log in with a PAT that has `read:packages`:

```bash
echo "$GHCR_PAT" | docker login ghcr.io -u YOUR_GITHUB_USERNAME --password-stdin
```

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `MISTRAL_API_KEY` | *(required)* | Mistral API key. Server-side only. |
| `MISTRAL_MODEL` | `mistral-small-latest` | Any Mistral chat model. |
| `MISTRAL_API_BASE` | `https://api.mistral.ai/v1` | Point at a proxy or compatible gateway. |
| `APP_PORT` | `8080` | Host port published by Compose. |
| `APP_USERNAME` / `APP_PASSWORD` | *(unset)* | Enables HTTP Basic auth when both are set. |
| `MAX_PARALLEL` | `3` | Concurrent video jobs inside the container. |
| `MAX_TRANSCRIPT_CHARS` | `90000` | Transcripts longer than this are trimmed in the middle. |
| `HTTP_TIMEOUT` | `45` | Mistral request timeout, seconds. |
| `YTDLP_STAGGER_MIN` | `1` | Minimum random pause between YouTube lookups, seconds. |
| `YTDLP_STAGGER_MAX` | `10` | Maximum random pause between YouTube lookups. Set both to `0` to disable. |
| `DEARROW_ENABLED` | `true` | Master switch for all DeArrow lookups. |
| `DEARROW_TITLES` | `true` | Use crowd-sourced titles when available. |
| `DEARROW_THUMBNAILS` | `false` | Use crowd-sourced thumbnail frames; YouTube's thumbnail stays by default. |
| `DEARROW_BASE_URL` | `https://sponsor.ajay.app` | DeArrow API base; point at a mirror if you prefer. |
| `DEARROW_TIMEOUT` | `5` | Seconds to wait for DeArrow before falling back to YouTube metadata. |
| `DEARROW_MIN_VOTES` | `1` | Minimum votes for an unlocked title/thumbnail submission (locked ones always win). |
| `YTDLP_COOKIES_FILE` | *(unset)* | Path to a Netscape `cookies.txt` for age-restricted videos. |
| `YTDLP_PROXY` | *(unset)* | Proxy for yt-dlp, e.g. `http://192.168.1.10:8080`. |
| `LOG_LEVEL` | `info` | `debug` adds caption fetch detail. |
| `TZ` | `Pacific/Auckland` | Container timezone. |

Using cookies on a home server:

```yaml
services:
  yt-summarizer:
    volumes:
      - ./cookies.txt:/data/cookies.txt:ro
    environment:
      YTDLP_COOKIES_FILE: /data/cookies.txt
```

## Keeping yt-dlp current

yt-dlp ships extractor fixes constantly — a stale copy is the usual cause of "could not read the video".

This repo handles it in three steps:

1. **Release watcher** — [`yt-dlp release watcher`](.github/workflows/ytdlp-release.yml) runs hourly,
   asks PyPI for the latest version and compares its release timestamp with the newest successful
   image build. Only when the release is newer does it trigger the container build, pinned to that
   exact version. No fixed weekly rebuilds, and nothing happens when yt-dlp has not changed.
2. **Builds always install the newest yt-dlp.** `Dockerfile` runs `pip install --upgrade yt-dlp`
   (the version is printed in the build log), so builds from a push or manual run also pick up the
   latest extractors. Python and front-end tests run before anything is published.
3. **You pull the image** with `docker compose pull && docker compose up -d` (or your own updater).

Additional controls:

- Run the workflow manually: **Actions → Publish container → Run workflow**.
- Pin a specific version for a hotfix: same dialog, enter e.g. `2026.12.12` in `ytdlp_version`.
- Watch the checks on the **Actions → yt-dlp release watcher** run; its summary shows the PyPI
  version, whether a rebuild was needed, and whether one was already in flight.
- The workflow also smoke-tests the freshly built image: it starts it, waits for `/api/health`,
  checks the UI assets are served, posts an invalid id (expects `400`) and prints the bundled
  yt-dlp version to the job log.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
MISTRAL_API_KEY=... .venv/bin/python -m app       # http://localhost:8080
```

No front-end build step: `web/` is served directly by FastAPI.

Tests:

```bash
.venv/bin/python -m pytest -q        # backend: captions, prompt, API contract
deno test --no-check tests/web       # front-end: link parsing, store normalisation, pruning
```

Layout:

```
app/
  main.py        FastAPI routes, auth, static hosting
  youtube.py     yt-dlp metadata + caption retrieval (with retries)
  captions.py    caption track selection and json3/vtt/srv1 parsing
  summarize.py   Mistral prompt, JSON validation, promo filtering
  config.py      environment settings
web/
  index.html     single page UI
  app.js         queue, local storage, rendering
  lib.js         pure helpers (shared with tests)
  styles.css
tests/           pytest + Deno tests
```

### API

`POST /api/summarize`

```json
{ "id": "dQw4w9WgXcQ" }
```

```json
{
  "ok": true,
  "id": "dQw4w9WgXcQ",
  "elapsedMs": 7421,
  "staggerMs": 0,
  "video": {
    "id": "dQw4w9WgXcQ",
    "title": "…",
    "originalTitle": "… (null when unchanged)",
    "titleSource": "dearrow",
    "titleVotes": 4,
    "channel": "…",
    "channelUrl": "…",
    "duration": 213,
    "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
    "thumbnailSource": "youtube",
    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "publishedAt": "2026-01-02",
    "viewCount": 1234,
    "summary": {
      "bullets": ["…", "…", "…"],
      "source": "auto",
      "inferred": false,
      "transcriptChars": 41234,
      "truncated": false
    },
    "model": "mistral-small-latest",
    "generatedAt": "2026-12-27T08:15:00+00:00"
  }
}
```

`staggerMs` reports how long the request waited for its turn in the yt-dlp pacing queue.
`summary.source` is one of `captions` (uploader subtitles), `auto` (YouTube auto captions),
`description` (inferred) or `title` (inferred, no description). Errors return `{ "ok": false, "code": …, "error": … }`
with `400` for a malformed id, `422` for unavailable videos, `502` for upstream failures and `503`
when the API key is missing.

`titleSource`/`thumbnailSource` are `dearrow` or `youtube`; `originalTitle` holds the YouTube title
when DeArrow renamed the card. With `DEARROW_THUMBNAILS=true`, `thumbnail` points at
`dearrow-thumb.ajay.app` and `thumbnailSource` becomes `dearrow`.

`GET /api/health` returns
`{ ok, model, ytdlp, mistralConfigured, authEnabled, ytdlpStagger, dearrowEnabled, dearrowTitles, dearrowThumbnails }`.

## Notes and limits

- **Quality follows the captions.** Auto captions garble names and numbers; the model is told not to
  invent details, but treat specifics with care. Cards whose summary came from a description are
  labelled so you know they are high level.
- **YouTube rate limits.** Lookups are spaced 1–10 s apart by default (see `YTDLP_STAGGER_*`); the
  caption endpoint can still answer `429`, in which case the server retries with a different player
  client and then falls back to the description (badged as inferred).
- **“Requested format is not available”.** This raw yt-dlp error happened on videos that expose no
  playable formats to the default client. The extractor now runs with `ignore_no_formats_error` and
  retries with `web_embedded`, `android` and `ios` clients before reporting a clean *unavailable*
  message, so metadata and captions still resolve. Update the image if you saw this on an older
  build: `docker compose pull && docker compose up -d`.
- **Pacing lengthens big lists.** With the default 1–10 s stagger, a 200-video paste takes roughly
  15–20 minutes of wall-clock time (lookups are spaced, summaries overlap). Lower `YTDLP_STAGGER_MAX`
  at your own risk if YouTube is happy with faster traffic.
- **Bot checks.** If YouTube asks for sign-in verification, mount a `cookies.txt` from a signed-in
  browser session and set `YTDLP_COOKIES_FILE`. A residential IP (your home server) rarely hits this.
- **Cost.** One Mistral call per new video, plus one retry if the model returns fewer than three
  bullets. `mistral-small-latest` keeps this cheap; re-pasting a list is free.
- **Storage.** Summaries are per browser profile. Clearing site data removes them; there is no server
  backup. Roughly 1–2 KB per video, comfortably inside the 5 MB `localStorage` budget for hundreds of
  videos.
- **Favourites and deletes are local too.** The stars and the library live in `localStorage`.
  *Delete all summaries* (⋮ menu) removes everything, stars included; deleting one card offers an
  **Undo** for a few seconds.
- **Exports are plain text.** The file is named `yt-summaries-YYYY-MM-DD.txt` and lists each video's
  title, original title (when DeArrow renamed it), channel, publish date, length, URL, summary source
  and bullets, with ★ on favourites.
- **DeArrow is optional and best-effort.** Titles are on by default; crowd thumbnails are opt-in via
  `DEARROW_THUMBNAILS=true`. Submissions must pass the vote threshold, cards are badged *DeArrow title*
  and keep the original title visible. `DEARROW_ENABLED=false` or `DEARROW_TITLES=false` narrows or
  disables the lookups. Settings apply to newly summarised videos; existing cards keep what they have
  (use *Summarise all again* to refresh them).
- **Failures are per video.** A dead or region-blocked link renders an error card with its own **Try
  again** button; the rest of the list is unaffected. Use the ⋮ menu for *Retry failed videos* or
  *Summarise all again*.

## Privacy

- The Mistral key lives in the container environment and is never sent to the browser.
- The server stores nothing: no database, no transcript cache, no logs of your library. Only request
  metadata (video id, timings, summary source) appears in container logs.
- Thumbnails come from `i.ytimg.com`; with `DEARROW_THUMBNAILS=true` they can also come from
  `dearrow-thumb.ajay.app`.
- DeArrow lookups send only the public video id to `sponsor.ajay.app` (or your `DEARROW_BASE_URL`);
  disable them with `DEARROW_ENABLED=false`. Everything else is same-origin.

## License

[MIT](LICENSE)
