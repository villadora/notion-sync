"""Shared pytest fixtures and module setup for notion-sync tests.

Runs once at collection time:

- Inserts the project root on `sys.path` so `import sync` and
  `import anythingllm` resolve to the source modules.
- Sets the env vars the modules read at import time so the imports
  don't blow up on missing config.
- Mocks `notion_client.Client` so the modules load without contacting
  the real Notion API.
"""
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

os.environ.setdefault("NOTION_TOKEN", "test_token")
os.environ.setdefault("LOCAL_KB_DIR", "/tmp/notion_sync_test_kb")
os.environ.setdefault("CHECK_PAST_HOURS", "24")
os.environ.setdefault("SEARCH_PAGE_SIZE", "100")
os.environ.setdefault("INCLUDE_DATABASE_ROWS", "false")
os.environ.setdefault("LOCALIZE_IMAGES", "true")
os.environ.setdefault("IMAGES_DIR", "assets")
os.environ.setdefault("ANYTHINGLLM_ENABLED", "false")
os.environ.setdefault("ANYTHINGLLM_API_KEY", "")
os.environ.setdefault("ANYTHINGLLM_BASE_URL", "http://localhost:3001/api/v1")
os.environ.setdefault("ANYTHINGLLM_WORKSPACE", "notion-sync")
os.environ.setdefault("UPDATES_DIR", "/tmp/notion_sync_test_updates")

_mock_notion = MagicMock()
with patch("notion_client.Client", return_value=_mock_notion):
    import sync
    import anythingllm


import pytest


@pytest.fixture(autouse=True)
def _reset_notion_mock():
    """Reset the mocked Notion client between every test for isolation.

    `reset_mock()` does not clear `return_value` / `side_effect` by
    default, which leaks state between tests (a list-iterator
    `side_effect` set by one test is exhausted but not cleared for the
    next). Pass both flags to fully reset.
    """
    sync.notion.reset_mock(return_value=True, side_effect=True)
    yield
    sync.notion.reset_mock(return_value=True, side_effect=True)


@pytest.fixture
def tmp_kb(tmp_path, monkeypatch):
    """Re-target sync.LOCAL_KB_DIR at a fresh temp dir for the test."""
    monkeypatch.setattr(sync, "LOCAL_KB_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def tmp_updates(tmp_path, monkeypatch):
    """Re-target anythingllm.UPDATES_DIR at a fresh temp dir for the test."""
    monkeypatch.setattr(anythingllm, "UPDATES_DIR", str(tmp_path))
    return tmp_path
