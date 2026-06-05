# notion-sync

Incremental sync for a Notion workspace. Once a day it hits Notion's
`/v1/search` endpoint, asks for every page sorted by `last_edited_time`
descending, and re-fetches only the ones that changed in the last N
hours — overwriting the matching Markdown file in place. Brand-new pages
are dropped into the same folder, named with their Notion title and
32-char page ID.

> Use case: you've already done a one-shot full export of your Notion
> workspace (a `notion_kb` directory full of `Title 32charID.md` files).
> This script keeps that mirror fresh so your local RAG (AnythingLLM,
> Obsidian + Smart Connections, …) can pick up changes via its file
> watcher and re-embed only the diff.

## Features

- **Flat scan via `/v1/search`** — no tree recursion. The Notion search
  endpoint returns all pages the integration can see, sorted by
  `last_edited_time`, so we can early-stop as soon as we cross the
  time threshold. Scales O(changes) instead of O(workspace size).
- **Incremental**: diffs on `last_edited_time`, only downloads/writes the
  pages that actually changed.
- **In-place overwrite**: keeps original paths and filenames, so local
  RAG watchers (Obsidian, Smart Connections, AnythingLLM) detect the
  change and rebuild vectors for the affected files.
- **New-page fallback**: pages that don't exist locally yet are pulled
  and written to the KB root.
- **Tunable time window**: `CHECK_PAST_HOURS` controls how far back to
  look. Set it high (e.g. `72` or `168`) on the first run, then `24`
  for daily runs.
- **Config via `.env`**: keeps tokens and paths out of source.

## Step 0 — Initial Notion export (one-time setup)

The sync script is *incremental only*. Before the first run you need a
full Notion export sitting on disk as a `notion_kb/` directory.

Follow **[`INITIAL_EXPORT.md`](./INITIAL_EXPORT.md)** for the four-step
browser walkthrough: trigger a `Markdown & CSV` export from Notion
web, wait for the email link, unzip into `notion_kb/`, and verify the
`<title> <32charID>.md` naming convention.

Once that's done, come back here for the rest of the setup.

## Repository layout

```
notion-sync/
├── init.sh              # one-shot bootstrap: venv, deps, .env
├── add_crontab.sh       # install the scheduled-sync cron entry
├── sync.py              # the incremental sync script
├── requirements.txt     # Python dependencies
├── INITIAL_EXPORT.md    # Step 0 — full Notion export walkthrough
├── .env.example         # sample env vars
├── .gitignore
├── .env                 # your real config (never committed)
└── .venv/               # Python virtual environment
```

## Prerequisites

- macOS / Linux
- Python 3.8+
- A Notion **Internal Integration** (you'll get a `secret_xxx` token)
- That Integration must be granted access to your root page and its
  subpages. In Notion: open the page → `…` → `Connections` → add it.

## Quick start

```bash
# 1. Enter the project directory
cd notion-sync

# 2. Bootstrap: creates .venv/, installs deps, then interactively writes .env
./init.sh

# 3. Activate the venv and run a sync
source .venv/bin/activate
./sync.py           # or: python sync.py
```

`sync.py` has a `#!/usr/bin/env python3` shebang and is made executable
by `init.sh`, so `./sync.py` works directly. `python sync.py` works
too.

On the first run, consider raising `CHECK_PAST_HOURS` to `72` or `168` so
every recent edit gets pulled in; drop it back to `24` afterwards for
daily runs.

`init.sh` will interactively prompt for each variable. Defaults are
sourced from the existing `.env` (if any) or from `.env.example`, with
these fallbacks: `LOCAL_KB_DIR=$HOME/Documents/notion_kb`,
`CHECK_PAST_HOURS=24`, `SEARCH_PAGE_SIZE=100`,
`INCLUDE_DATABASE_ROWS=false`. A leading `~` in `LOCAL_KB_DIR` is
expanded to your home directory.

## Configuration (`.env`)

| Variable | Required | Description |
| --- | --- | --- |
| `NOTION_TOKEN` | yes | Notion integration token (`secret_xxx…`) |
| `LOCAL_KB_DIR` | yes | Absolute path to the `notion_kb` directory from Step 0. |
| `CHECK_PAST_HOURS` | no | Look-back window in hours. Default `24`. |
| `SEARCH_PAGE_SIZE` | no | Pages per `/v1/search` request. Max 100. Default `100`. |
| `INCLUDE_DATABASE_ROWS` | no | Also sync pages whose parent is a database row. Default `false`. |

> Scope: `/v1/search` returns **every page the integration can see**,
> not only the ones under a specific root. To stay scoped, grant the
> integration access to just the pages you want mirrored. `ROOT_PAGE_ID`
> from the previous version is no longer used.

## How it works

1. **Build a local index.** Walk `LOCAL_KB_DIR` and pull the 32-char hex
   ID off the end of every `*.md` filename using
   ` ([a-f0-9]{32})\.md$`. Result: `{32charID: absolute_path}`.
2. **Scan via `/v1/search`.** Call
   `notion.search(filter=object=page, sort=last_edited_time desc,
   page_size=100)` and page through the results. As soon as we see a
   page with `last_edited_time < now - CHECK_PAST_HOURS`, we stop — the
   results are pre-sorted, so the rest of the workspace is guaranteed
   older. No tree walk, no per-page `pages.retrieve`.
3. **Fetch + write.** For every page in the (already short) result list,
   pull all of the page's blocks via `blocks.children.list`, convert
   to Markdown in-process, and overwrite (or create) the matching file.

> Note: the official `notion-client` SDK doesn't expose a "give me this
> page as Markdown" endpoint, so `sync.py` paginates
> `blocks.children.list` and runs the blocks through a built-in
> `blocks_to_markdown` converter. Common block types are covered
> (paragraphs, headings, bulleted/numbered lists, to-dos, quotes, code,
> dividers, basic rich-text annotations). Tables, database rows and a
> few other complex block types are skipped — extend the converter if
> you need them.

## Scheduled runs (macOS / Linux)

Run the bundled installer from the project root — it reads `.env` for
context, asks for confirmation, and adds the cron entry:

```bash
./add_crontab.sh
```

Default schedule is `0 3 * * *` (03:00 daily). You'll be prompted to
accept it or enter a different `min hour dom mon dow` expression. The
script:

- auto-detects `.venv/bin/python` (falls back to system `python3`),
- tags its crontab line with a `# notion-sync` marker so re-running the
  installer replaces the old entry instead of duplicating it,
- appends output to `./sync.log`.

Verify with `crontab -l`; remove with `crontab -r` (nuclear) or by
re-running `./add_crontab.sh` and choosing **N**.

On Windows, use **Task Scheduler** pointing at `sync.py` with the
project root as the working directory.

## Troubleshooting

- **`unauthorized` / 404 from Notion** — wrong `NOTION_TOKEN`, or the
  Integration hasn't been added to the target page. Re-share the page
  in Notion's `Connections` menu.
- **Empty local index / "0 historical files"** — file naming must match
  `<title> <32charID>.md` (one space between title and ID), identical
  to Notion's official export. See Step 0.
- **Some blocks are missing in the output** — `blocks_to_markdown`
  intentionally skips tables, databases and other complex block types.
  Extend the converter to add them.
- **Timezone weirdness** — `last_edited_time` is UTC. The script keeps
  everything timezone-aware internally; the terminal printout is
  converted to your local zone via `astimezone()`.
