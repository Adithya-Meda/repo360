"""Unit tests for caller-gated `/admin` actions."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from repo360.chatops.admin_actions import (
    _CONFIRM_RE,
    _DRY_RUN_RE,
    ADMIN_PLAN_SCHEMA,
    execute_admin_action,
    parse_deterministic_admin_plan,
    render_admin_summary,
    resolve_admin_plan_async,
    verify_caller_admin,
)


def _mock_resp(ok: bool = True, status_code: int = 200, payload=None, text: str = ""):
    return SimpleNamespace(
        ok=ok,
        status_code=status_code,
        json=lambda: payload,
        text=text,
    )


def test_verify_caller_admin_blocks_bots() -> None:
    allowed, msg = verify_caller_admin("https://api.github.com", "dependabot[bot]", "Bot", "repo", "o/r", "tok")
    assert allowed is False
    assert "User" in msg


def test_verify_caller_admin_repo_allows_admin_and_denies_write() -> None:
    with patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"permission": "admin"})):
        allowed, _ = verify_caller_admin("https://api.github.com", "alice", "User", "repo", "o/r", "tok")
    assert allowed is True

    with patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"permission": "write"})):
        allowed, msg = verify_caller_admin("https://api.github.com", "bob", "User", "repo", "o/r", "tok")
    assert allowed is False
    assert "admin" in msg


def test_verify_caller_admin_org_requires_active_admin() -> None:
    with patch(
        "repo360.chatops.admin_actions.requests.get",
        return_value=_mock_resp(True, 200, {"state": "active", "role": "admin"}),
    ):
        allowed, _ = verify_caller_admin("https://api.github.com", "alice", "User", "org", "my-org", "tok")
    assert allowed is True

    with patch(
        "repo360.chatops.admin_actions.requests.get",
        return_value=_mock_resp(True, 200, {"state": "active", "role": "member"}),
    ):
        allowed, _ = verify_caller_admin("https://api.github.com", "bob", "User", "org", "my-org", "tok")
    assert allowed is False


def test_parse_deterministic_admin_plan() -> None:
    plan = parse_deterministic_admin_plan("retention --repo owner/repo --days 14 --dry-run")
    assert plan == [{"action": "retention", "scope": "repo", "target": "owner/repo", "days": 14}]

    perm_plan = parse_deterministic_admin_plan("token-permissions --org my-org --default read")
    assert perm_plan == [{"action": "token_permissions", "scope": "org", "target": "my-org", "permission": "read"}]


def test_execute_admin_action_dry_run_and_confirm_gate() -> None:
    with (
        patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"days": 90})),
        patch("repo360.chatops.admin_actions.requests.put") as mock_put,
    ):
        status, current, after, note = execute_admin_action(
            "https://api.github.com",
            "tok",
            {"action": "retention", "scope": "repo", "target": "o/r", "days": 14},
            dry_run=True,
            confirmed=False,
        )
    assert status == "🔍 Dry Run"
    assert current == "`90 days`"
    assert after == "`14 days`"
    assert note == ""
    mock_put.assert_not_called()

    with patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"archived": False})):
        status, current, _, note = execute_admin_action(
            "https://api.github.com",
            "tok",
            {"action": "archive", "scope": "repo", "target": "o/r"},
            dry_run=False,
            confirmed=False,
        )
    assert status == "⛔ Blocked"
    assert current == "`active`"
    assert "confirm" in note

    with (
        patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"archived": False})),
        patch("repo360.chatops.admin_actions.requests.patch", return_value=_mock_resp(True, 200, {})) as mock_patch,
    ):
        status, current, after, _ = execute_admin_action(
            "https://api.github.com",
            "tok",
            {"action": "archive", "scope": "repo", "target": "o/r"},
            dry_run=False,
            confirmed=True,
        )
    assert status == "✅ Applied"
    assert current == "`active`"
    assert after == "`archived`"
    mock_patch.assert_called_once()


def test_render_admin_summary() -> None:
    empty_md = render_admin_summary("alice", True, [], "https://example.com/run/1")
    assert "## 🛡️ Repo360 `/admin` — Dry Run" in empty_md
    assert "/admin create codeowners on my-repo with @username" in empty_md

    populated_md = render_admin_summary(
        "alice",
        False,
        [
            {"action": "retention", "target": "o/r", "current": "`90 days`", "after": "`14 days`", "status": "✅ Applied", "note": ""},
            {"action": "archive", "target": "o/r", "current": "`active`", "after": "—", "status": "⛔ Blocked", "note": "Requires confirm."},
        ],
        "https://example.com/run/1",
    )
    assert "## 🛡️ Repo360 `/admin` — Execution Summary" in populated_md
    assert "| Action | Target | Current | After | Status |" in populated_md
    assert "| Actions Retention | `o/r` | `90 days` | `14 days` | ✅ Applied |" in populated_md
    assert "<details><summary>Details & Notes</summary>" in populated_md
    assert "Requires confirm." in populated_md


def test_free_flow_multi_action_and_natural_flags() -> None:
    item_schema = ADMIN_PLAN_SCHEMA["properties"]["actions"]["items"]
    assert set(item_schema["required"]) == set(item_schema["properties"].keys())
    assert _DRY_RUN_RE.search(" update retention to 90 days dry run ")
    assert _CONFIRM_RE.search(" please confirm archive old-repo ")

    mocked_plan = {
        "actions": [
            {
                "action": "remediate",
                "scope": "repo",
                "target": "org/repo-a",
                "checks": ["codeowners"],
                "instruction": "create codeowners with @alice",
            },
            {
                "action": "retention",
                "scope": "repo",
                "target": "org/repo-b",
                "days": 90,
            },
        ]
    }
    with patch("repo360.chatops.admin_actions._copilot_json", new=AsyncMock(return_value=mocked_plan)):
        plan = asyncio.run(
            resolve_admin_plan_async(
                comment_rest="create codeowners on repo-a with @alice, update retention from 120 to 90 days on repo-b",
                accessible_repos=["org/repo-a", "org/repo-b"],
                accessible_orgs=["org"],
                issue_context="",
                model="",
            )
        )
    assert len(plan) == 2
    assert plan[0]["action"] == "remediate"
    assert plan[0]["checks"] == ["codeowners"]
    assert plan[1]["action"] == "retention"
    assert plan[1]["days"] == 90


def test_execute_admin_action_all_branches() -> None:
    from repo360.chatops.admin_actions import fetch_current_state

    with patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"days": 90})):
        assert fetch_current_state("https://api.github.com", "tok", "retention", "repo", "o/r") == "`90 days`"

    with patch("repo360.chatops.admin_actions.requests.get", return_value=_mock_resp(True, 200, {"default_workflow_permissions": "read"})):
        assert fetch_current_state("https://api.github.com", "tok", "token_permissions", "org", "o") == "`read`"

    # Invalid retention days
    st, _, _, note = execute_admin_action("https://api.github.com", "tok", {"action": "retention", "scope": "repo", "target": "o/r", "days": 999}, False, False)
    assert st == "❌ Invalid"
    assert "400" in note

    # Retention dry run + live apply
    with patch("repo360.chatops.admin_actions.fetch_current_state", return_value="`30 days`"):
        st, cur, after, _ = execute_admin_action("https://api.github.com", "tok", {"action": "retention", "scope": "repo", "target": "o/r", "days": 90}, True, False)
        assert st == "🔍 Dry Run"
        assert cur == "`30 days`"
        assert after == "`90 days`"

        with patch("repo360.chatops.admin_actions.requests.put", return_value=_mock_resp(True, 204)):
            st, _, _, _ = execute_admin_action("https://api.github.com", "tok", {"action": "retention", "scope": "repo", "target": "o/r", "days": 90}, False, False)
            assert st == "✅ Applied"

    # Token permissions dry run + invalid
    st, _, _, _ = execute_admin_action("https://api.github.com", "tok", {"action": "token_permissions", "scope": "repo", "target": "o/r", "permission": "admin"}, False, False)
    assert st == "❌ Invalid"
    with patch("repo360.chatops.admin_actions.fetch_current_state", return_value="`write`"):
        st, _, after, _ = execute_admin_action("https://api.github.com", "tok", {"action": "token_permissions", "scope": "org", "target": "o", "permission": "read"}, True, False)
        assert st == "🔍 Dry Run"
        assert after == "`read`"

    # Push protection org rejection + live apply
    st, _, _, _ = execute_admin_action("https://api.github.com", "tok", {"action": "push_protection", "scope": "org", "target": "o"}, False, False)
    assert st == "❌ Invalid"
    with (
        patch("repo360.chatops.admin_actions.fetch_current_state", return_value="`disabled`"),
        patch("repo360.chatops.admin_actions.requests.patch", return_value=_mock_resp(True, 200)),
    ):
        st, _, after, _ = execute_admin_action("https://api.github.com", "tok", {"action": "push_protection", "scope": "repo", "target": "o/r", "enabled": True}, False, False)
        assert st == "✅ Applied"
        assert after == "`enabled`"

    # Archive requires confirm, then applies when confirmed
    with patch("repo360.chatops.admin_actions.fetch_current_state", return_value="`active`"):
        st, _, _, note = execute_admin_action("https://api.github.com", "tok", {"action": "archive", "scope": "repo", "target": "o/r"}, False, False)
        assert st == "⛔ Blocked"
        assert "confirm" in note

        with patch("repo360.chatops.admin_actions.requests.patch", return_value=_mock_resp(False, 403, text="Forbidden")):
            st, _, _, note = execute_admin_action("https://api.github.com", "tok", {"action": "archive", "scope": "repo", "target": "o/r"}, False, True)
            assert st == "❌ Failed"
            assert "403" in note

    # Unsupported action
    st, _, _, _ = execute_admin_action("https://api.github.com", "tok", {"action": "drop_db", "scope": "repo", "target": "o/r"}, False, False)
    assert st == "❌ Invalid"

    summary = render_admin_summary(actor="alice", dry_run=True, results=[], run_url="https://example.com/run/1")
    assert "Dry Run" in summary
    assert "`@alice`" in summary


def test_admin_async_main_blocks_unauthorized_and_executes_dry_run(tmp_path, monkeypatch) -> None:
    import sys
    from pathlib import Path
    from unittest.mock import MagicMock
    from repo360.chatops.admin_actions import _async_main

    summary_file = Path(tmp_path) / "admin_summary.md"
    monkeypatch.setenv("REPO360_APP_ID", "123")
    monkeypatch.setenv("REPO360_APP_PRIVATE_KEY", "fake-pem")
    monkeypatch.setenv("COMMENT_ACTOR", "bob")
    monkeypatch.setenv("COMMENT_ACTOR_TYPE", "User")
    monkeypatch.setenv("COMMENT_REST", "set actions retention to 90 days on o/r dry run")
    monkeypatch.setenv("SUMMARY_PATH", str(summary_file))
    monkeypatch.setenv("GH_REPO", "o/r")
    monkeypatch.setenv("ISSUE_NUMBER", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")

    fake_client = MagicMock()
    fake_client.start = AsyncMock()
    fake_client.stop = AsyncMock()
    fake_copilot_mod = SimpleNamespace(CopilotClient=MagicMock(return_value=fake_client))

    mock_plan = [{"action": "retention", "scope": "repo", "target": "o/r", "days": 90}]

    with (
        patch.dict(sys.modules, {"copilot": fake_copilot_mod}),
        patch("repo360.chatops.admin_actions.GitHubAppAuth") as m_auth,
        patch("repo360.chatops.admin_actions.discover_accessible_repos", return_value={"o/r": {"installation_id": 1}}),
        patch("repo360.chatops.admin_actions.fetch_issue_context", return_value=""),
        patch("repo360.chatops.admin_actions.resolve_admin_plan_async", new=AsyncMock(return_value=mock_plan)),
        patch("repo360.chatops.admin_actions.verify_caller_admin", return_value=(False, "User `@bob` lacks admin permission.")),
    ):
        m_auth.return_value.get_installation_token.return_value = "inst-tok"
        rc = asyncio.run(_async_main())

    assert rc == 0
    assert "lacks admin permission" in summary_file.read_text(encoding="utf-8")

    with (
        patch.dict(sys.modules, {"copilot": fake_copilot_mod}),
        patch("repo360.chatops.admin_actions.GitHubAppAuth") as m_auth2,
        patch("repo360.chatops.admin_actions.discover_accessible_repos", return_value={"o/r": {"installation_id": 1}}),
        patch("repo360.chatops.admin_actions.fetch_issue_context", return_value=""),
        patch("repo360.chatops.admin_actions.resolve_admin_plan_async", new=AsyncMock(return_value=mock_plan)),
        patch("repo360.chatops.admin_actions.verify_caller_admin", return_value=(True, "")),
        patch("repo360.chatops.admin_actions.fetch_current_state", return_value="`30 days`"),
    ):
        m_auth2.return_value.get_installation_token.return_value = "inst-tok"
        rc2 = asyncio.run(_async_main())

    assert rc2 == 0
    out_md = summary_file.read_text(encoding="utf-8")
    assert "Dry Run" in out_md
    assert "`90 days`" in out_md
