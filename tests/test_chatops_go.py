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
    assert "## 🛠️ Repo360 `/go` — Remediation Summary" in md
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


def test_resolve_remediation_plan_caps_targets() -> None:
    from repo360.chatops.go_remediate import MAX_REPOS_PER_RUN, resolve_remediation_plan_async

    mock_targets = [{"repo": f"org/r{i}", "checks": ["codeowners"]} for i in range(MAX_REPOS_PER_RUN + 3)]
    with patch("repo360.chatops.go_remediate._copilot_json", new=AsyncMock(return_value={"targets": mock_targets})):
        plan = asyncio.run(resolve_remediation_plan_async("add codeowners", "", [f"org/r{i}" for i in range(10)], ""))
    assert len(plan) == MAX_REPOS_PER_RUN


def test_gather_repo_context_and_file_exists() -> None:
    from repo360.chatops.go_remediate import file_exists_on_branch, gather_repo_context

    responses = [
        SimpleNamespace(ok=True, json=lambda: {"Python": 5000}),
        SimpleNamespace(ok=True, json=lambda: [{"name": "README.md"}, {"name": "pyproject.toml"}]),
        SimpleNamespace(ok=True, json=lambda: [{"login": "alice", "contributions": 10, "type": "User"}]),
    ]
    with patch("repo360.chatops.go_remediate.requests.get", side_effect=responses):
        ctx = gather_repo_context("https://api.github.com", "org", "repo", "tok")
    assert "Python" in ctx
    assert "README.md" in ctx
    assert "@alice" in ctx

    with patch("repo360.chatops.go_remediate.requests.get", return_value=SimpleNamespace(status_code=200)):
        assert file_exists_on_branch("https://api.github.com", "org", "repo", ".github/CODEOWNERS", "main", "tok") is True
    with patch("repo360.chatops.go_remediate.requests.get", return_value=SimpleNamespace(status_code=404)):
        assert file_exists_on_branch("https://api.github.com", "org", "repo", ".github/CODEOWNERS", "main", "tok") is False


def test_execute_remediation_plan_handles_skip_existing_and_pr_open() -> None:
    from repo360.chatops.go_remediate import execute_remediation_plan_async

    fake_auth = MagicMock()
    fake_auth.get_installation_token.return_value = "tok"
    fake_client = MagicMock()
    fake_copilot_mod = SimpleNamespace(CopilotClient=MagicMock(return_value=fake_client))
    repos = {"org/repo": {"owner": "org", "name": "repo", "default_branch": "main", "installation_id": 1}}

    plan = [
        {"repo": "org/missing", "checks": ["codeowners"]},
        {"repo": "org/repo", "checks": ["sha_pinning", "codeowners"]},
    ]
    with (
        patch.dict(sys.modules, {"copilot": fake_copilot_mod}),
        patch("repo360.chatops.go_remediate.gather_repo_context", return_value="ctx"),
        patch("repo360.chatops.go_remediate.list_workflow_files", return_value=[]),
        patch("repo360.chatops.go_remediate.file_exists_on_branch", return_value=False),
        patch(
            "repo360.chatops.go_remediate._copilot_json",
            new=AsyncMock(return_value={"content": "* @alice", "rationale": "Owner coverage"}),
        ),
        patch("repo360.chatops.go_remediate.open_remediation_pr", return_value="https://github.com/org/repo/pull/1"),
    ):
        rows = asyncio.run(
            execute_remediation_plan_async(
                plan=plan,
                repos=repos,
                auth=fake_auth,
                api_base="https://api.github.com",
                user_instruction="add codeowners",
                run_id="99",
                issue_url="https://github.com/org/repo/issues/1",
                model="",
                client=fake_client,
            )
        )

    assert rows[0]["status"].startswith("⚠️ Skipped")
    assert rows[1]["status"] == "ℹ️ No Workflows Found"
    assert rows[2]["status"] == "✅ PR Opened"
    assert rows[2]["pr"] == "https://github.com/org/repo/pull/1"


def test_open_multi_file_pr_and_error_paths() -> None:
    import pytest
    from repo360.chatops.go_remediate import open_multi_file_pr, open_remediation_pr

    ref_ok = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"object": {"sha": "abc123"}})
    branch_ok = SimpleNamespace(status_code=201, text="")
    put_ok = SimpleNamespace(status_code=201, text="")
    pr_ok = SimpleNamespace(status_code=201, text="", json=lambda: {"html_url": "https://github.com/o/r/pull/42"})

    with (
        patch("repo360.chatops.go_remediate.requests.get", return_value=ref_ok),
        patch("repo360.chatops.go_remediate.requests.post", side_effect=[branch_ok, pr_ok]),
        patch("repo360.chatops.go_remediate.requests.put", return_value=put_ok),
    ):
        url = open_multi_file_pr(
            api_base="https://api.github.com",
            owner="o",
            repo="r",
            default_branch="main",
            check="concurrency",
            title="Add concurrency",
            file_updates=[{"path": ".github/workflows/ci.yml", "sha": "oldsha", "content": "name: CI\n"}],
            rationale="Prevent duplicate runs",
            run_id="1",
            token="tok",
            issue_url="https://github.com/o/r/issues/1",
        )
    assert url == "https://github.com/o/r/pull/42"

    with (
        patch("repo360.chatops.go_remediate.requests.get", return_value=ref_ok),
        patch("repo360.chatops.go_remediate.requests.post", side_effect=[branch_ok, pr_ok]),
        patch("repo360.chatops.go_remediate.requests.put", return_value=put_ok),
    ):
        assert open_remediation_pr("https://api.github.com", "o", "r", "main", "codeowners", ".github/CODEOWNERS", "* @alice\n", "ok", "1", "tok", "url") == "https://github.com/o/r/pull/42"

    branch_fail = SimpleNamespace(status_code=422, text="Reference already exists")
    with (
        patch("repo360.chatops.go_remediate.requests.get", return_value=ref_ok),
        patch("repo360.chatops.go_remediate.requests.post", return_value=branch_fail),
        pytest.raises(RuntimeError, match="Failed to create branch"),
    ):
        open_multi_file_pr("https://api.github.com", "o", "r", "main", "codeowners", "t", [{"path": "p", "sha": None, "content": "x"}], "r", "1", "tok", "u")


def test_list_workflow_files_decodes_base64() -> None:
    import base64
    from repo360.chatops.go_remediate import list_workflow_files

    encoded = base64.b64encode(b"name: CI\non: push\n").decode("ascii")
    list_resp = SimpleNamespace(
        ok=True,
        json=lambda: [
            {"name": "ci.yml", "path": ".github/workflows/ci.yml", "sha": "s1"},
            {"name": "README.md", "path": ".github/workflows/README.md", "sha": "s2"},
        ],
    )
    file_resp = SimpleNamespace(ok=True, json=lambda: {"content": encoded, "sha": "s1"})
    with patch("repo360.chatops.go_remediate.requests.get", side_effect=[list_resp, file_resp]):
        files = list_workflow_files("https://api.github.com", "o", "r", "main", "tok")
    assert len(files) == 1
    assert files[0]["path"] == ".github/workflows/ci.yml"
    assert "name: CI" in files[0]["content"]
