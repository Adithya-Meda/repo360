"""Unit tests for grounded workbook digest extraction and structured Markdown rendering."""

import json
from pathlib import Path

from openpyxl import Workbook

from repo360.chatops.summarize_with_copilot import extract_workbook_digest, render_structured_markdown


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
    assert "## 📊 Repo360 `/audit` Copilot Executive Summary" in md
    assert "**Requested by:** `@alice`" in md
    assert "**Organization:** EMU-Playground  |  **Repositories:** 301  |  **Window:** 30 days  |  **Generated:** 03-12-2026 17:34:56 UTC" in md
    assert "| Metric | Value |" in md
    assert "| Repositories Audited | 301 |" in md
    assert "| 🔴 **Critical** | Secret Scanning Push Protection disabled org-wide | 301 repositories exposed |" in md
    assert "1. Enable Secret Scanning Push Protection at the organization level." in md
    assert "`repo360_audit.xlsx`" in md
