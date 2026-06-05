#!/usr/bin/env python3
import os
import re
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from notion_client import Client

load_dotenv()

NOTION_TOKEN = os.environ.get("NOTION_TOKEN", "your_secret_token_here")
LOCAL_KB_DIR = os.environ.get("LOCAL_KB_DIR", "/Users/your-username/Documents/notion_kb")
CHECK_PAST_HOURS = int(os.environ.get("CHECK_PAST_HOURS", "24"))
SEARCH_PAGE_SIZE = int(os.environ.get("SEARCH_PAGE_SIZE", "100"))
INCLUDE_DATABASE_ROWS = os.environ.get("INCLUDE_DATABASE_ROWS", "false").lower() in ("1", "true", "yes")

notion = Client(auth=NOTION_TOKEN)


def build_local_id_map():
    id_to_path_map = {}
    notion_id_pattern = re.compile(r" ([a-f0-9]{32})\.md$")
    print("正在扫描本地目录建立索引...")
    for root, _, files in os.walk(LOCAL_KB_DIR):
        for file in files:
            if not file.endswith(".md"):
                continue
            match = notion_id_pattern.search(file)
            if match:
                id_to_path_map[match.group(1)] = os.path.join(root, file)
    print(f"本地索引建立完毕，共找到 {len(id_to_path_map)} 个历史 Markdown 文件。")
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


def incremental_sync():
    local_files_map = build_local_id_map()
    time_threshold = datetime.now(timezone.utc) - timedelta(hours=CHECK_PAST_HOURS)
    print(f"开始云端比对，查找自 {time_threshold.strftime('%Y-%m-%d %H:%M:%S')} 以来修改过的笔记...")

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
            with open(target_file_path, "w", encoding="utf-8") as f:
                f.write(md_content)
            print(f" ->  【{title}】 (更新时间: {last_edited_time.astimezone().strftime('%m-%d %H:%M')}) 已更新")
            updated_count += 1
        except Exception as e:
            print(f" ->  拉取 【{title}】 Markdown 内容失败: {e}")
            skipped_count += 1

    print(f"同步任务结束。本次共增量更新了 {updated_count} 篇笔记，失败 {skipped_count} 篇。")


if __name__ == "__main__":
    incremental_sync()
