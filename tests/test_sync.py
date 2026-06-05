"""Tests for sync.py. All Notion API calls are mocked; no real network access."""
from datetime import datetime, timedelta, timezone
from hashlib import md5
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

import sync


def _make_page(id_raw, title, edited_offset_hours=1):
    last = (datetime.now(timezone.utc) - timedelta(hours=edited_offset_hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {
        "id": id_raw,
        "properties": {"title": {"title": [{"plain_text": title}]}},
        "last_edited_time": last,
    }


# ============================================================
# build_local_id_map
# ============================================================

class TestBuildLocalIdMap:
    def test_picks_up_md_files_with_id_suffix(self, tmp_kb):
        (tmp_kb / "Note aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md").write_text("hi")
        m = sync.build_local_id_map()
        assert "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" in m
        assert m["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"].endswith("Note aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md")

    def test_skips_files_without_id_suffix(self, tmp_kb):
        (tmp_kb / "README.md").write_text("no id")
        assert sync.build_local_id_map() == {}

    def test_walks_subdirectories(self, tmp_kb):
        sub = tmp_kb / "subdir"
        sub.mkdir()
        (sub / "Note bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.md").write_text("x")
        m = sync.build_local_id_map()
        assert "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" in m
        assert "subdir" in m["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]

    def test_skips_non_md_files(self, tmp_kb):
        (tmp_kb / "img cccccccccccccccccccccccccccccccc.png").write_text("binary")
        assert sync.build_local_id_map() == {}


# ============================================================
# extract_title
# ============================================================

class TestExtractTitle:
    def test_regular_page_title(self):
        page = {"properties": {"title": {"title": [{"plain_text": "My Note"}]}}}
        assert sync.extract_title(page) == "My Note"

    def test_database_row_with_Name(self):
        page = {"properties": {"Name": {"title": [{"plain_text": "Row A"}]}}}
        assert sync.extract_title(page) == "Row A"

    def test_missing_title(self):
        assert sync.extract_title({"properties": {}}) == "Untitled"

    def test_empty_title_array(self):
        page = {"properties": {"title": {"title": []}}}
        assert sync.extract_title(page) == "Untitled"


# ============================================================
# rich_text_to_markdown
# ============================================================

class TestRichTextToMarkdown:
    def test_plain(self):
        assert sync.rich_text_to_markdown([{"plain_text": "hi"}]) == "hi"

    def test_bold(self):
        assert sync.rich_text_to_markdown(
            [{"plain_text": "x", "annotations": {"bold": True}}]
        ) == "**x**"

    def test_italic(self):
        assert sync.rich_text_to_markdown(
            [{"plain_text": "x", "annotations": {"italic": True}}]
        ) == "*x*"

    def test_inline_code(self):
        assert sync.rich_text_to_markdown(
            [{"plain_text": "x", "annotations": {"code": True}}]
        ) == "`x`"

    def test_strikethrough(self):
        assert sync.rich_text_to_markdown(
            [{"plain_text": "x", "annotations": {"strikethrough": True}}]
        ) == "~~x~~"

    def test_link(self):
        assert sync.rich_text_to_markdown(
            [{"plain_text": "x", "href": "https://example.com"}]
        ) == "[x](https://example.com)"

    def test_concatenates_segments(self):
        rich = [
            {"plain_text": "a", "annotations": {"bold": True}},
            {"plain_text": "b"},
        ]
        assert sync.rich_text_to_markdown(rich) == "**a**b"


# ============================================================
# blocks_to_markdown
# ============================================================

class TestBlocksToMarkdown:
    def test_paragraph(self):
        blocks = [{"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "hi"}]}}]
        assert "hi" in sync.blocks_to_markdown(blocks)

    def test_headings(self):
        blocks = [
            {"type": "heading_1", "heading_1": {"rich_text": [{"plain_text": "H1"}]}},
            {"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "H2"}]}},
            {"type": "heading_3", "heading_3": {"rich_text": [{"plain_text": "H3"}]}},
        ]
        out = sync.blocks_to_markdown(blocks)
        assert "# H1" in out
        assert "## H2" in out
        assert "### H3" in out

    def test_bulleted_and_numbered_lists(self):
        blocks = [
            {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [{"plain_text": "a"}]}},
            {"type": "numbered_list_item", "numbered_list_item": {"rich_text": [{"plain_text": "b"}]}},
        ]
        out = sync.blocks_to_markdown(blocks)
        assert "- a" in out
        assert "1. b" in out

    def test_to_do(self):
        blocks = [
            {"type": "to_do", "to_do": {"rich_text": [{"plain_text": "open"}], "checked": False}},
            {"type": "to_do", "to_do": {"rich_text": [{"plain_text": "done"}], "checked": True}},
        ]
        out = sync.blocks_to_markdown(blocks)
        assert "- [ ] open" in out
        assert "- [x] done" in out

    def test_quote(self):
        blocks = [{"type": "quote", "quote": {"rich_text": [{"plain_text": "q"}]}}]
        assert "> q" in sync.blocks_to_markdown(blocks)

    def test_code_block(self):
        blocks = [{
            "type": "code",
            "code": {"rich_text": [{"plain_text": "print(1)"}], "language": "python"},
        }]
        out = sync.blocks_to_markdown(blocks)
        assert "```python" in out
        assert "print(1)" in out
        assert out.count("```") == 2

    def test_divider(self):
        assert "---" in sync.blocks_to_markdown([{"type": "divider"}])

    def test_image_external(self):
        blocks = [{
            "type": "image",
            "image": {
                "type": "external",
                "external": {"url": "https://example.com/pic.png"},
                "caption": [{"plain_text": "diagram"}],
            },
        }]
        out = sync.blocks_to_markdown(blocks)
        assert "![diagram](https://example.com/pic.png)" in out

    def test_image_s3(self):
        blocks = [{
            "type": "image",
            "image": {
                "type": "file",
                "file": {"url": "https://s3.example.com/img.png?X-Amz-Expires=3600"},
                "caption": [],
            },
        }]
        out = sync.blocks_to_markdown(blocks)
        assert "![](https://s3.example.com/img.png" in out

    def test_unknown_block_is_skipped(self):
        # Should not raise
        blocks = [{"type": "weird_new_type", "weird_new_type": {"rich_text": [{"plain_text": "?"}]}}]
        sync.blocks_to_markdown(blocks)


# ============================================================
# iter_recently_edited_pages
# ============================================================

class TestIterRecentlyEditedPages:
    def test_filters_by_time_threshold(self):
        old = "2026-01-01T00:00:00.000Z"
        new = "2099-12-31T00:00:00.000Z"
        sync.notion.search.return_value = {
            "results": [
                {"object": "page", "id": "p1", "last_edited_time": new, "parent": {"type": "page_id"}},
                {"object": "page", "id": "p2", "last_edited_time": old, "parent": {"type": "page_id"}},
            ],
            "has_more": False,
        }
        threshold = datetime(2026, 6, 5, tzinfo=timezone.utc)
        pages = list(sync.iter_recently_edited_pages(threshold))
        assert [p["id"] for p in pages] == ["p1"]

    def test_paginates(self):
        sync.notion.search.side_effect = [
            {"results": [{"object": "page", "id": "p1", "last_edited_time": "2099-01-01T00:00:00.000Z", "parent": {"type": "page_id"}}], "has_more": True, "next_cursor": "c1"},
            {"results": [{"object": "page", "id": "p2", "last_edited_time": "2099-01-02T00:00:00.000Z", "parent": {"type": "page_id"}}], "has_more": False},
        ]
        threshold = datetime(2020, 1, 1, tzinfo=timezone.utc)
        pages = list(sync.iter_recently_edited_pages(threshold))
        assert [p["id"] for p in pages] == ["p1", "p2"]

    def test_skips_database_rows_by_default(self):
        sync.notion.search.return_value = {
            "results": [
                {"object": "page", "id": "p1", "last_edited_time": "2099-01-01T00:00:00.000Z", "parent": {"type": "database_id"}},
                {"object": "page", "id": "p2", "last_edited_time": "2099-01-01T00:00:00.000Z", "parent": {"type": "page_id"}},
            ],
            "has_more": False,
        }
        threshold = datetime(2020, 1, 1, tzinfo=timezone.utc)
        pages = list(sync.iter_recently_edited_pages(threshold))
        assert [p["id"] for p in pages] == ["p2"]


# ============================================================
# localize_markdown_images
# ============================================================

class TestLocalizeMarkdownImages:
    def test_no_images_returns_unchanged(self, tmp_kb, monkeypatch):
        monkeypatch.setattr(sync, "LOCALIZE_IMAGES", True)
        md = "# Title\n\nNo images here."
        out, count = sync.localize_markdown_images(md, "abc" * 11)
        assert count == 0
        assert out == md

    def test_disabled_returns_unchanged(self, tmp_kb, monkeypatch):
        monkeypatch.setattr(sync, "LOCALIZE_IMAGES", False)
        md = "![x](https://example.com/pic.png)"
        out, count = sync.localize_markdown_images(md, "abc" * 11)
        assert count == 0
        assert out == md

    def test_downloads_unique_images(self, tmp_kb, monkeypatch):
        monkeypatch.setattr(sync, "LOCALIZE_IMAGES", True)
        monkeypatch.setattr(sync, "IMAGES_DIR_NAME", "assets")

        class FakeResp:
            status_code = 200
            content = b"FAKE-IMG"
            headers = {"content-type": "image/png"}

        with patch.object(httpx.Client, "get", lambda self, url, **kw: FakeResp()):
            md = "![a](https://example.com/a.png)\n![b](https://example.com/b.jpg)"
            out, count = sync.localize_markdown_images(md, "abc" * 11)
        assert count == 2
        assert "https://example.com/" not in out
        assert out.count("assets/img_") == 2

    def test_dedup_skips_existing_files(self, tmp_kb, monkeypatch):
        monkeypatch.setattr(sync, "LOCALIZE_IMAGES", True)
        monkeypatch.setattr(sync, "IMAGES_DIR_NAME", "assets")
        assets = tmp_kb / "assets"
        assets.mkdir()
        url = "https://example.com/cached.png"
        h = md5(url.encode()).hexdigest()[:16]
        (assets / f"img_{h}.png").write_bytes(b"OLD")

        called = []
        with patch.object(httpx.Client, "get", lambda self, url, **kw: (called.append(url) or None)):
            out, count = sync.localize_markdown_images(f"![x]({url})", "abc" * 11)
        assert count == 0
        assert called == []
        assert f"assets/img_{h}.png" in out

    def test_download_failure_leaves_url_unchanged(self, tmp_kb, monkeypatch):
        monkeypatch.setattr(sync, "LOCALIZE_IMAGES", True)
        monkeypatch.setattr(sync, "IMAGES_DIR_NAME", "assets")

        class BadResp:
            status_code = 403
            content = b""
            headers = {}

        url = "https://example.com/forbidden.png"
        with patch.object(httpx.Client, "get", lambda self, url, **kw: BadResp()):
            out, count = sync.localize_markdown_images(f"![x]({url})", "abc" * 11)
        assert count == 0
        assert url in out  # URL preserved on failure


# ============================================================
# incremental_sync (end-to-end)
# ============================================================

class TestIncrementalSync:
    def test_writes_new_file(self, tmp_kb):
        page = _make_page("new-raw-id", "New Note", edited_offset_hours=1)
        sync.notion.search.return_value = {"results": [page], "has_more": False}
        sync.notion.blocks.children.list.return_value = {
            "results": [{"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "body"}]}}],
            "has_more": False,
        }
        sync.incremental_sync()
        target = tmp_kb / "New Note newrawid.md"
        assert target.exists()
        assert "body" in target.read_text()

    def test_skips_unchanged_existing_file(self, tmp_kb):
        existing_id = "0123456789abcdef0123456789abcdef"
        existing_path = tmp_kb / f"Old {existing_id}.md"
        existing_path.write_text("stale")
        page = _make_page(existing_id, "Old", edited_offset_hours=100)
        sync.notion.search.return_value = {"results": [page], "has_more": False}
        sync.incremental_sync()
        assert existing_path.read_text() == "stale"
