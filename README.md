# notion-sync

Incremental sync from a Notion workspace to a local Markdown mirror,
with optional push to a local RAG (AnythingLLM) for chunking and
embedding. One script, one command, scheduled daily via cron.

## Features

- **Auto-sync from Notion** — polls your workspace for pages edited
  in the last N hours and overwrites the matching `.md` files in
  place. New pages appear in your KB with no extra work.
- **Image localization** — every remote image inside a page (including
  Notion's expiring ~1h S3 URLs) is downloaded once into
  `LOCAL_KB_DIR/assets/` and rewritten as a local `assets/...` path,
  so the markdown stays valid offline forever. Dedup is by URL hash.
- **Push to local RAG (AnythingLLM)** — optionally hands each freshly
  written page off to AnythingLLM's `/document/raw-text` + update-
  embeddings endpoints for chunking and embedding, so your RAG index
  stays in sync with Notion.
- **Durable update log** — every page written is recorded in
  `updates/yyyy-mm-dd.txt`. If AnythingLLM is down (or disabled), the
  log doubles as a retry queue: `python anythingllm.py` replays it.
- **One-command setup** — `./init.sh` creates the venv, installs
  dependencies, and interactively prompts for the Notion token, the
  local KB path, the look-back window, **and** (if you say yes) the
  AnythingLLM API key + workspace.
- **Tunable time window** — `CHECK_PAST_HOURS` controls how far back to
  look. Set it high (e.g. `72` or `168`) on the first run, then `24`
  for daily runs.
- **In-place overwrite** — keeps original paths and filenames, so local
  RAG watchers (Obsidian, Smart Connections, AnythingLLM) detect the
  change and rebuild vectors for the affected files.
- **Config via `.env`** — keeps tokens and paths out of source.

## 🚀 One command sets up everything

```bash
./init.sh
```

That single script bootstraps the Notion sync **and** the AnythingLLM
incremental push in one go — venv, dependencies, and interactive
prompts for the Notion token, the local KB path, the look-back
window, and (if you say yes) the AnythingLLM API key + workspace.
Press Enter at every prompt to accept the defaults, fill in only
what you need, and you're done.

## Repository layout

```
notion-sync/
├── init.sh              # one-command bootstrap: venv, deps, .env, AnythingLLM prompts
├── add_crontab.sh       # install the scheduled-sync cron entry
├── sync.py              # the incremental sync script
├── anythingllm.py       # AnythingLLM push + retry-queue replayer
├── requirements.txt     # Python dependencies
├── INITIAL_EXPORT.md    # Step 0 — full Notion export walkthrough
├── LICENSE              # MIT
├── .env.example         # sample env vars
├── .gitignore
├── .env                 # your real config (never committed)
└── .venv/               # Python virtual environment
```

## Prerequisites

- macOS / Linux
- Python 3.8+
- A Notion **Internal Integration** (you'll get a `secret_xxx` token)
- That Integration must be granted access to your pages. In Notion:
  open the page → `…` → `Connections` → add it.

## Step 0 — Initial Notion export (one-time)

The sync script is *incremental only*. Before the first run you need a
full Notion export sitting on disk as a `notion_kb/` directory.

Follow **[`INITIAL_EXPORT.md`](./INITIAL_EXPORT.md)** for the four-step
browser walkthrough: trigger a `Markdown & CSV` export from Notion
web, wait for the email link, unzip into `notion_kb/`, and verify the
`<title> <32charID>.md` naming convention.

## Quick start

```bash
# 1. Enter the project directory
cd notion-sync

# 2. Bootstrap everything (Notion sync + optional AnythingLLM push)
./init.sh

# 3. Activate the venv and run a sync
source .venv/bin/activate
./sync.py           # or: python sync.py
```

`sync.py` has a `#!/usr/bin/env python3` shebang and is made
executable by `init.sh`, so `./sync.py` works directly. `python
sync.py` works too.

On the first run, consider raising `CHECK_PAST_HOURS` to `72` or
`168` so every recent edit gets pulled in; drop it back to `24`
afterwards for daily runs.

`init.sh` will interactively prompt for each variable. Defaults are
sourced from the existing `.env` (if any) or from `.env.example`,
with these fallbacks: `LOCAL_KB_DIR=$HOME/Documents/notion_kb`,
`CHECK_PAST_HOURS=24`, `SEARCH_PAGE_SIZE=100`,
`INCLUDE_DATABASE_ROWS=false`. A leading `~` in `LOCAL_KB_DIR` is
expanded to your home directory. Say **y** to the "Enable AnythingLLM
incremental sync?" prompt and provide your `sk-…` API key to wire up
the RAG push in the same step.

## Configuration (`.env`)

| Variable | Required | Description |
| --- | --- | --- |
| `NOTION_TOKEN` | yes | Notion integration token (`secret_xxx…`). |
| `LOCAL_KB_DIR` | yes | Absolute path to the `notion_kb` directory from Step 0. |
| `CHECK_PAST_HOURS` | no | Look-back window in hours. Default `24`. |
| `SEARCH_PAGE_SIZE` | no | Pages per `/v1/search` request. Max 100. Default `100`. |
| `INCLUDE_DATABASE_ROWS` | no | Also sync pages whose parent is a database row. Default `false`. |
| `LOCALIZE_IMAGES` | no | `true` to download remote images into `IMAGES_DIR/` and rewrite the markdown. Default `true`. |
| `IMAGES_DIR` | no | Subdirectory of `LOCAL_KB_DIR` for downloaded images. Default `assets`. |
| `ANYTHINGLLM_ENABLED` | no | `true` to push each updated page to AnythingLLM. Default `false`. |
| `ANYTHINGLLM_BASE_URL` | no | AnythingLLM API base. Default `http://localhost:3001/api/v1`. |
| `ANYTHINGLLM_API_KEY` | no | `sk-…` key from AnythingLLM's Developer API panel. Required when enabled. |
| `ANYTHINGLLM_WORKSPACE` | no | Target workspace slug. Default `notion-sync`. |
| `UPDATES_DIR` | no | Directory for the daily `yyyy-mm-dd.txt` update log. Default `updates`. |

> The Notion `/v1/search` endpoint returns **every page the
> integration can see**, not only the ones under a specific root. To
> stay scoped, grant the integration access to just the pages you
> want mirrored.

## Image localization (default on)

Notion image blocks (and any `![label](https://...)` link inside a
page) point at **signed S3 URLs that expire in about an hour**, so
copying the markdown as-is means the images go dead before your RAG
agent ever reads them. `sync.py` solves this by downloading each
remote image once into `LOCAL_KB_DIR/<IMAGES_DIR>/` and rewriting the
markdown to use a local relative path like `assets/img_<hash>.png`.

- Filenames are `img_<md5(url)[:16]><ext>` where `<ext>` is derived
  from the URL path or the response `Content-Type` (`.png`, `.jpg`,
  `.gif`, `.webp`, `.bmp`, `.svg`, `.tiff`, else `.bin`).
- Dedup is by URL hash: if `img_<hash>.<ext>` already exists on disk
  the download is skipped and only the URL is rewritten — safe to run
  on every sync.
- Set `LOCALIZE_IMAGES=false` to keep the original remote URLs
  (useful if your RAG can resolve them or if you want to avoid
  bandwidth).

## AnythingLLM push (optional)

`sync.py` can hand each freshly-written page off to a local AnythingLLM
instance for chunking and embedding. Setup:

1. In AnythingLLM, open the bottom-left **Settings** → **Tools** →
   **Developer API** → **Generate API Key** (it starts with `sk-`).
2. Create (or pick) the target workspace in AnythingLLM and note its
   **slug** (the URL-safe identifier, e.g. `notion-sync`).
3. In `.env`, set:

   ```
   ANYTHINGLLM_ENABLED=true
   ANYTHINGLLM_API_KEY=sk-xxxxxxxxxxxxxxxxxxxx
   ANYTHINGLLM_WORKSPACE=notion-sync
   ```

   `ANYTHINGLLM_BASE_URL` defaults to `http://localhost:3001/api/v1`
   for a local AnythingLLM install; override it if you run the
   Docker image on a different host/port.

4. Run `./sync.py` as usual. For every page that gets written to
   `LOCAL_KB_DIR`, `anythingllm.push()` makes two follow-up calls:

   - `POST /api/v1/document/raw-text` with a JSON body
     `{name, textContent, contentType: "text/markdown",
     workspaceSlug, metadata}`. This is the right endpoint for
     raw-text/Markdown input; `/api/v1/document/upload` is for
     multipart file uploads and will 404. AnythingLLM responds
     with the document's storage `location`.
   - `POST /api/v1/workspace/{slug}/update-embeddings` with that
     `location` to trigger chunking and embedding.

   The combined result is logged:

   ```
    ->  【Some Note】 (...) 已更新
       -> AnythingLLM upload HTTP 200 + embed HTTP 200
   ```

   Failures are reported but never abort the local file write, so the
   mirror stays consistent even if AnythingLLM is briefly down.

### Replaying the update queue

Every page write is also recorded in `updates/yyyy-mm-dd.txt` (one
file per day, tab-separated `time \t page_id \t title \t local_path`).
This log is the retry queue. If AnythingLLM was down during a sync,
or you want to re-push after a workspace reset, run:

```bash
python anythingllm.py        # process only the latest yyyy-mm-dd.txt
python anythingllm.py --all  # sweep every queued log file
```

By default only the **most recent** log file is processed (the file
name is `yyyy-mm-dd.txt`, so the highest name wins). Pass `--all` to
sweep every queued day. For each entry, `anythingllm.py` reads the
referenced local Markdown file, pushes it to AnythingLLM, and on
success moves the log file to `updates/processed/`. To retry a
failed batch, move the file back to `updates/` and re-run.

## Scheduled runs (macOS / Linux)

```bash
./add_crontab.sh
```

Installs a cron entry that runs `./sync.py` on the schedule you
confirm. Default is `0 3 * * *` (03:00 daily); the script prompts
for a different `min hour dom mon dow` if you want one. The
crontab line is tagged with a `# notion-sync` marker so re-running
the installer replaces the old entry instead of duplicating it.
Output is appended to `./sync.log`.

To also replay any pending AnythingLLM pushes daily, add a second
line via `crontab -e`:

```cron
0 4 * * * cd /path/to/notion-sync && .venv/bin/python anythingllm.py >> anythingllm.log 2>&1
```

Verify with `crontab -l`; remove with `crontab -r` (nuclear) or by
re-running `./add_crontab.sh` and choosing **N**.

On Windows, use **Task Scheduler** pointing at `sync.py` with the
project root as the working directory.

## Testing

The `tests/` directory has full coverage for `sync.py` and
`anythingllm.py`. All Notion and HTTP calls are mocked — the suite
runs offline in well under a second.

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/ -v
```

Add new tests in `tests/test_sync.py` or `tests/test_anythingllm.py`
following the existing class-based pattern; shared fixtures live in
`tests/conftest.py`.

## Troubleshooting

- **`unauthorized` / 404 from Notion** — wrong `NOTION_TOKEN`, or
  the Integration hasn't been added to the target page. Re-share
  the page in Notion's `Connections` menu.
- **Empty local index / "0 historical files"** — file naming must
  match `<title> <32charID>.md` (one space between title and ID),
  identical to Notion's official export. See Step 0.
- **AnythingLLM push fails** — the local file is still written; the
  page is also recorded in `updates/yyyy-mm-dd.txt`. Fix AnythingLLM
  (or its API key), then run `python anythingllm.py` to replay.
- **Some blocks are missing in the output** — complex block types
  (tables, databases) are skipped. Re-author the page in Notion
  using supported block types if you need them in the mirror.

## License

MIT — see [`LICENSE`](./LICENSE).
