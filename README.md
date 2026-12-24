# tikstractormf

TikTok media downloader — Python library + CLI with gallery-dl/yt-dlp compatible cookies.

## Stack and dependencies

Python ≥ 3.10.

Core dependencies (`pyproject.toml`): `httpx[http2]`, `pydantic`, `typer`, `rich`,
`curl_cffi` (TLS impersonation for `--impersonate`) and `browser-cookie3`
(`--cookies-from-browser`).

Optional extras:

- `browser`: adds Playwright. It is only used by `scripts/research_tiktok.py` and
  the Docker `full` image; the core library and CLI download paths do not use
  Playwright.
- `antibot`: kept as an empty compatibility alias for existing install commands.

## Install

```bash
uv pip install -e ".[dev]"          # development checkout
pip install tikstractormf           # core library + CLI
pip install 'tikstractormf[browser]'  # optional Playwright research helper
```

## Quickstart

Library:

```python
from tikstractormf import Tiktokscraper

scraper = Tiktokscraper(cookies="cookies.txt")
posts = scraper.get_posts("user", limit=20)
for post in posts:
    for media in post.media:
        scraper.download(
            media, dest="./dl", username=post.username, date_iso=post.datetime_iso
        )
scraper.download_profile_pic("user", dest="./dl")
```

CLI:

```bash
tikstractormf --cookies cookies.txt --dest ./dl @user
tikstractormf --cookies-from-browser brave --dest ./dl @user
tikstractormf --cookies cookies.txt --limit 50 --dest ./dl @user
tikstractormf --cookies cookies.txt --get-urls --dest ./dl @user
tikstractormf --cookies cookies.txt --dest ./dl @user --include posts --include profile
tikstractormf --cookies cookies.txt --dest ./dl @user --stories-only
tikstractormf --version
```

## Behavior notes

- **Rate limits:** defaults are `--cooldown 8000` (ms between downloads),
  `--batch-cooldown 180000` (ms after every 50 downloads) and `--rps 2.0` for the
  `item_list` API. `--no-rate-limit` disables them.
- **Audio:** `--with-audio` includes extracted audio from photo posts and stories.
  Without it, audio media is filtered out for both. `--audio-only` implies
  `--with-audio` and keeps only audio.
- **403 diagnostics:** written only when `--diagnostics-dir` is explicitly passed;
  no `.diagnostics` directory is created in `--dest` by default.
- **Safe orchestration:** `--stop-on-restriction` is intended for schedulers. It
  disables internal API/CDN retries, alternate CDN URLs, automatic refresh after
  403, and queued parallel requests. HTTP 401/403/429, HTTP 503 carrying a
  `Retry-After` header, and detected account challenges stop the run with a
  nonzero exit. In safe mode API redirects are not followed automatically; login
  and challenge redirects stop the run. `Retry-After` is reported in seconds when
  available. A 503 without `Retry-After` remains a generic error.
- **Archive:** the download ledger is opt-in via `--archive`, keyed by
  `(post_id, index)`, and lets re-runs skip already recorded media.
- **Templates:** `--filename-template` supports `{post_id}`, `{media_id}`,
  `{username}`, `{category}`, `{subcategory}`, `{extension}`, `{date:%Y-%m-%d}`,
  `{num:02d}`, `{version}` and `{file_id}`. `--directory-template` supports
  `{username}`, `{user}`, `{category}`, `{subcategory}`, `{scrapmf_root}` (and the
  legacy `{scarpmf_root}`).
- **Output contract (ScrapMF plugin):** stdout is one line per downloaded or
  reported file; diagnostics and summaries go to stderr; `--get-urls` prints media
  URLs directly.

## Modules

| Module | Responsibility |
|---|---|
| `client.py` | Public `Tiktokscraper` facade, wiring and refresh helper |
| `api.py` | Profile resolution, `item_list` walk and post rehydration |
| `_backend.py` | curl_cffi/httpx backends and Playwright cookie conversion |
| `auth.py` | Netscape/browser cookie loading and headers |
| `models.py` | `Post`/`Media`/`Profile` models and filename sanitizing |
| `template.py` | Filename/directory template rendering |
| `rate_limit.py` | Cooldowns, pacing and backoff |
| `archive.py` | Download ledger and adoption lookup |
| `downloader.py` | CDN download, retries and atomic publication |
| `cli.py` | Typer CLI entry point |

## Docker

Published to GitHub Container Registry (GHCR) on every push to `main`:

```bash
# slim: core library + CLI
docker pull ghcr.io/extractorsmf/tikstractormf:slim

# full: slim plus Playwright/Chromium for scripts/research_tiktok.py and
# compatibility/research workflows; core CLI paths do not require Playwright
docker pull ghcr.io/extractorsmf/tikstractormf:full   # also tagged :latest
```

Run (mount cookies and destination as volumes; never bake secrets into the image):

```bash
docker run --rm \
  -v $(pwd)/cookies.txt:/cookies.txt:ro \
  -v $(pwd)/dl:/dl \
  ghcr.io/extractorsmf/tikstractormf:full \
  --cookies /cookies.txt --dest /dl @user
```

The `full` image also includes `scripts/research_tiktok.py`; run it by overriding
the entrypoint (the helper writes `docs/research/tiktok_evidence.json` by default):

```bash
docker run --rm --entrypoint python \
  -v $(pwd)/cookies.txt:/cookies.txt:ro \
  -v $(pwd)/research:/app/docs/research \
  ghcr.io/extractorsmf/tikstractormf:full \
  scripts/research_tiktok.py --cookies /cookies.txt --url https://www.tiktok.com/@user
```

- `TIKTOK_USE_SANDBOX=1` is set in the `full` image so Playwright works unprivileged.
- Multi-arch: `linux/amd64`, `linux/arm64`.

## Development

```bash
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen mypy tikstractormf scripts
```

CI runs the test suite, ruff and mypy. See `CHANGELOG.md` for release history and
`tests/` for behavioral/contract coverage. The repository has no separate
documentation tree; this README, the CLI help, the changelog and the tests are the
reference.

## Key constraints

- Ledger is opt-in (`--archive`); keyed by `(post_id, index)`.
- Browser fallback runs anonymously unless cookies are supplied.
- GraphQL `doc_id` is discovered, not hardcoded.
- stdout = one line per downloaded file; diagnostics on stderr.
- Do not commit secrets or personal identities.
