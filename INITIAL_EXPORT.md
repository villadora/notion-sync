# Initial Notion Export

This is **Step 0** that must be completed before the first run of `sync.py`.
The sync script only handles *incremental* updates — it assumes you already
have a full export of your Notion workspace sitting on disk.

Follow the four steps below to produce that initial `notion_kb` directory.

> Tip: do this in a desktop browser (Chrome / Edge / Safari). The Notion
> desktop app occasionally caches stale permission state and the export
> panel can misbehave.

## 1. Trigger a full export from the Notion web app

1. Open Notion in the browser and click **Settings & members** at the top of
   the left sidebar.
2. In the settings dialog, switch to **Settings** (the workspace-level tab,
   *not* "My settings").
3. Scroll the right pane down to the **Export content** section and click
   **Export all content**.
4. In the export dialog, set the options **exactly** as follows:
   - **Export format** → `Markdown & CSV`
     - Do **not** pick HTML or PDF — the sync script reads `.md` files and
       needs the source text to do diffs and overwrites.
   - **Include content** → `Everything`
     - Pulls down embedded images, database attachments and other binary
       assets alongside the Markdown.
   - **Create folders for subpages** → `ON`
     - Preserves the tree structure of your workspace, which is what your
       local RAG (AnythingLLM / Obsidian) will rely on for context.
5. Click the blue **Export** button.

## 2. Wait for Notion to package the export

Notion builds the archive asynchronously on its servers. Depending on the
size of your workspace (large hi-res diagrams, PDFs, lots of LaTeX), this
can take anywhere from a few minutes to ~30 minutes. You can close the
settings dialog and keep working in the meantime.

When the archive is ready:

- You will get an email at your account address with a download link, and
- your browser (if still on the Notion tab) will usually pop a `.zip`
  download prompt automatically.

The file looks like `Export-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx.zip`.

## 3. Create the local knowledge-base directory and unzip into it

Pick a fixed location on disk whose path contains **no CJK characters**
and create a folder named `notion_kb`:

- macOS example: `/Users/your-username/Documents/notion_kb`
- Windows example: `D:\notion_kb`

Extract `Export-…zip` **directly into the root of `notion_kb`**, not into
a nested sub-folder. The resulting tree should look like:

```
notion_kb/
├── ROOT_PAGE 00000000000000000000000000000000.md
├── ROOT_PAGE/
│   ├── Some Note aabbccddeeff00112233445566778899.md
│   └── Some Note aabbccddeeff00112233445566778899/
│       └── assets/
│           └── figure-1.png
└── ...
```

## 4. Verify the export looks right

Open the folder and check that:

- **Every Markdown file ends with a 32-char hex ID** separated from the
  title by a single space, e.g.
  `ROOT_PAGE 00000000000000000000000000000000.md`.
  That suffix *is* the page's Notion ID — `sync.py` keys the local index
  off it, so the format must match exactly.
- **Images and attachments** are present, either in a sibling folder with
  the same name as the page, or under an `assets/` directory, and are
  referenced from the Markdown with relative paths like
  `![image](assets/figure-1.png)`.

If both checks pass, set `LOCAL_KB_DIR` in `.env` to the absolute path of
this `notion_kb` folder and proceed with the regular
[`README.md`](../README.md) quick-start.
