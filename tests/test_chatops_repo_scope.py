"""Unit tests for ChatOps repository scope access verification and filtering."""

from pathlib import Path
from unittest.mock import patch

from repo360.chatops.repo_scope import (
    evaluate_repo_scope,
    main as repo_scope_main,
    render_no_access_warning,
    repo_matches_filter,
)


def test_repo_matches_filter() -> None:
    assert repo_matches_filter("Adithya-Meda", "repo360", "") is True
    assert repo_matches_filter("Adithya-Meda", "repo360", "Adithya-Meda/repo360") is True
    assert repo_matches_filter("Adithya-Meda", "other", "Adithya-Meda/repo360") is False
    assert repo_matches_filter("Adithya-Meda", "repo360", "repo360,wisebizops") is True
    assert repo_matches_filter("Adithya-Meda", "demo", "repo360,wisebizops") is False


def test_evaluate_repo_scope_splits_accessible_and_missing() -> None:
    accessible_map = {
        "Adithya-Meda/repo360": {"installation_id": 1},
        "Adithya-Meda/wisebizops": {"installation_id": 1},
    }
    acc, miss = evaluate_repo_scope(
        ["Adithya-Meda/repo360", "other-org/secret-repo"],
        accessible_map,
    )
    assert acc == ["Adithya-Meda/repo360"]
    assert miss == ["other-org/secret-repo"]


def test_repo_scope_main_writes_warning_when_no_access(tmp_path: Path, monkeypatch) -> None:
    gh_out = tmp_path / "github_output.txt"
    summary_md = tmp_path / "summary.md"

    monkeypatch.setenv("INPUT_REPOS", "other-org/no-access-repo")
    monkeypatch.setenv("INPUT_ORG", "other-org")
    monkeypatch.setenv("REPO360_COMMAND", "audit")
    monkeypatch.setenv("COMMENT_ACTOR", "alice")
    monkeypatch.setenv("REPO360_APP_ID", "123")
    monkeypatch.setenv("REPO360_APP_PRIVATE_KEY", "fake-key")
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))

    with (
        patch("repo360.chatops.repo_scope.GitHubAppAuth"),
        patch("repo360.chatops.repo_scope.discover_accessible_repos", return_value={"Adithya-Meda/repo360": {}}),
    ):
        rc = repo_scope_main()

    assert rc == 0
    out_text = gh_out.read_text(encoding="utf-8")
    assert "has_access=false" in out_text
    assert "missing_repos=other-org/no-access-repo" in out_text
    warn_text = summary_md.read_text(encoding="utf-8")
    assert "does not have access" in warn_text
    assert "other-org/no-access-repo" in warn_text


def test_render_no_access_warning_contains_repos() -> None:
    msg = render_no_access_warning("dora", ["org/missing-a", "org/missing-b"], actor="alice")
    assert "`org/missing-a`" in msg
    assert "`org/missing-b`" in msg
    assert "`@alice`" in msg


def test_repo_scope_main_stops_on_misspelled_single_org(tmp_path: Path, monkeypatch) -> None:
    gh_out = tmp_path / "github_output.txt"
    summary_md = tmp_path / "summary.md"

    monkeypatch.setenv("INPUT_REPOS", "")
    monkeypatch.setenv("INPUT_ORG", "FakeOrg")
    monkeypatch.setenv("REPO360_COMMAND", "bypass")
    monkeypatch.setenv("COMMENT_ACTOR", "alice")
    monkeypatch.setenv("REPO360_APP_ID", "123")
    monkeypatch.setenv("REPO360_APP_PRIVATE_KEY", "fake-key")
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))

    with (
        patch("repo360.chatops.repo_scope.GitHubAppAuth"),
        patch("repo360.chatops.repo_scope.discover_accessible_repos", return_value={"Adithya-Meda/repo360": {}}),
    ):
        rc = repo_scope_main()

    assert rc == 0
    out_text = gh_out.read_text(encoding="utf-8")
    assert "has_access=false" in out_text
    assert "missing_orgs=FakeOrg" in out_text
    warn_text = summary_md.read_text(encoding="utf-8")
    assert "Organization Access Warning" in warn_text
    assert "`FakeOrg`" in warn_text


def test_repo_scope_main_continues_on_valid_org_when_one_org_misspelled(tmp_path: Path, monkeypatch) -> None:
    gh_out = tmp_path / "github_output.txt"
    summary_md = tmp_path / "summary.md"

    monkeypatch.setenv("INPUT_REPOS", "")
    monkeypatch.setenv("INPUT_ORG", "Adithya-Meda,FakeOrg")
    monkeypatch.setenv("REPO360_COMMAND", "bypass")
    monkeypatch.setenv("COMMENT_ACTOR", "alice")
    monkeypatch.setenv("REPO360_APP_ID", "123")
    monkeypatch.setenv("REPO360_APP_PRIVATE_KEY", "fake-key")
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))

    with (
        patch("repo360.chatops.repo_scope.GitHubAppAuth"),
        patch("repo360.chatops.repo_scope.discover_accessible_repos", return_value={"Adithya-Meda/repo360": {}}),
    ):
        rc = repo_scope_main()

    assert rc == 0
    out_text = gh_out.read_text(encoding="utf-8")
    assert "has_access=true" in out_text
    assert "accessible_orgs=Adithya-Meda" in out_text
    assert "missing_orgs=FakeOrg" in out_text
    assert not summary_md.exists()
