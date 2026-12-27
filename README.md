# tikstractormf

Hola, soy Sbtn, CEO y fundador de MFApplications. TikTok has the media. You want the media. **tikstractormf** is the MFApplications extractor for TikTok — a Python library and CLI that pulls profiles, videos, photo carousels, stories, audio, and profile pics with stable `post_id` naming. Fast. Repeatable. No hand-wringing.

Part of the **ExtractorsMF / ScrapMF** family. Same family rules, same MFApplications efficiency.

## What it pulls (TikTok edition)

- Videos and photo carousels from a profile.
- Stories (`--stories-only` / `--include stories`).
- Audio extracted from photo posts and stories (`--with-audio`; `--audio-only` to keep audio only).
- Profile picture (`--profile-pic-only` / `--include profile`).
- A single post by URL/ID, or a full profile with a limit (`--limit`).

## What you need

- Python >= 3.10.
- Core deps: `httpx[http2]`, `pydantic`, `typer`, `rich`, `curl_cffi` (TLS impersonation), `browser-cookie3` (browser cookie import).
- Optional extra:
  - `browser`: Playwright (only for `scripts/research_tiktok.py`; the normal CLI/lib flow does **not** need it).

## Install

```bash
uv pip install -e ".[dev]"              # development checkout
pip install tikstractormf               # library + CLI
pip install 'tikstractormf[browser]'    # optional Playwright research helper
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

## Options that actually matter

### Target and authentication

| Option | Description | Default |
|---|---|---|
| `target` | Username (`@user`) or a TikTok profile/post URL. | (required) |
| `--cookies`, `-c` | Netscape `cookies.txt` file. | — |
| `--cookies-from-browser` | Read cookies from a local browser DB: `brave`, `chrome`, or `firefox`. | — |
| `--impersonate` | TLS impersonation target via `curl_cffi` (TikTok blocks generic TLS). Empty value disables it. | `chrome` |

```bash
tikstractormf --cookies cookies.txt --dest ./dl @user
tikstractormf --cookies-from-browser brave --dest ./dl @user
tikstractormf --cookies cookies.txt --impersonate "" --dest ./dl @user
```

> Cookies are secrets. Don't commit them. Don't bake them into images. That's not "moving fast", that's asking for trouble.

### What to download

| Option | Description | Default |
|---|---|---|
| `--limit`, `-l` | Maximum number of posts to process. | all |
| `--include`, `-i` | Content types to include (repeatable): `posts`, `stories`, `profile`. | based on flags |
| `--exclude` | Content types to exclude: `posts`, `stories`, `profile`. | — |
| `--stories-only` | Download stories only. | off |
| `--photos-only` | Download photos only. | off |
| `--videos-only` | Download videos only. | off |
| `--audio-only` | Download audio only (implies `--with-audio`). | off |
| `--with-audio` | Include audio extracted from photo posts and stories. | off |
| `--profile-pic-only` | Download the profile picture only. | off |

```bash
tikstractormf --cookies cookies.txt --dest ./dl @user --limit 50
tikstractormf --cookies cookies.txt --dest ./dl @user --include posts --include profile
tikstractormf --cookies cookies.txt --dest ./dl @user --stories-only --with-audio
tikstractormf --cookies cookies.txt --dest ./dl @user --profile-pic-only
```

> When `--include` is passed, it takes precedence over `--stories-only` / `--profile-pic-only`.

### Output and naming

| Option | Description | Default |
|---|---|---|
| `--dest`, `-d` | Output directory. | `./dl` |
| `--get-urls` | Print media URLs instead of downloading (dry run). | off |
| `--filename-template` | Filename template. Variables: `{post_id}`, `{media_id}`, `{username}`, `{category}`, `{subcategory}`, `{extension}`, `{date:%Y-%m-%d}`, `{num:02d}`, `{version}`, `{file_id}`. | `post_id` naming |
| `--directory-template` | Directory template. Variables: `{username}`, `{user}`, `{category}`, `{subcategory}`, `{scrapmf_root}` (legacy `{scarpmf_root}` also works). | `--dest` |
| `--archive` | Keep a download ledger at `<dest>/.archive` keyed by `(post_id, index)` so reruns skip already recorded media. | off |
| `--overwrite` | Overwrite existing files. | off |
| `--no-adopt-existing` | Do not adopt files already on disk under an older name. | off |

```bash
tikstractormf --cookies cookies.txt --dest ./dl @user --get-urls
tikstractormf --cookies cookies.txt --dest ./dl @user --archive
tikstractormf --cookies cookies.txt --dest ./dl @user \
  --directory-template "{scrapmf_root}/{category}/{username}/{subcategory}" \
  --filename-template "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
```

### Limits, retries and safety

| Option | Description | Default |
|---|---|---|
| `--cooldown` | Wait between downloads (ms). | `1500` |
| `--batch-cooldown` | Extra wait after every 50 downloads (ms). | `180000` |
| `--rps` | Requests per second for API/listing. | `0.2` |
| `--concurrency` | Parallel post fetches. | `4` |
| `--download-concurrency` | Parallel downloads. | `1` |
| `--no-rate-limit` | Disable rate limits. Not recommended. | off |
| `--stop-on-restriction` | Fail closed on site restrictions; no retries/parallel bypass. | off |
| `--skip-on-403` | Skip media that returns 403 instead of retrying. | off |
| `--retry-failed` | Comma-separated media IDs to retry. | — |
| `--diagnostics-dir` | Directory to save 403 diagnostics. | — |
| `--verbose`, `-v` | Show progress messages. | off |

## Output contract (ScrapMF-friendly)

- **stdout**: one line per downloaded file or URL. Clean. Machine-readable.
- **stderr**: progress, warnings, and the final `summary — ...` line.
- **`--get-urls`**: dry run, prints URLs only (no downloads).
- **`--stop-on-restriction`**: restriction/challenge means stop hard, exit code 1.

## How NOT to use this (don't be that developer)

- **Don't drop the unique ID from filenames.** The default uses `post_id` for a reason. If your custom `--filename-template` removes `{post_id}` / `{media_id}` (for example `{username}.{extension}`), you are asking for collisions, overwrites, and chaos.
- **Don't expect `--archive` to save a bad naming scheme.** Archive dedupes by stable media identity, but your filename template still needs to make sense.
- **Don't use `--no-rate-limit` on big runs.** That's not "faster", that's how you get blocked.
- **Don't ignore `--stop-on-restriction` in unattended jobs.** If you need fail-closed behavior, turn it on.
- **Don't commit cookies.** Not in git, not in Docker images, not in logs. Secrets are secrets.
- **Don't confuse `--get-urls` with download mode.** It's a dry run. It prints URLs. It does not magically save files.

## Docker

One image. No nonsense.

- Image: `ghcr.io/extractorsmf/tikstractormf:latest` (Alpine, lightweight)
- Includes the normal Tikstractor flow (HTTP/curl_cffi/browser-cookie3). No Playwright/Chromium needed for normal scraping.

```bash
docker run --rm \
  -v "$PWD/cookies.txt:/cookies.txt:ro" \
  -v "$PWD/dl:/dl" \
  ghcr.io/extractorsmf/tikstractormf:latest \
  --cookies /cookies.txt --dest /dl @usuario
```

> In containers, mount a `cookies.txt` file. `--cookies-from-browser` usually won't work inside a container because your browser lives on the host.

## Development

```bash
uv run --extra dev pytest -q
uv run --extra dev ruff check .
uv run --extra dev mypy tikstractormf scripts
```

## License

GPL-3.0-only. Ship fast. Keep it efficient.

---

Created by **mfapplications** ([@sbtn_mf](https://www.instagram.com/sbtn_mf)).

## Support

If you find tikstractormf useful, you can support its development:

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/mfapplications)

- Ko-fi: https://ko-fi.com/mfapplications

Development isn't about why. It's about why not. Now go archive something.
