"""Unit tests for `/go` autonomous remediation helpers."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from repo360.chatops.go_remediate import (
    ALL_CHECKS,
    CHECK_FILE_MAP,
    FILE_GEN_SCHEMA,
    _copilot_json,
    is_valid_workflow_yaml,
    pin_workflow_shas,
    render_proceed_summary,
)


def test_check_file_map_contains_safe_remediations() -> None:
    assert "codeowners" in CHECK_FILE_MAP
    assert "dependabot" in CHECK_FILE_MAP
    assert CHECK_FILE_MAP["codeowners"][0] == ".github/CODEOWNERS"
    assert "sha_pinning" in ALL_CHECKS
    assert "concurrency" in ALL_CHECKS
    assert "workflow_retention" in ALL_CHECKS


def test_pin_workflow_shas_rewrites_unpinned_tags() -> None:
    sample = "steps:\n  - uses: actions/checkout@v4\n  - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5\n"
    with patch("repo360.chatops.go_remediate._resolve_action_sha", return_value="11d5960a326750d5838078e36cf38b85af677262"):
        updated, changed = pin_workflow_shas(sample, token="dummy")
    assert changed is True
    assert "actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4" in updated
    assert "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5" in updated


def test_is_valid_workflow_yaml_rejects_prose_and_fences() -> None:
    assert is_valid_workflow_yaml("I couldn't edit the file.\n```yaml\njobs: {}\n```") is False
    assert is_valid_workflow_yaml("```yaml\njobs:\n  test:\n    runs-on: ubuntu-latest\n```") is False
    assert is_valid_workflow_yaml("name: CI\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n") is True


def test_render_proceed_summary_formats_table() -> None:
    md = render_proceed_summary(
        [
            {
                "repo": "Adithya-Meda/repo360-chatops",
                "check": "codeowners",
                "file": ".github/CODEOWNERS",
                "status": "✅ PR Opened",
                "pr": "https://github.com/Adithya-Meda/repo360-chatops/pull/2",
            }
        ],
        run_url="https://github.com/Adithya-Meda/repo360-chatops/actions/runs/999",
    )
    assert "## 🛠️ Repo360 `/go` Autonomous Remediation Summary" in md
    assert "`Adithya-Meda/repo360-chatops`" in md
    assert "https://github.com/Adithya-Meda/repo360-chatops/pull/2" in md


def test_copilot_json_retries_empty_and_reuses_client() -> None:
    class _FakeAssistantMessageData:
        def __init__(self, content: str) -> None:
            self.content = content

    fake_session = MagicMock()
    fake_session.send_and_wait = AsyncMock(
        side_effect=[
            None,
            SimpleNamespace(data=_FakeAssistantMessageData('{"content": "* @Adithya-Meda", "rationale": "ok"}')),
        ]
    )
    fake_client = MagicMock()
    fake_client.start = AsyncMock()
    fake_client.stop = AsyncMock()
    fake_client.create_session = AsyncMock(return_value=fake_session)

    fake_copilot_mod = SimpleNamespace(
        CopilotClient=MagicMock(return_value=fake_client),
        PermissionHandler=SimpleNamespace(approve_all=MagicMock()),
    )
    fake_events_mod = SimpleNamespace(AssistantMessageData=_FakeAssistantMessageData)

    with patch.dict(sys.modules, {"copilot": fake_copilot_mod, "copilot.session_events": fake_events_mod}):
        result = asyncio.run(_copilot_json("prompt", FILE_GEN_SCHEMA, model="", client=fake_client))

    assert result == {"content": "* @Adithya-Meda", "rationale": "ok"}
    assert fake_session.send_and_wait.await_count == 2
    fake_client.start.assert_not_awaited()
    fake_client.stop.assert_not_awaited()


def test_render_proceed_summary_includes_actor() -> None:
    md = render_proceed_summary([], "https://example.com/run/1", actor="alice")
    assert "**Requested by:** `@alice`" in md
