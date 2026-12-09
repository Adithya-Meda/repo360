"""Tests for the Copilot natural-language intent resolver and hybrid parse_command flag."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from repo360.chatops.intent_resolver import (
    main as intent_main,
    merge_resolved_intent,
    resolve_audit_intent_async,
)
from repo360.chatops.parse_command import parse_comment


def test_parse_comment_sets_needs_ai_parse_appropriately():
    """Explicit flags or bare commands skip AI fallback; free-form text triggers it."""
    assert parse_comment("/all").needs_ai_parse is False
    assert parse_comment("/all --org MyOrg").needs_ai_parse is False
    assert parse_comment("/all check everything on my-org from last quarter").needs_ai_parse is True
    assert parse_comment("/go add codeowners").needs_ai_parse is False


def test_resolve_audit_intent_validates_against_accessible_repos():
    """AI-extracted orgs are filtered to accessible orgs; unknown repos are preserved for repo_scope warning."""
    accessible = ["MyOrg/backend", "MyOrg/frontend", "OtherOrg/api"]

    with patch(
        "repo360.chatops.intent_resolver._copilot_json",
        new=AsyncMock(
            return_value={
                "orgs": ["myorg", "UnauthorizedOrg"],
                "repos": ["backend", "UnauthorizedOrg/secret"],
                "lookback_days": 90,
                "include_archived": True,
            }
        ),
    ):
        res = asyncio.run(
            resolve_audit_intent_async(
                command="all",
                comment_rest="check backend and UnauthorizedOrg/secret in myorg for the past quarter with archived",
                accessible_repos=accessible,
            )
        )

    assert res == {
        "org": "MyOrg,UnauthorizedOrg",
        "repos": "MyOrg/backend,UnauthorizedOrg/secret",
        "lookback_days": "90",
        "include_archived": True,
        "unsupported_request_reason": "",
    }


def test_merge_resolved_intent_prefers_explicit_regex_values():
    """Explicit regex values take precedence over AI-resolved fields."""
    merged = merge_resolved_intent(
        regex_org="DefaultOrg",
        regex_repos="",
        regex_lookback_days="30",
        regex_include_archived=False,
        ai_intent={
            "org": "MyOrg",
            "repos": "MyOrg/api",
            "lookback_days": "90",
            "include_archived": True,
        },
        default_org="DefaultOrg",
    )
    assert merged == {
        "org": "MyOrg",
        "repos": "MyOrg/api",
        "lookback_days": "30",
        "include_archived": True,
        "unsupported_request_reason": "",
    }


def test_merge_resolved_intent_keeps_unrecognized_org_when_no_valid_ai_org():
    """Regex-captured unknown org is preserved for repo_scope warning when AI finds no valid org."""
    merged = merge_resolved_intent(
        regex_org="FakeOrg",
        regex_repos="",
        regex_lookback_days="",
        regex_include_archived=False,
        ai_intent={"org": "", "repos": "", "lookback_days": "", "include_archived": False},
        default_org="DefaultOrg",
        accessible_orgs=["MyOrg", "AcmeCorp"],
    )
    assert merged["org"] == "FakeOrg"


def test_merge_resolved_intent_overrides_regex_noise_when_ai_finds_valid_org():
    """Regex noise word (like 'general') is overridden when AI resolves a valid accessible org."""
    merged = merge_resolved_intent(
        regex_org="general",
        regex_repos="",
        regex_lookback_days="",
        regex_include_archived=False,
        ai_intent={"org": "MyOrg", "repos": "", "lookback_days": "", "include_archived": False},
        default_org="DefaultOrg",
        accessible_orgs=["MyOrg", "AcmeCorp"],
    )
    assert merged["org"] == "MyOrg"


def test_intent_resolver_main_falls_back_gracefully_without_app_creds(tmp_path: Path, monkeypatch):
    """When GitHub App credentials are absent or AI fails, regex values are preserved."""
    out_file = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    monkeypatch.setenv("COMMENT_REST", "check MyOrg")
    monkeypatch.setenv("INPUT_ORG", "DefaultOrg")
    monkeypatch.setenv("INPUT_REPOS", "")
    monkeypatch.setenv("INPUT_LOOKBACK_DAYS", "30")
    monkeypatch.setenv("INPUT_INCLUDE_ARCHIVED", "false")
    monkeypatch.delenv("REPO360_APP_ID", raising=False)
    monkeypatch.delenv("REPO360_APP_PRIVATE_KEY", raising=False)

    rc = intent_main()
    assert rc == 0
    content = out_file.read_text(encoding="utf-8")
    assert "org=DefaultOrg\n" in content
    assert "lookback_days=30\n" in content
    assert "include_archived=false\n" in content
    assert "out_of_scope=false\n" in content


def test_intent_resolver_main_stops_on_out_of_scope_request(tmp_path: Path, monkeypatch):
    """When Copilot flags an out-of-scope request, out_of_scope=true and a boundary comment is written."""
    out_file = tmp_path / "github_output.txt"
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_file))
    monkeypatch.setenv("COMMENT_REST", "delete the main branch")
    monkeypatch.setenv("REPO360_COMMAND", "dora")
    monkeypatch.setenv("COMMENT_ACTOR", "alice")
    monkeypatch.setenv("REPO360_APP_ID", "123")
    monkeypatch.setenv("REPO360_APP_PRIVATE_KEY", "fake-key")

    with (
        patch("repo360.chatops.intent_resolver.GitHubAppAuth"),
        patch("repo360.chatops.intent_resolver.discover_accessible_repos", return_value={"MyOrg/repo360": {}}),
        patch(
            "repo360.chatops.intent_resolver._copilot_json",
            new=AsyncMock(
                return_value={
                    "orgs": [],
                    "repos": [],
                    "lookback_days": None,
                    "include_archived": False,
                    "unsupported_request_reason": "/dora only computes read-only delivery metrics and cannot delete branches.",
                }
            ),
        ),
    ):
        rc = intent_main()

    assert rc == 0
    assert "out_of_scope=true\n" in out_file.read_text(encoding="utf-8")
    summary_text = summary_file.read_text(encoding="utf-8")
    assert "Unsupported Request" in summary_text
    assert "cannot delete branches" in summary_text


def test_prioritize_repos_surfaces_mentioned_repo_beyond_100():
    """Repos mentioned in the prompt are surfaced even when the org has >100 repositories."""
    from repo360.chatops.intent_resolver import _prioritize_repos_for_prompt

    many_repos = [f"BigOrg/app-{i:03d}" for i in range(250)] + ["BigOrg/zeta-payments"]
    selected = _prioritize_repos_for_prompt(many_repos, "check zeta-payments last 30 days", limit=100)
    assert len(selected) == 100
    assert selected[0] == "BigOrg/zeta-payments"
