#!/usr/bin/env python3
import argparse
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv
from notion_client import Client

import anythingllm

load_dotenv()

NOTION_TOKEN = os.environ.get("NOTION_TOKEN", "your_secret_token_here")
LOCAL_KB_DIR = os.environ.get("LOCAL_KB_DIR", "/Users/your-username/Documents/notion_kb")
SEARCH_PAGE_SIZE = int(os.environ.get("SEARCH_PAGE_SIZE", "100"))
INCLUDE_DATABASE_ROWS = os.environ.get("INCLUDE_DATABASE_ROWS", "false").lower() in ("1", "true", "yes")
LOCALIZE_IMAGES = os.environ.get("LOCALIZE_IMAGES", "true").lower() in ("1", "true", "yes")
IMAGES_DIR_NAME = os.environ.get("IMAGES_DIR", "assets")

notion = Client(auth=NOTION_TOKEN)


def build_local_id_map():
    id_to_path_map = {}
    notion_id_pattern = re.compile(r" ([a-f0-9]{32})\.md$")
    print("Scanning local directory to build index...")
    for root, _, files in os.walk(LOCAL_KB_DIR):
        for file in files:
            if not file.endswith(".md"):
                continue
            match = notion_id_pattern.search(file)
            if match:
                id_to_path_map[match.group(1)] = os.path.join(root, file)
    print(f"Local index built: {len(id_to_path_map)} historical Markdown file(s) found.")
    return id_to_path_map


def extract_title(page):
    properties = page.get("properties") or {}
    for key in ("title", "Name", "name"):
        if key in properties:
            title_list = (properties[key] or {}).get("title") or []
            if title_list:
                return title_list[0].get("plain_text", "Untitled")
    return "Untitled"


def iter_recently_edited_pages(time_threshold):
    """Yield pages edited at-or-after time_threshold, newest first.

    Uses POST /v1/search with sort=last_edited_time desc. Results are
    sorted server-side, so we can stop paging as soon as we see a page
    older than the threshold — no recursive tree walk needed.
    """
    threshold_iso = time_threshold.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    cursor = None
    page_size = min(max(SEARCH_PAGE_SIZE, 1), 100)
    while True:
        params = {
            "filter": {"property": "object", "value": "page"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
            "page_size": page_size,
        }
        if cursor:
            params["start_cursor"] = cursor
        res = notion.search(**params)
        for page in res.get("results", []):
            if not INCLUDE_DATABASE_ROWS and (page.get("parent") or {}).get("type") == "database_id":
                continue
            if page.get("last_edited_time", "") < threshold_iso:
                return
            yield page
        if not res.get("has_more"):
            return
        cursor = res.get("next_cursor")


def rich_text_to_markdown(rich_text):
    parts = []
    for rt in rich_text:
        text = rt.get("plain_text", "")
        annotations = rt.get("annotations") or {}
        if annotations.get("code"):
            text = f"`{text}`"
        elif annotations.get("bold"):
            text = f"**{text}**"
        elif annotations.get("italic"):
            text = f"*{text}*"
        elif annotations.get("strikethrough"):
            text = f"~~{text}~~"
        if rt.get("href"):
            text = f"[{text}]({rt['href']})"
        parts.append(text)
    return "".join(parts)


def blocks_to_markdown(blocks):
    lines = []
    for block in blocks:
        btype = block.get("type")
        if btype == "paragraph":
            text = rich_text_to_markdown(block["paragraph"].get("rich_text", []))
            lines.append(text)
            lines.append("")
        elif btype == "heading_1":
            text = rich_text_to_markdown(block["heading_1"].get("rich_text", []))
            lines.append(f"# {text}")
            lines.append("")
        elif btype == "heading_2":
            text = rich_text_to_markdown(block["heading_2"].get("rich_text", []))
            lines.append(f"## {text}")
            lines.append("")
        elif btype == "heading_3":
            text = rich_text_to_markdown(block["heading_3"].get("rich_text", []))
            lines.append(f"### {text}")
            lines.append("")
        elif btype == "bulleted_list_item":
            text = rich_text_to_markdown(block["bulleted_list_item"].get("rich_text", []))
            lines.append(f"- {text}")
        elif btype == "numbered_list_item":
            text = rich_text_to_markdown(block["numbered_list_item"].get("rich_text", []))
            lines.append(f"1. {text}")
        elif btype == "to_do":
            text = rich_text_to_markdown(block["to_do"].get("rich_text", []))
            checked = "x" if block["to_do"].get("checked") else " "
            lines.append(f"- [{checked}] {text}")
        elif btype == "quote":
            text = rich_text_to_markdown(block["quote"].get("rich_text", []))
            lines.append(f"> {text}")
            lines.append("")
        elif btype == "code":
            text = rich_text_to_markdown(block["code"].get("rich_text", []))
            lang = block["code"].get("language") or ""
            lines.append(f"```{lang}")
            lines.append(text)
            lines.append("```")
            lines.append("")
        elif btype == "divider":
            lines.append("---")
            lines.append("")
        elif btype == "image":
            img = block.get("image") or {}
            source = img.get("file") or img.get("external") or {}
            url = source.get("url", "")
            caption = rich_text_to_markdown(img.get("caption") or [])
            if url:
                lines.append(f"![{caption}]({url})")
                lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def get_page_markdown(page_id):
    blocks = []
    cursor = None
    while True:
        params = {"block_id": page_id, "page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        res = notion.blocks.children.list(**params)
        blocks.extend(res.get("results", []))
        if not res.get("has_more"):
            break
        cursor = res.get("next_cursor")
    return blocks_to_markdown(blocks)


IMG_MD_PATTERN = re.compile(r'!\[([^\]]*)\]\((https?://[^\s\)]+)\)')
_EXT_BY_CONTENT_TYPE = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "image/tiff": ".tiff",
}
_KNOWN_EXTS = set(_EXT_BY_CONTENT_TYPE.values()) | {".jpeg", ".heic"}


def _detect_image_ext(url, content_type):
    """Pick a file extension from the URL path or response Content-Type."""
    path = urlparse(url).path
    last = path.rsplit("/", 1)[-1]
    if "." in last:
        ext = "." + last.rsplit(".", 1)[-1].lower()
        if ext in _KNOWN_EXTS:
            return ext
    if content_type:
        return _EXT_BY_CONTENT_TYPE.get(content_type.split(";")[0].strip().lower(), ".bin")
    return ".bin"


def localize_markdown_images(md_content, page_id_32):
    """Download remote images in `md_content` to `<LOCAL_KB_DIR>/<IMAGES_DIR_NAME>/`
    and rewrite their URLs in the Markdown to local relative paths.

    Notion's S3 image URLs expire in ~1h, so the local copy is the durable
    form for any RAG / agent that reads the file later. Dedup is by URL hash
    — if `img_<hash>.<ext>` already exists on disk the URL is rewritten but
    the download is skipped.

    Returns (new_md_content, downloaded_count).
    """
    if not LOCALIZE_IMAGES:
        return md_content, 0

    matches = IMG_MD_PATTERN.findall(md_content)
    if not matches:
        return md_content, 0

    images_dir = Path(LOCAL_KB_DIR) / IMAGES_DIR_NAME
    images_dir.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for _, remote_url in matches:
            url_hash = hashlib.md5(remote_url.encode()).hexdigest()[:16]
            existing = next(iter(images_dir.glob(f"img_{url_hash}.*")), None)
            if existing is not None:
                md_content = md_content.replace(remote_url, f"{IMAGES_DIR_NAME}/{existing.name}")
                continue
            try:
                resp = client.get(remote_url)
            except httpx.HTTPError as e:
                print(f"   -> image fetch error ({url_hash[:8]}): {e}")
                continue
            if resp.status_code >= 400:
                print(f"   -> image HTTP {resp.status_code} ({url_hash[:8]})")
                continue
            ext = _detect_image_ext(remote_url, resp.headers.get("content-type"))
            final_name = f"img_{url_hash}{ext}"
            final_path = images_dir / final_name
            with open(final_path, "wb") as f:
                f.write(resp.content)
            md_content = md_content.replace(remote_url, f"{IMAGES_DIR_NAME}/{final_name}")
            downloaded += 1

    return md_content, downloaded


def _resolve_past_window():
    """Resolve the lookback window for sync, in priority order:
    CLI --hours / --days > env CHECK_PAST_HOURS / CHECK_PAST_DAYS > 24h default.
    If both hours and days resolve to a positive value, days wins.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--hours", type=int, default=None,
                        help="Look back this many hours")
    parser.add_argument("--days", type=int, default=None,
                        help="Look back this many days")
    args, _ = parser.parse_known_args()

    days = args.days if args.days is not None else int(os.environ.get("CHECK_PAST_DAYS", "0"))
    hours = args.hours if args.hours is not None else int(os.environ.get("CHECK_PAST_HOURS", "0"))

    if days > 0:
        return timedelta(days=days)
    if hours > 0:
        return timedelta(hours=hours)
    return timedelta(hours=24)


def incremental_sync():
    local_files_map = build_local_id_map()
    past_window = _resolve_past_window()
    time_threshold = datetime.now(timezone.utc) - past_window
    print(f"Starting cloud diff, looking for pages modified in the last {past_window} "
          f"(since {time_threshold.strftime('%Y-%m-%d %H:%M:%S')})...")

    updated_count = 0
    skipped_count = 0
    for page in iter_recently_edited_pages(time_threshold):
        page_id_raw = page["id"]
        page_id_32 = page_id_raw.replace("-", "")
        title = extract_title(page)
        last_edited_str = page["last_edited_time"]
        last_edited_time = datetime.fromisoformat(last_edited_str.replace("Z", "+00:00"))

        if page_id_32 in local_files_map:
            target_file_path = local_files_map[page_id_32]
        else:
            clean_title = re.sub(r'[\\/:*?"<>|]', "_", title)
            target_file_path = os.path.join(LOCAL_KB_DIR, f"{clean_title} {page_id_32}.md")

        try:
            md_content = get_page_markdown(page_id_raw)
            md_content, img_count = localize_markdown_images(md_content, page_id_32)
            with open(target_file_path, "w", encoding="utf-8") as f:
                f.write(md_content)
            print(f" ->  [{title}] (updated: {last_edited_time.astimezone().strftime('%m-%d %H:%M')})")
            if img_count:
                print(f"   -> localized {img_count} image(s) to {IMAGES_DIR_NAME}/")
            updated_count += 1

            if anythingllm.is_enabled():
                anythingllm.log_update(title, str(target_file_path), page_id_32)
                ok, msg = anythingllm.push(title, md_content, page_id_32)
                prefix = "   -> AnythingLLM" if ok else "   -> AnythingLLM push failed:"
                print(f"{prefix} {msg}")
        except Exception as e:
            print(f" ->  Failed to fetch Markdown for [{title}]: {e}")
            skipped_count += 1

    print(f"Sync finished. Updated {updated_count} page(s), {skipped_count} failure(s).")


if __name__ == "__main__":
    incremental_sync()
