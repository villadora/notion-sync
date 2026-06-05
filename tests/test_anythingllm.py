"""Tests for anythingllm.py. All HTTP calls are mocked; no real network access."""
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

import anythingllm


# ============================================================
# is_enabled
# ============================================================

class TestIsEnabled:
    def test_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("ANYTHINGLLM_ENABLED", raising=False)
        monkeypatch.delenv("ANYTHINGLLM_API_KEY", raising=False)
        assert anythingllm.is_enabled() is False

    def test_enabled_with_flag_and_key(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_ENABLED", "true")
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        assert anythingllm.is_enabled() is True

    def test_flag_only_is_not_enough(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_ENABLED", "true")
        monkeypatch.delenv("ANYTHINGLLM_API_KEY", raising=False)
        assert anythingllm.is_enabled() is False

    def test_accepts_truthy_flag_variants(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        for val in ("1", "yes", "TRUE", "True"):
            monkeypatch.setenv("ANYTHINGLLM_ENABLED", val)
            assert anythingllm.is_enabled() is True


# ============================================================
# log_update
# ============================================================

class TestLogUpdate:
    def test_creates_today_file(self, tmp_updates):
        log_path = anythingllm.log_update("Hello", "/tmp/kb/hello.md", "abc" * 11)
        assert log_path.exists()
        today = datetime.now().strftime("%Y-%m-%d")
        assert log_path.name == f"{today}.txt"
        content = log_path.read_text(encoding="utf-8")
        assert "Hello" in content
        assert "abcabcabcabcabcabcabcabcabcabcab" in content

    def test_appends_to_existing_file(self, tmp_updates):
        anythingllm.log_update("First", "/tmp/kb/a.md", "aaa" * 11)
        anythingllm.log_update("Second", "/tmp/kb/b.md", "bbb" * 11)
        today = datetime.now().strftime("%Y-%m-%d")
        content = (tmp_updates / f"{today}.txt").read_text(encoding="utf-8")
        assert content.count("\n") == 2
        assert "First" in content
        assert "Second" in content


# ============================================================
# _parse_log_line
# ============================================================

class TestParseLogLine:
    def test_valid(self):
        line = "10:00:00\taaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tTitle\t/path/to/file.md"
        assert anythingllm._parse_log_line(line) == (
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "Title",
            "/path/to/file.md",
        )

    def test_malformed(self):
        assert anythingllm._parse_log_line("garbage line") is None

    def test_wrong_field_count(self):
        assert anythingllm._parse_log_line("a\tb\tc") is None

    def test_empty_line(self):
        assert anythingllm._parse_log_line("") is None


# ============================================================
# process_pending
# ============================================================

class TestProcessPending:
    def test_no_updates_dir(self, tmp_path, monkeypatch):
        nonexistent = str(tmp_path / "does-not-exist")
        monkeypatch.setattr(anythingllm, "UPDATES_DIR", nonexistent)
        pushed, failed = anythingllm.process_pending()
        assert (pushed, failed) == (0, 0)

    def test_empty_dir(self, tmp_updates):
        pushed, failed = anythingllm.process_pending()
        assert (pushed, failed) == (0, 0)

    def test_processes_latest_only_by_default(self, tmp_updates, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        (tmp_updates / "2026-06-04.txt").write_text(
            "10:00:00\taaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tA\t/nonexistent.md\n",
            encoding="utf-8",
        )
        (tmp_updates / "2026-06-05.txt").write_text(
            "10:00:00\tbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\tB\t/nonexistent.md\n",
            encoding="utf-8",
        )
        pushed, failed = anythingllm.process_pending(latest_only=True)
        # Only the latest file is processed; with all-fail entries it stays
        # in updates/ (no move to processed/).
        assert (tmp_updates / "2026-06-04.txt").exists()
        assert (tmp_updates / "2026-06-05.txt").exists()
        assert not (tmp_updates / "processed").exists() or not any(
            (tmp_updates / "processed").iterdir()
        )
        assert failed == 1
        assert pushed == 0

    def test_processes_all_with_flag(self, tmp_updates, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        (tmp_updates / "2026-06-04.txt").write_text(
            "10:00:00\taaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tA\t/nonexistent.md\n",
            encoding="utf-8",
        )
        (tmp_updates / "2026-06-05.txt").write_text(
            "10:00:00\tbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\tB\t/nonexistent.md\n",
            encoding="utf-8",
        )
        anythingllm.process_pending(latest_only=False)
        # Both files have failures -> neither moves to processed/
        assert (tmp_updates / "2026-06-04.txt").exists()
        assert (tmp_updates / "2026-06-05.txt").exists()
        assert not (tmp_updates / "processed" / "2026-06-04.txt").exists()
        assert not (tmp_updates / "processed" / "2026-06-05.txt").exists()

    def test_partial_failure_keeps_file_in_updates(self, tmp_updates, monkeypatch):
        """A file with one success and one failure must NOT be moved to processed/."""
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        monkeypatch.setenv("ANYTHINGLLM_WORKSPACE", "ws")
        # First entry: real local file (will succeed under mock push)
        real = tmp_updates / "real.md"
        real.write_text("# body", encoding="utf-8")
        # Second entry: missing local file (will fail at read)
        log = (
            f"10:00:00\taaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tA\t{real}\n"
            "10:01:00\tbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\tB\t/nonexistent.md\n"
        )
        (tmp_updates / "2026-06-05.txt").write_text(log, encoding="utf-8")

        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"documents": [{"location": "x.json"}]})
        embed_resp = MagicMock(status_code=200, text="{}", json=lambda: {"success": True})
        with patch.object(httpx.Client, "post", side_effect=[upload_resp, embed_resp]):
            pushed, failed = anythingllm.process_pending(latest_only=True)
        assert pushed == 1
        assert failed == 1
        # The file MUST stay in updates/ so the failed entry can be retried
        assert (tmp_updates / "2026-06-05.txt").exists()
        assert not (tmp_updates / "processed" / "2026-06-05.txt").exists()

    def test_successful_push_moves_file(self, tmp_updates, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        monkeypatch.setenv("ANYTHINGLLM_WORKSPACE", "ws")
        # Create a real local file so the read succeeds
        real = tmp_updates / "real.md"
        real.write_text("# body", encoding="utf-8")
        (tmp_updates / "2026-06-05.txt").write_text(
            f"10:00:00\taaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tA\t{real}\n",
            encoding="utf-8",
        )

        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"documents": [{"location": "x.json"}]})
        embed_resp = MagicMock(status_code=200, text="{}", json=lambda: {"success": True})
        with patch.object(httpx.Client, "post", side_effect=[upload_resp, embed_resp]):
            pushed, failed = anythingllm.process_pending(latest_only=True)
        assert pushed == 1
        assert failed == 0
        assert (tmp_updates / "processed" / "2026-06-05.txt").exists()


# ============================================================
# push (two-step AnythingLLM flow)
# ============================================================

class TestPush:
    def test_missing_api_key(self, monkeypatch):
        monkeypatch.delenv("ANYTHINGLLM_API_KEY", raising=False)
        ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is False
        assert "ANYTHINGLLM_API_KEY" in msg

    def test_successful_two_step_push(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        monkeypatch.setenv("ANYTHINGLLM_BASE_URL", "http://localhost:3001/api/v1")
        monkeypatch.setenv("ANYTHINGLLM_WORKSPACE", "ws")

        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"documents": [{"location": "x.json"}]})
        embed_resp = MagicMock(status_code=200, text="{}", json=lambda: {"success": True})

        with patch.object(httpx.Client, "post", side_effect=[upload_resp, embed_resp]) as mock_post:
            ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is True
        assert "upload HTTP 200" in msg
        assert "embed HTTP 200" in msg
        urls = [c.args[0] if c.args else c.kwargs.get("url") for c in mock_post.call_args_list]
        assert any("/document/raw-text" in u for u in urls)
        assert any("/update-embeddings" in u for u in urls)

    def test_upload_failure_short_circuits(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        bad_resp = MagicMock(status_code=500, text="server error")

        with patch.object(httpx.Client, "post", return_value=bad_resp) as mock_post:
            ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is False
        assert "500" in msg
        # Embed step should not have been called
        assert mock_post.call_count == 1

    def test_upload_returns_no_locations(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        # Upload succeeds but returns no documents
        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"documents": []})

        with patch.object(httpx.Client, "post", return_value=upload_resp):
            ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is True
        assert "no embeddable locations" in msg

    def test_embed_failure(self, monkeypatch):
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"documents": [{"location": "x.json"}]})
        embed_resp = MagicMock(status_code=503, text="service unavailable")

        with patch.object(httpx.Client, "post", side_effect=[upload_resp, embed_resp]):
            ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is False
        assert "embed HTTP 503" in msg

    def test_handles_dict_shaped_documents(self, monkeypatch):
        """Some AnythingLLM versions return {"document": {...}} instead of {"documents": [...]}."""
        monkeypatch.setenv("ANYTHINGLLM_API_KEY", "sk-test")
        upload_resp = MagicMock(status_code=200, text="{}", json=lambda: {"document": {"location": "single.json"}})
        embed_resp = MagicMock(status_code=200, text="{}", json=lambda: {"success": True})

        with patch.object(httpx.Client, "post", side_effect=[upload_resp, embed_resp]) as mock_post:
            ok, msg = anythingllm.push("T", "body", "abc" * 11)
        assert ok is True
        # Check the embed call received the right location
        embed_call = mock_post.call_args_list[1]
        assert "single.json" in json.dumps(embed_call.kwargs.get("json"))
