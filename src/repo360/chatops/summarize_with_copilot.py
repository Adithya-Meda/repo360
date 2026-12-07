"""Summarize Repo360 Excel reports into a strict, grounded structure using GitHub Copilot SDK."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from openpyxl import load_workbook

MAX_SHEETS_PER_FILE = 4
MAX_ROWS_SUMMARY_SHEET = 50
MAX_ROWS_DETAIL_SHEET = 25
MAX_COLS_PER_ROW = 12

SUMMARY_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "scope_organization",
        "scope_repositories",
        "scope_window",
        "scope_generated",
        "key_metrics",
        "top_risks",
        "recommended_actions",
    ],
    "properties": {
        "scope_organization": {"type": "string"},
        "scope_repositories": {"type": "string"},
        "scope_window": {"type": "string"},
        "scope_generated": {"type": "string"},
        "key_metrics": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["metric", "value"],
                "properties": {
                    "metric": {"type": "string"},
                    "value": {"type": "string"},
                },
            },
        },
        "top_risks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "finding", "impact"],
                "properties": {
                    "severity": {"type": "string", "enum": ["Critical", "High", "Medium", "Low"]},
                    "finding": {"type": "string"},
                    "impact": {"type": "string"},
                },
            },
        },
        "recommended_actions": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


def extract_workbook_digest(output_dir: Path) -> str:
    """Extract a bounded, clean plain-text digest from generated .xlsx reports."""
    workbooks = sorted(output_dir.glob("*.xlsx"))
    if not workbooks:
        return "No .xlsx workbooks were generated in the output directory."

    sections: List[str] = []
    for wb_path in workbooks:
        wb = load_workbook(wb_path, read_only=True, data_only=True)
        try:
            sections.append(f"### Workbook: {wb_path.name}")
            for sheet_idx, sheet_name in enumerate(wb.sheetnames[:MAX_SHEETS_PER_FILE]):
                ws = wb[sheet_name]
                max_rows = MAX_ROWS_SUMMARY_SHEET if sheet_idx == 0 else MAX_ROWS_DETAIL_SHEET
                rows_preview: List[str] = []
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= max_rows:
                        break
                    cells = [
                        ("" if c is None else str(c).replace("\n", " ").strip()[:100])
                        for c in row[:MAX_COLS_PER_ROW]
                    ]
                    non_empty = [c for c in cells if c]
                    if non_empty:
                        rows_preview.append(" | ".join(non_empty))
                if rows_preview:
                    sections.append(f"**Sheet: {sheet_name}**\n" + "\n".join(rows_preview))
        finally:
            wb.close()

    return "\n\n".join(sections)


def _escape_md_cell(text: str) -> str:
    """Escape pipe characters and newlines so Markdown tables stay well-formed."""
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


SEVERITY_ICONS: Dict[str, str] = {
    "Critical": "🔴",
    "High": "🟠",
    "Medium": "🟡",
    "Low": "🟢",
}


def render_structured_markdown(
    command: str,
    raw_ai_output: str,
    workbooks: List[Path],
    run_url: str,
    artifact_name: str,
    actor: str = "",
) -> str:
    """Render Copilot JSON output into a uniform, structured GitHub Issue comment."""
    file_list = "\n".join(f"- `{p.name}`" for p in workbooks) or "- *(No files found)*"
    actor_line = f"**Requested by:** `@{actor}`\n\n" if actor else ""
    cleaned = raw_ai_output.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        return (
            f"## Repo360 `/{command}` Copilot Executive Summary\n\n"
            f"{actor_line}"
            f"{raw_ai_output.strip()}\n\n"
            f"---\n"
            f"### Generated Workbooks\n{file_list}\n\n"
            f"**Download Full `.xlsx` Artifact (`{artifact_name}`):** {run_url}\n"
        )

    org_val = _escape_md_cell(payload.get("scope_organization", ""))
    repos_val = _escape_md_cell(payload.get("scope_repositories", ""))
    win_val = _escape_md_cell(payload.get("scope_window", ""))
    gen_val = _escape_md_cell(payload.get("scope_generated", ""))
    scope_parts = [
        part
        for part in (
            f"**Organization:** {org_val}" if org_val else "",
            f"**Repositories:** {repos_val}" if repos_val else "",
            f"**Window:** {win_val}" if win_val else "",
            f"**Generated:** {gen_val}" if gen_val else "",
        )
        if part
    ]
    metrics = payload.get("key_metrics", []) or []
    risks = payload.get("top_risks", []) or []
    actions = payload.get("recommended_actions", []) or []
    if not metrics and not risks and not actions:
        raise RuntimeError(f"Copilot returned empty summary fields: {raw_ai_output[:300]}")

    lines: List[str] = [f"## 📊 Repo360 `/{command}` Copilot Executive Summary", ""]
    if actor:
        lines.extend([f"**Requested by:** `@{actor}`", ""])
    if scope_parts:
        lines.extend(["  |  ".join(scope_parts), ""])

    if metrics:
        lines.extend(["### 📈 Key Metrics", "| Metric | Value |", "| :--- | :--- |"])
        for item in metrics:
            m = _escape_md_cell(item.get("metric", ""))
            v = _escape_md_cell(item.get("value", ""))
            if m or v:
                lines.append(f"| {m} | {v} |")
        lines.append("")

    if risks:
        lines.extend(["### ⚠️ Top Risks & Opportunities", "| Severity | Finding | Impact |", "| :--- | :--- | :--- |"])
        for item in risks:
            sev = _escape_md_cell(item.get("severity", "Medium"))
            icon = SEVERITY_ICONS.get(sev, "🟡")
            fnd = _escape_md_cell(item.get("finding", ""))
            imp = _escape_md_cell(item.get("impact", ""))
            if fnd:
                lines.append(f"| {icon} **{sev}** | {fnd} | {imp} |")
        lines.append("")

    if actions:
        lines.append("### ✅ Recommended Next Actions *(Advisory)*")
        for idx, act in enumerate(actions, start=1):
            lines.append(f"{idx}. {_escape_md_cell(act)}")
        lines.append("")

    lines.extend(
        [
            "---",
            "### 📎 Generated Workbooks",
            file_list,
            "",
            f"**Download Full `.xlsx` Artifact (`{artifact_name}`):** {run_url}",
        ]
    )
    return "\n".join(lines).strip() + "\n"


async def generate_copilot_summary(command: str, digest: str, model: str) -> str:
    """Use github-copilot-sdk (GITHUB_TOKEN + copilot-requests: write) to produce a grounded JSON summary."""
    from copilot import CopilotClient, PermissionHandler  # type: ignore[import-not-found]
    from copilot.session_events import AssistantMessageData  # type: ignore[import-not-found]

    client = CopilotClient()
    await client.start()
    try:
        session_kwargs: Dict[str, Any] = {
            "streaming": False,
            "on_permission_request": PermissionHandler.approve_all,
            "available_tools": [],
        }
        if model.strip():
            session_kwargs["model"] = model.strip()
        session = await client.create_session(**session_kwargs)
        prompt = (
            f"You are a senior DevSecOps & Platform Engineering advisor.\n"
            f"A user ran `/{command}` via Repo360 ChatOps on a GitHub Issue.\n"
            f"Below is the extracted digest from the generated Excel report(s):\n\n"
            f"{digest[:14000]}\n\n"
            f"Return a JSON object matching the required schema.\n"
            f"STRICT GROUNDING RULES:\n"
            f"- Populate `scope_organization` (e.g. `EMU-Playground`), `scope_repositories` (e.g. `301`), `scope_window` (e.g. `30 days (03-11-2026 to 03-12-2026)` or `""` if none), and `scope_generated` (e.g. `03-12-2026 17:54 UTC`, without repeating the word `Generated`).\n"
            f"- Keep each finding, impact, and recommended action concise (1 short sentence).\n"
            f"- Every number, percentage, repository name, actor name, and sheet name MUST come verbatim from the digest above.\n"
            f"- Do NOT estimate, calculate unprinted counts, or invent facts not present in the digest.\n"
            f"- Do NOT use emojis.\n"
            f"- Do NOT state that AI insights were not enabled (you are the active Copilot AI engine)."
        )
        response = await session.send_and_wait(
            prompt,
            response_schema=SUMMARY_RESPONSE_SCHEMA,
            timeout=120.0,
        )
        if response is None:
            return ""
        if isinstance(response.data, AssistantMessageData):
            return (response.data.content or "").strip()
        return str(getattr(response.data, "content", "") or "").strip()
    finally:
        await client.stop()


def main() -> int:
    """Generate summary.md from Repo360 output using GitHub Copilot SDK."""
    command = os.environ.get("REPO360_COMMAND", "audit")
    output_dir = Path(os.environ.get("OUTPUT_DIR", "./repo360-output"))
    run_url = os.environ.get("RUN_URL", "")
    artifact_name = os.environ.get("ARTIFACT_NAME", "repo360-chatops-reports")
    model = os.environ.get("COPILOT_MODEL", "").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()
    summary_path = Path(os.environ.get("SUMMARY_PATH", "summary.md"))

    digest = extract_workbook_digest(output_dir)
    workbooks = sorted(output_dir.glob("*.xlsx"))

    ai_raw = asyncio.run(generate_copilot_summary(command, digest, model))
    if not ai_raw:
        raise RuntimeError("GitHub Copilot returned an empty summary.")

    markdown = render_structured_markdown(
        command=command,
        raw_ai_output=ai_raw,
        workbooks=workbooks,
        run_url=run_url,
        artifact_name=artifact_name,
        actor=actor,
    )
    summary_path.write_text(markdown, encoding="utf-8")
    print(f"Wrote {summary_path} ({len(markdown)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
