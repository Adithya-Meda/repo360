"""Unit tests for grounded workbook digest extraction and structured Markdown rendering."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openpyxl import Workbook, load_workbook

from repo360.chatops.summarize import (
    build_deterministic_summary_json,
    extract_workbook_digest,
    format_ai_engine_label,
    render_structured_markdown,
    run_cli_copilot_summary,
    sanitize_workbooks_for_chatops,
)


def test_extract_workbook_digest_omits_empty_cells(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Executive_Summary"
    ws.append(["Repositories Audited", 301, None, None])
    ws.append([None, None])
    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb.save(xlsx_path)

    digest = extract_workbook_digest(tmp_path)
    assert "repo360_audit.xlsx" in digest
    assert "Repositories Audited | 301" in digest
    assert "None" not in digest


def test_render_structured_markdown_from_json(tmp_path: Path) -> None:
    payload = {
        "scope_organization": "EMU-Playground",
        "scope_repositories": "301",
        "scope_window": "30 days",
        "scope_generated": "03-12-2026 17:34:56 UTC",
        "key_metrics": [
            {"metric": "Repositories Audited", "value": "301"},
            {"metric": "Overall Compliance Score", "value": "23.8%"},
        ],
        "top_risks": [
            {
                "severity": "Critical",
                "finding": "Secret Scanning Push Protection disabled org-wide",
                "impact": "301 repositories exposed",
            }
        ],
        "recommended_actions": [
            "Enable Secret Scanning Push Protection at the organization level."
        ],
    }
    md = render_structured_markdown(
        command="audit",
        raw_ai_output=json.dumps(payload),
        workbooks=[tmp_path / "repo360_audit.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/123",
        artifact_name="repo360-audit-run-123",
        actor="alice",
    )
    assert "## 📊 Repo360 `/audit` — Executive Summary" in md
    assert "**Requested by:** `@alice`" in md
    assert "**Organization:** EMU-Playground  |  **Repositories:** 301  |  **Window:** 30 days  |  **Generated:** 03-12-2026 17:34:56 UTC" in md
    assert "| Metric | Value |" in md
    assert "| Repositories Audited | 301 |" in md
    assert "| 🔴 **Critical** | Secret Scanning Push Protection disabled org-wide | 301 repositories exposed |" in md
    assert "1. Enable Secret Scanning Push Protection at the organization level." in md
    assert "`repo360_audit.xlsx`" in md
    assert "**AI Engine:** GitHub Copilot" in md


def test_format_ai_engine_label_and_workflow_target(tmp_path: Path) -> None:
    assert format_ai_engine_label("copilot") == "GitHub Copilot"
    assert format_ai_engine_label("gemini", "gemini-2.5-flash") == "Google Gemini"
    assert format_ai_engine_label("anthropic", "claude-sonnet-4-5") == "Anthropic Claude"

    payload = {
        "scope_organization": "MyOrg",
        "scope_repositories": "12",
        "scope_window": "30 days",
        "scope_generated": "07-12-2026 12:00 UTC",
        "key_metrics": [{"metric": "Repositories Audited", "value": "12"}],
        "top_risks": [],
        "recommended_actions": ["Enable push protection."],
    }
    md = render_structured_markdown(
        command="audit",
        raw_ai_output=json.dumps(payload),
        workbooks=[tmp_path / "repo360_audit.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/123",
        artifact_name="repo360-audit-reports",
        actor="alice",
        ai_engine=format_ai_engine_label("gemini", "gemini-2.5-flash"),
        summary_target="workflow",
    )
    assert "**Requested by:** `@alice`  |  **AI Engine:** Google Gemini" in md
    assert "**Artifact:** `repo360-audit-reports` *(available under Workflow Artifacts)*" in md

    det_json = build_deterministic_summary_json("### Workbook: a.xlsx\nRepositories Audited | 35\n")
    det_md = render_structured_markdown("audit", det_json, [], "", "repo360-audit-reports", ai_engine="Deterministic")
    assert "| Repositories Audited | 35 |" in det_md


def test_sanitize_workbooks_for_chatops_removes_ai_artifacts(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Executive_Summary"
    # Mirror real Executive_Summary layout starting at column B (col 2)
    ws_sum.cell(row=5, column=2, value="Audit Metric")
    ws_sum.cell(row=5, column=3, value="Value")
    ws_sum.cell(row=6, column=2, value="Repositories Audited")
    ws_sum.cell(row=6, column=3, value=36)
    ws_sum.cell(row=7, column=2, value="AI-Tailored Remediations Synthesized")
    ws_sum.cell(row=7, column=3, value=0)
    ws_sum.cell(row=10, column=2, value="AI Executive Risk & Governance")
    ws_sum.cell(row=11, column=2, value="AI was not enabled for this run. Re-run with '--require-ai yes'.")

    ws_ai = wb.create_sheet("AI_Recommendations", index=1)
    ws_ai.append(["Repository", "Finding"])
    ws_ai.append(["AI was not enabled for this run.", ""])

    ws_det = wb.create_sheet("Repo_Admin_Findings", index=2)
    ws_det.append(["Repository", "Status", "AI Security Advisory"])
    ws_det.append(["my-repo", "FAIL", "AI was not enabled for this run."])
    wb.save(xlsx_path)

    sanitize_workbooks_for_chatops([xlsx_path])

    updated = load_workbook(xlsx_path)
    try:
        assert "AI_Recommendations" not in updated.sheetnames
        assert updated["Executive_Summary"].cell(5, 2).value == "Audit Metric"
        assert updated["Executive_Summary"].cell(6, 2).value == "Repositories Audited"
        assert updated["Executive_Summary"].cell(6, 3).value == 36
        assert updated["Executive_Summary"].max_row == 6
        det_headers = [updated["Repo_Admin_Findings"].cell(1, c).value for c in range(1, updated["Repo_Admin_Findings"].max_column + 1)]
        assert det_headers == ["Repository", "Status"]
    finally:
        updated.close()


def test_run_cli_copilot_summary_writes_markdown_file(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb = Workbook()
    wb.active.append(["Repositories Audited", 5])
    wb.save(xlsx_path)

    payload = {
        "scope_organization": "MyOrg",
        "scope_repositories": "5",
        "scope_window": "30 days",
        "scope_generated": "08-12-2026 12:00 UTC",
        "key_metrics": [{"metric": "Repositories Audited", "value": "5"}],
        "top_risks": [],
        "recommended_actions": ["Enable CODEOWNERS."],
    }
    with (
        patch.dict(sys.modules, {"copilot": SimpleNamespace()}),
        patch("repo360.chatops.summarize._ensure_github_token_from_gh"),
        patch("repo360.chatops.summarize.ensure_copilot_cli", return_value="copilot"),
        patch("repo360.chatops.summarize.generate_copilot_summary", new=AsyncMock(return_value=json.dumps(payload))),
    ):
        out_wb = run_cli_copilot_summary("audit", tmp_path, model="gpt-4.1")

    assert out_wb == xlsx_path
    assert not (tmp_path / "repo360_audit_summary.md").exists()
    from openpyxl import load_workbook

    wb_after = load_workbook(xlsx_path)
    assert "AI Executive Summary" in wb_after.sheetnames
    wb_after.close()


def test_chatops_main_writes_ai_executive_summary_matching_cli(tmp_path: Path, monkeypatch) -> None:
    """Verify ChatOps main() writes 'AI Executive Summary' and preserves CLI-parity columns."""
    from repo360.chatops.summarize import main as summarize_main

    xlsx_path = tmp_path / "repo360_audit_20261208.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Executive_Summary"
    ws.append(["Repositories Audited", 10])
    ws_ai = wb.create_sheet("AI Recommendations", index=1)
    ws_ai.append(["Legacy"])
    ws_det = wb.create_sheet("Repo_Admin_Findings", index=2)
    ws_det.append(["Repository", "Status", "AI Security Advisory"])
    ws_det.append(["my-repo", "FAIL", "Enable branch protection."])
    wb.save(xlsx_path)

    summary_md = tmp_path / "summary.md"
    payload = {
        "scope_organization": "MyOrg",
        "scope_repositories": "10",
        "scope_window": "30 days",
        "scope_generated": "08-12-2026 12:00 UTC",
        "key_metrics": [{"metric": "Repositories Audited", "value": "10"}],
        "top_risks": [],
        "recommended_actions": ["Enable branch protection."],
    }

    monkeypatch.setenv("REPO360_COMMAND", "audit")
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))
    monkeypatch.setenv("SUMMARY_AI_MODE", "copilot")

    with patch("repo360.chatops.summarize.generate_copilot_summary", new=AsyncMock(return_value=json.dumps(payload))):
        rc = summarize_main()

    assert rc == 0
    assert summary_md.is_file()
    updated = load_workbook(xlsx_path)
    try:
        assert "AI Recommendations" not in updated.sheetnames
        assert "AI Executive Summary" in updated.sheetnames
        assert updated.sheetnames[1] == "AI Executive Summary"
        det_headers = [updated["Repo_Admin_Findings"].cell(1, c).value for c in range(1, updated["Repo_Admin_Findings"].max_column + 1)]
        assert det_headers == ["Repository", "Status", "AI Security Advisory"]
    finally:
        updated.close()


def test_chatops_main_falls_back_to_deterministic_without_failing(tmp_path: Path, monkeypatch) -> None:
    """Verify ChatOps main() falls back to deterministic summary when Copilot is unavailable."""
    from repo360.chatops.summarize import main as summarize_main

    xlsx_path = tmp_path / "repo360_audit_20261208.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Executive_Summary"
    ws.append(["Repositories Audited", 7])
    wb.save(xlsx_path)

    summary_md = tmp_path / "summary.md"
    monkeypatch.setenv("REPO360_COMMAND", "audit")
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))
    monkeypatch.setenv("SUMMARY_AI_MODE", "copilot")

    with patch("repo360.chatops.summarize.generate_copilot_summary", new=AsyncMock(side_effect=RuntimeError("No Copilot token"))):
        rc = summarize_main()

    assert rc == 0
    md_text = summary_md.read_text(encoding="utf-8")
    assert "Deterministic (No AI)" in md_text
    assert "| Repositories Audited | 7 |" in md_text

    updated = load_workbook(xlsx_path)
    try:
        assert "AI Executive Summary" in updated.sheetnames
        assert "Deterministic (No AI)" in str(updated["AI Executive Summary"]["A2"].value)
    finally:
        updated.close()


def test_write_summary_ignores_copilot_cli_tool_logs(tmp_path: Path) -> None:
    """Verify tool-call logs before JSON do not break parsing into 'Insight 1..10'."""
    from repo360.chatops.summarize import _write_summary_to_workbooks

    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb = Workbook()
    wb.active.append(["Repositories Audited", 36])
    wb.save(xlsx_path)

    noisy_stdout = (
        "• Read AppData\\Local\\Temp\\tmp123\\repo360_digest.txt\n"
        "$ Shell Read full high-level and fleet digest lines\n"
        "$p='C:\\Users\\adith\\AppData\\Local\\Temp\\tmp123\\repo360_digest.txt'; $l=Get-Content $p; $l[30]\n"
        '{"scope_organization":"Adithya-Meda","scope_repositories":"36","scope_window":"30 days",'
        '"scope_generated":"08-12-2026 19:13 IST","executive_overview":"36 repos audited.",'
        '"key_metrics":[{"metric":"Repositories Audited","value":"36"}],'
        '"top_risks":[{"severity":"High","finding":"Missing CODEOWNERS","impact":"35 repos"}],'
        '"recommended_actions":["Add CODEOWNERS."]}\n'
    )
    _write_summary_to_workbooks([xlsx_path], noisy_stdout, "GitHub Copilot")

    updated = load_workbook(xlsx_path)
    try:
        ws = updated["AI Executive Summary"]
        all_vals = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
        assert "Insight 1" not in all_vals
        assert "Shell Read" not in all_vals
        assert "Key Metrics" in all_vals
        assert "Repositories Audited" in all_vals
        assert "Missing CODEOWNERS" in all_vals
        assert "Add CODEOWNERS." in all_vals
    finally:
        updated.close()


def test_chatops_all_writes_per_workbook_ai_executive_summary(tmp_path: Path, monkeypatch) -> None:
    """Verify /all generates a tailored AI Executive Summary for each workbook, not just the latest."""
    from repo360.chatops.summarize import main as summarize_main

    wb_audit_path = tmp_path / "repo360_audit_20261208.xlsx"
    wb1 = Workbook()
    wb1.active.title = "Executive Summary"
    wb1.active.append(["Audit Metric", "Value"])
    wb1.active.append(["Total Findings Evaluated", 437])
    wb1.save(wb_audit_path)

    wb_bypass_path = tmp_path / "repo360_bypass_20261208.xlsx"
    wb2 = Workbook()
    wb2.active.title = "Executive Summary"
    wb2.active.append(["Metric", "Fleet Aggregate"])
    wb2.active.append(["Total Bypass Incidents", 367])
    wb2.save(wb_bypass_path)

    summary_md = tmp_path / "summary.md"
    monkeypatch.setenv("REPO360_COMMAND", "all")
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("SUMMARY_PATH", str(summary_md))
    monkeypatch.setenv("SUMMARY_AI_MODE", "copilot")

    async def fake_copilot(cmd: str, digest: str, model: str) -> str:
        del model
        if cmd == "audit" or "437" in digest:
            return json.dumps({
                "scope_organization": "Adithya-Meda",
                "scope_repositories": "36",
                "scope_window": "30 days",
                "scope_generated": "now",
                "executive_overview": "Audit summary only.",
                "key_metrics": [{"metric": "Total Findings Evaluated", "value": "437"}],
                "top_risks": [],
                "recommended_actions": ["Fix audit gaps."],
            })
        return json.dumps({
            "scope_organization": "Adithya-Meda",
            "scope_repositories": "36",
            "scope_window": "30 days",
            "scope_generated": "now",
            "executive_overview": "Bypass summary only.",
            "key_metrics": [{"metric": "Total Bypass Incidents", "value": "367"}],
            "top_risks": [],
            "recommended_actions": ["Review bypasses."],
        })

    with patch("repo360.chatops.summarize.generate_copilot_summary", new=AsyncMock(side_effect=fake_copilot)):
        rc = summarize_main()

    assert rc == 0
    u1 = load_workbook(wb_audit_path)
    u2 = load_workbook(wb_bypass_path)
    try:
        vals1 = "\n".join(str(c.value) for row in u1["AI Executive Summary"].iter_rows() for c in row if c.value is not None)
        vals2 = "\n".join(str(c.value) for row in u2["AI Executive Summary"].iter_rows() for c in row if c.value is not None)
        assert "Audit summary only." in vals1
        assert "Bypass summary only." not in vals1
        assert "Bypass summary only." in vals2
        assert "Audit summary only." not in vals2
    finally:
        u1.close()
        u2.close()


def test_render_structured_markdown_uses_requested_lookback_or_point_in_time(tmp_path: Path, monkeypatch) -> None:
    payload = {
        "scope_organization": "Adithya-Meda",
        "scope_repositories": "36",
        "scope_window": "Not reported in the digest.",
        "scope_generated": "08-12-2026 18:00 UTC",
        "key_metrics": [{"metric": "Repositories Audited", "value": "36"}],
        "top_risks": [],
        "recommended_actions": ["Enable CODEOWNERS."],
    }
    monkeypatch.setenv("REPO360_LOOKBACK_DAYS", "45")
    md_all = render_structured_markdown(
        command="all",
        raw_ai_output=json.dumps(payload),
        workbooks=[tmp_path / "repo360_audit.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/1",
        artifact_name="art",
    )
    assert "**Window:** Last 45 days" in md_all

    monkeypatch.delenv("REPO360_LOOKBACK_DAYS", raising=False)
    md_audit = render_structured_markdown(
        command="audit",
        raw_ai_output=json.dumps(payload),
        workbooks=[tmp_path / "repo360_audit.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/1",
        artifact_name="art",
    )
    assert "**Window:** Current snapshot" in md_audit

    finops_payload = dict(payload, scope_window="Billing period 12-2026 (current) and Year-to-Date (YTD)")
    md_finops = render_structured_markdown(
        command="finops",
        raw_ai_output=json.dumps(finops_payload),
        workbooks=[tmp_path / "repo360_finops.xlsx"],
        run_url="https://github.com/org/repo/actions/runs/1",
        artifact_name="art",
    )
    assert "**Window:** Current snapshot" in md_finops


def test_extract_workbook_digest_handles_empty_and_corrupt_files(tmp_path: Path) -> None:
    from repo360.chatops.summarize import extract_workbook_digest

    empty_msg = extract_workbook_digest(tmp_path, command="audit")
    assert "No .xlsx workbooks" in empty_msg

    bad_xlsx = tmp_path / "repo360_audit_bad.xlsx"
    bad_xlsx.write_text("not a real zip", encoding="utf-8")
    corrupt_msg = extract_workbook_digest(tmp_path, command="audit", target_workbook=bad_xlsx)
    assert "Unable to read workbook" in corrupt_msg
