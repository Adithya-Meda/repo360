"""Unit tests for grounded workbook digest extraction and structured Markdown rendering."""

import json
from pathlib import Path

from openpyxl import Workbook, load_workbook

from repo360.chatops.summarize_with_copilot import (
    build_deterministic_summary_json,
    enrich_workbooks_with_copilot,
    extract_workbook_digest,
    format_ai_engine_label,
    render_structured_markdown,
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
    assert format_ai_engine_label("gemini", "gemini-2.5-flash") == "Google Gemini (`gemini-2.5-flash`)"
    assert format_ai_engine_label("anthropic", "claude-sonnet-4-5") == "Anthropic Claude (`claude-sonnet-4-5`)"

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
    assert "**Requested by:** `@alice`  |  **AI Engine:** Google Gemini (`gemini-2.5-flash`)" in md
    assert "**Artifact:** `repo360-audit-reports` *(available under Workflow Artifacts)*" in md

    det_json = build_deterministic_summary_json("### Workbook: a.xlsx\nRepositories Audited | 35\n")
    det_md = render_structured_markdown("audit", det_json, [], "", "repo360-audit-reports", ai_engine="Deterministic")
    assert "| Repositories Audited | 35 |" in det_md


def test_enrich_workbooks_with_copilot_replaces_placeholder(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "repo360_audit.xlsx"
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"
    ws_sum.append(["Status", "AI was not enabled for this run. Re-run with '--require-ai yes' to generate AI remediation suggestions."])
    ws_ai = wb.create_sheet("AI_Recommendations", index=1)
    ws_ai.append(["Priority", "Category", "Scope", "Finding", "Recommended Action", "Expected Impact"])
    ws_ai.append(["Low", "Info", "All", "AI was not enabled for this run.", "", ""])
    wb.save(xlsx_path)

    payload = {
        "scope_organization": "MyOrg",
        "scope_repositories": "10",
        "scope_window": "30 days",
        "scope_generated": "08-12-2026 12:00 UTC",
        "key_metrics": [],
        "top_risks": [],
        "recommended_actions": [],
        "workbook_recommendations": [
            {
                "priority": "High",
                "category": "Security",
                "scope": "MyOrg",
                "finding": "Push protection disabled on 8 repos",
                "recommended_action": "Enable secret scanning push protection",
                "expected_impact": "Prevents secret leaks",
            }
        ],
    }
    enrich_workbooks_with_copilot([xlsx_path], json.dumps(payload))

    updated = load_workbook(xlsx_path)
    try:
        assert "Top findings populated via GitHub Copilot" in updated["Executive Summary"].cell(1, 2).value
        assert updated["AI_Recommendations"].cell(2, 1).value == "High"
        assert updated["AI_Recommendations"].cell(2, 4).value == "Push protection disabled on 8 repos"
    finally:
        updated.close()
