# tikstractormf

TikTok media downloader — Python library + CLI, gallery-dl/yt-dlp compatible cookies.

## Project memory

- Index: this README + `docs/` + `docs/memory/`.
- Compact memory: `docs/memory/architecture.md`, `docs/memory/decisions.md`, `docs/memory/state.md`, `docs/memory/conventions.md`, `docs/memory/testing.md`.
- Detailed docs: `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT.md`, `docs/SECURITY.md`, `docs/PRIVACY.md`, `docs/GIT_WORKFLOW.md`, `docs/DECISIONS.md`.
- LLM indexes: `llms.txt`, `llms-full.txt`.
- Agent instructions: `../AGENTS.md` (workspace root).
- Last documentation review: 2026-11-03.

## Stack

Python ≥ 3.10, `httpx[http2]`, `pydantic`, `typer`, `rich`. Core: `curl_cffi` (antibot), `browser-cookie3` (browser cookies). Optional: `playwright` (not used by core paths).

## Install

```bash
uv pip install -e ".[dev]"          # dev
uv pip install -e ".[antibot]"      # TLS impersonation
uv pip install -e ".[browser]"      # Playwright + cookies
```

## Safe orchestration

`--stop-on-restriction` is intended for schedulers: it disables internal API
and CDN retries, alternative CDN URLs, automatic refresh after 403, and queued
parallel requests. HTTP 401/403/429 and detected account challenges stop the
run with a nonzero exit. The default interactive behavior is unchanged.
In safe mode API redirects are not followed automatically. Login and challenge
redirects stop the run; `Retry-After` is reported in seconds when available.

## Quickstart

Library:

```python
from tikstractormf import Tiktokscraper
scraper = Tiktokscraper(cookies="cookies.txt")
posts = scraper.get_posts("user", limit=20)
for post in posts:
    for media in post.media:
        scraper.download(media, dest="./dl", username=post.username, date_iso=post.datetime_iso)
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

## Modules

| Module | Responsibility |
|---|---|
| client.py | Facade, wiring, download orchestration |
| api.py | Profile resolution + item_list walk + post rehydration |
| _backend.py | httpx/curl_cffi backends |
| auth.py | Netscape/browser cookies |
| models.py | Post/Media/Profile |
| template.py | Filename/directory rendering |
| rate_limit.py | Cooldowns + backoff |
| archive.py | Download ledger |
| downloader.py | CDN download + adoption |
| cli.py | Typer CLI |

## Docker

Published to GitHub Container Registry (GHCR) on every push to `main`:

```bash
# slim (~150 MB): core only, fast GraphQL path
docker pull ghcr.io/extractorsmf/tikstractormf:slim

# full (~1 GB): slim + antibot (curl_cffi) + browser (Playwright)
docker pull ghcr.io/extractorsmf/tikstractormf:full   # also tagged :latest
docker pull ghcr.io/extractorsmf/tikstractormf:1.2.0
```

Run (mount cookies and destination as volumes; never bake secrets into the image):

```bash
docker run --rm \\
  -v $(pwd)/cookies.txt:/cookies.txt:ro \\
  -v $(pwd)/dl:/dl \\
  ghcr.io/extractorsmf/tikstractormf:full \\
  --cookies /cookies.txt --dest /dl @user
```

- `TIKTOK_USE_SANDBOX=1` is set in the `full` image so Playwright works unprivileged.
- Multi-arch: `linux/amd64`, `linux/arm64`.

## Install from PyPI

```bash
pip install tikstractormf
pip install 'tikstractormf[browser]'
pip install 'tikstractormf[antibot]'
```

## Essential commands

```bash
uv run pytest -q
uv run ruff check .
uv run mypy tikstractormf scripts
```

## Key constraints

- Ledger opt-in (`--archive`); keyed by `(post_id, index)`.
- Browser fallback runs anonymously.
- GraphQL doc_id is discovered, not hardcoded.
- stdout = one line per downloaded file; diagnostics on stderr.
- Do not commit secrets or personal identities.

## More details

- Usage/CLI details: `docs/DEVELOPMENT.md` (commands), `docs/ARCHITECTURE.md` (flow).
- Security/privacy: `docs/SECURITY.md`, `docs/PRIVACY.md`.
- Git/commits: `docs/GIT_WORKFLOW.md`.
- Decisions: `docs/DECISIONS.md`.
- Known issues/state: `docs/memory/state.md`.

## Status

37 tests pass; ruff and mypy clean. Known gaps: profile-pic ext derivation, URL freshness on large profiles. See `review.md`.
