"""Push synced Notion pages to an AnythingLLM workspace.

Two entry points:

- `log_update(...)` — called by sync.py after each successful local
  write; appends a tab-separated record of the update to
  `updates/yyyy-mm-dd.txt`. This is a durable log: it persists even if
  AnythingLLM is down, so nothing is lost.

- `process_pending(latest_only=True)` — reads `updates/*.txt` (by
  default, only the **most recent** log file), reads the referenced
  local Markdown file, and pushes it to AnythingLLM. After processing,
  the log file is moved to `updates/processed/`. Run with
  `python anythingllm.py` for the latest file, or
  `python anythingllm.py --all` to sweep every queued day.

- `push(...)` — the low-level call used inline by sync.py when
  AnythingLLM is enabled. Best-effort: failures are logged but never
  abort the local file write.

AnythingLLM API used (text path — `textContent` in JSON, not multipart file):
1. POST /api/v1/document/raw-text                    — register text as a document
2. POST /api/v1/workspace/{slug}/update-embeddings   — chunk + embed
"""
import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

import httpx

load_dotenv()

UPDATES_DIR = os.environ.get("UPDATES_DIR", "updates")
PROCESSED_DIR = "processed"


def is_enabled():
    flag = os.environ.get("ANYTHINGLLM_ENABLED", "false").lower() in ("1", "true", "yes")
    has_key = bool(os.environ.get("ANYTHINGLLM_API_KEY", "").strip())
    return flag and has_key


def push(title, content, page_id_32):
    """Upload text content to the configured AnythingLLM workspace.

    Two-step flow:
    1. POST /api/v1/document/raw-text — register the text as a
       document (JSON body: name, textContent, contentType,
       workspaceSlug, metadata).
    2. POST /api/v1/workspace/{slug}/update-embeddings — trigger
       chunking + embedding for the returned document locations.

    Returns (ok: bool, message: str).
    """
    api_key = os.environ.get("ANYTHINGLLM_API_KEY", "").strip()
    if not api_key:
        return False, "ANYTHINGLLM_API_KEY not set"

    base = os.environ.get("ANYTHINGLLM_BASE_URL", "http://localhost:3001/api/v1").rstrip("/")
    workspace = os.environ.get("ANYTHINGLLM_WORKSPACE", "notion-sync")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    clean_title = re.sub(r'[\\/:*?"<>|]', "_", title)
    doc_name = f"{clean_title} {page_id_32}.md"

    # Step 1: upload the text as a document
    upload_url = f"{base}/document/raw-text"
    upload_payload = {
        "name": doc_name,
        "textContent": content,
        "contentType": "text/markdown",
        "workspaceSlug": workspace,
        "metadata": json.dumps({
            "title": title,
            "notion_page_id": page_id_32,
            "source": "notion-sync",
        }),
    }

    try:
        with httpx.Client(timeout=120) as client:
            resp = client.post(upload_url, headers=headers, json=upload_payload)
    except httpx.HTTPError as e:
        return False, f"upload HTTP error: {e}"

    if resp.status_code >= 400:
        snippet = (resp.text or "")[:200]
        return False, f"upload HTTP {resp.status_code}: {snippet}"

    # Parse the document locations AnythingLLM returned
    locations = []
    try:
        body = resp.json()
        # /raw-text typically returns {"document": {...}} or {"documents": [...]}
        docs = body.get("documents") or body.get("document")
        if isinstance(docs, dict):
            docs = [docs]
        locations = [d.get("location") for d in (docs or []) if d.get("location")]
    except (json.JSONDecodeError, AttributeError, TypeError):
        pass

    if not locations:
        return True, f"upload HTTP {resp.status_code} (no embeddable locations returned)"

    # Step 2: trigger chunking + embedding for those locations
    embed_url = f"{base}/workspace/{workspace}/update-embeddings"
    embed_body = {"adds": locations, "deletes": []}

    try:
        with httpx.Client(timeout=180) as client:
            resp2 = client.post(embed_url, headers=headers, json=embed_body)
    except httpx.HTTPError as e:
        return False, f"embed HTTP error: {e}"

    if resp2.status_code >= 400:
        snippet = (resp2.text or "")[:200]
        return False, f"embed HTTP {resp2.status_code}: {snippet}"

    return True, f"upload HTTP {resp.status_code} + embed HTTP {resp2.status_code}"


def log_update(title, local_path, page_id_32):
    """Append a record of one updated page to `updates/yyyy-mm-dd.txt`.

    Always runs (regardless of `is_enabled()`) so that updates are
    preserved even if AnythingLLM is not configured or is down.
    """
    today = datetime.date.today().isoformat()
    updates_path = Path(UPDATES_DIR)
    updates_path.mkdir(parents=True, exist_ok=True)
    log_file = updates_path / f"{today}.txt"

    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    line = f"{timestamp}\t{page_id_32}\t{title}\t{local_path}\n"
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(line)
    return log_file


def _parse_log_line(line):
    parts = line.split("\t")
    if len(parts) != 4:
        return None
    _, page_id_32, title, local_path = parts
    return page_id_32, title.strip(), local_path.strip()


def process_pending(latest_only=True):
    """Push queued updates to AnythingLLM.

    With `latest_only=True` (default), only the most recent log file
    is processed (file name is `yyyy-mm-dd.txt`, so the highest name
    wins lexicographically). With `latest_only=False`, every
    `updates/*.txt` is processed in chronological order.

    A log file is moved to `updates/processed/` **only when every
    entry in it succeeded**. If any entry failed (HTTP error, missing
    local file, malformed line), the file stays in `updates/` and is
    retried on the next run.

    Returns (pushed: int, failed: int) — totals across all processed
    log files.
    """
    updates_path = Path(UPDATES_DIR)
    if not updates_path.exists():
        print(f"Updates directory {updates_path!r} does not exist; nothing to do.")
        return 0, 0

    processed_path = updates_path / PROCESSED_DIR
    processed_path.mkdir(exist_ok=True)

    all_logs = sorted(updates_path.glob("*.txt"))
    if not all_logs:
        print(f"No update log files in {updates_path!r}; nothing to do.")
        return 0, 0

    log_files = [all_logs[-1]] if latest_only else all_logs
    scope = "latest log file" if latest_only else f"{len(log_files)} log file(s)"
    print(f"Processing {scope}: {[p.name for p in log_files]}")

    pushed_total, failed_total = 0, 0
    for log_file in log_files:
        pushed, failed = 0, 0
        for line in log_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parsed = _parse_log_line(line)
            if parsed is None:
                print(f"  ! Skipping malformed log line in {log_file.name}: {line!r}")
                failed += 1
                continue
            page_id_32, title, local_path = parsed
            try:
                content = Path(local_path).read_text(encoding="utf-8")
            except OSError as e:
                print(f"  ! Cannot read {local_path}: {e}")
                failed += 1
                continue
            ok, msg = push(title, content, page_id_32)
            status = "OK" if ok else f"FAIL: {msg}"
            print(f"  [{log_file.name}] {title} ({page_id_32[:8]}…) → {status}")
            if ok:
                pushed += 1
            else:
                failed += 1
        if failed == 0:
            log_file.rename(processed_path / log_file.name)
            print(f"  → Moved {log_file.name} to {processed_path}/ (all {pushed} entries succeeded)")
        else:
            print(f"  → Kept {log_file.name} in {updates_path}/ ({failed} failure(s); will retry on next run)")
        pushed_total += pushed
        failed_total += failed
    return pushed_total, failed_total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Push pending Notion updates to AnythingLLM",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process every queued log file under updates/ (default: only the most recent)",
    )
    args = parser.parse_args()

    if not is_enabled():
        print("AnythingLLM is not enabled — set ANYTHINGLLM_ENABLED=true "
              "and ANYTHINGLLM_API_KEY in .env first.", file=sys.stderr)
        sys.exit(1)
    pushed, failed = process_pending(latest_only=not args.all)
    print(f"\nDone. Pushed {pushed} update(s), {failed} failure(s).")
    sys.exit(0 if failed == 0 else 1)
