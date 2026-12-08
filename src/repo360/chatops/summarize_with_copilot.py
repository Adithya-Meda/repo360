"""Summarize Repo360 Excel reports into a strict, grounded structure using GitHub Copilot SDK."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from openpyxl import load_workbook

from repo360.common.ai_sheet import render_ai_recommendations_sheet

MAX_SHEETS_PER_FILE = 4
MAX_ROWS_SUMMARY_SHEET = 50
MAX_ROWS_DETAIL_SHEET = 25
MAX_COLS_PER_ROW = 12

PROVIDER_DISPLAY_NAMES: Dict[str, str] = {
    "copilot": "GitHub Copilot",
    "gemini": "Google Gemini",
    "openai": "OpenAI",
    "azure": "Azure OpenAI",
    "anthropic": "Anthropic Claude",
    "none": "Deterministic (No AI)",
}


def format_ai_engine_label(provider: str, model: str = "") -> str:
    """Return a clean human-readable AI engine label (with optional model)."""
    key = (provider or "").strip().lower()
    display = PROVIDER_DISPLAY_NAMES.get(key, provider.strip().title() if provider.strip() else "AI")
    clean_model = (model or "").strip()
    return f"{display} (`{clean_model}`)" if clean_model else display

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
        "workbook_recommendations",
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
        "workbook_recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["priority", "category", "scope", "finding", "recommended_action", "expected_impact"],
                "properties": {
                    "priority": {"type": "string", "enum": ["High", "Medium", "Low"]},
                    "category": {"type": "string"},
                    "scope": {"type": "string"},
                    "finding": {"type": "string"},
                    "recommended_action": {"type": "string"},
                    "expected_impact": {"type": "string"},
                },
            },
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
    ai_engine: str = "GitHub Copilot",
    summary_target: str = "issue",
) -> str:
    """Render AI JSON output into a uniform, structured Markdown Executive Summary."""
    file_list = "\n".join(f"- `{p.name}`" for p in workbooks) or "- *(No files found)*"
    meta_parts = [
        part
        for part in (
            f"**Requested by:** `@{actor}`" if actor else "",
            f"**AI Engine:** {ai_engine}" if ai_engine else "",
        )
        if part
    ]
    meta_line = "  |  ".join(meta_parts)
    footer_line = (
        f"**Artifact:** `{artifact_name}` *(available under Workflow Artifacts)*"
        if summary_target == "workflow"
        else f"**Download Full `.xlsx` Artifact:** [{artifact_name}]({run_url})"
    )

    cleaned = raw_ai_output.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        meta_block = f"{meta_line}\n\n" if meta_line else ""
        return (
            f"## 📊 Repo360 `/{command}` — Executive Summary\n\n"
            f"{meta_block}"
            f"{raw_ai_output.strip()}\n\n"
            f"---\n"
            f"### 📎 Generated Workbooks\n{file_list}\n\n"
            f"{footer_line}\n"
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

    lines: List[str] = [f"## 📊 Repo360 `/{command}` — Executive Summary", ""]
    if meta_line:
        lines.extend([meta_line, ""])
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
            footer_line,
        ]
    )
    return "\n".join(lines).strip() + "\n"


def enrich_workbooks_with_copilot(workbooks: List[Path], raw_ai_output: str) -> None:
    """Populate the Top N Copilot findings into each `.xlsx` workbook's `AI Recommendations` sheet."""
    cleaned = (raw_ai_output or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        return
    if not isinstance(payload, dict):
        return

    recs = payload.get("workbook_recommendations") or []
    ai_rows: List[List[str]] = []
    for item in recs[:10]:
        if not isinstance(item, dict):
            continue
        ai_rows.append(
            [
                str(item.get("priority") or "Medium"),
                str(item.get("category") or "Governance"),
                str(item.get("scope") or "Organization / Repository"),
                str(item.get("finding") or ""),
                str(item.get("recommended_action") or ""),
                str(item.get("expected_impact") or ""),
            ]
        )
    if not ai_rows:
        for risk in (payload.get("top_risks") or [])[:8]:
            if not isinstance(risk, dict):
                continue
            sev = str(risk.get("severity") or "Medium")
            prio = "High" if sev in ("Critical", "High") else ("Low" if sev == "Low" else "Medium")
            ai_rows.append(
                [
                    prio,
                    "Governance & Security",
                    str(payload.get("scope_organization") or "Fleet Scope"),
                    str(risk.get("finding") or ""),
                    "Review and remediate in priority order.",
                    str(risk.get("impact") or ""),
                ]
            )
    if not ai_rows:
        return

    for wb_path in workbooks:
        if not wb_path.exists():
            continue
        wb = load_workbook(wb_path)
        try:
            ai_sheet_titles = ("AI Recommendations", "AI_Recommendations")
            for ai_title in ai_sheet_titles:
                if ai_title in wb.sheetnames:
                    idx = wb.sheetnames.index(ai_title)
                    del wb[ai_title]
                    render_ai_recommendations_sheet(wb, ai_rows, title=ai_title, index=idx)
            for ws in wb.worksheets:
                if ws.title in ai_sheet_titles:
                    continue
                for row in ws.iter_rows():
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.startswith("AI was not enabled for this run"):
                            cell.value = "Top findings populated via GitHub Copilot (see AI Recommendations sheet)."
            wb.save(wb_path)
        finally:
            wb.close()


def _build_summary_prompt(command: str, digest: str, include_schema: bool = False) -> str:
    example_shape = json.dumps(
        {
            "scope_organization": "OrgName",
            "scope_repositories": "42",
            "scope_window": "90 days",
            "scope_generated": "07-12-2026 12:00 UTC",
            "key_metrics": [{"metric": "Repositories Audited", "value": "42"}],
            "top_risks": [{"severity": "Critical", "finding": "Short finding", "impact": "Short impact"}],
            "recommended_actions": ["Short concrete action"],
        }
    )
    schema_note = (
        f"\nReturn ONLY a populated JSON object (NOT a JSON Schema) using this exact structure (no markdown fences):\n{example_shape}\n"
        if include_schema
        else "\nReturn a JSON object matching the required schema.\n"
    )
    return (
        f"You are a senior DevSecOps & Platform Engineering advisor.\n"
        f"A user ran `/{command}` via Repo360.\n"
        f"Below is the extracted digest from the generated Excel report(s):\n\n"
        f"{digest[:14000]}\n"
        f"{schema_note}"
        f"STRICT GROUNDING RULES:\n"
        f"- Populate `scope_organization` (e.g. `MyOrg`), `scope_repositories` (e.g. `42`), `scope_window` (e.g. `30 days` or `""` if none), and `scope_generated` (timestamp without repeating the word `Generated`).\n"
        f"- Populate `workbook_recommendations` with the Top 5 to 8 prioritized findings from the digest (concise `category`, `scope`, `finding`, `recommended_action`, and `expected_impact`).\n"
        f"- Keep each finding, impact, and recommended action concise (1 short sentence).\n"
        f"- Every number, percentage, repository name, actor name, and sheet name MUST come verbatim from the digest above.\n"
        f"- Do NOT estimate, calculate unprinted counts, or invent facts not present in the digest.\n"
        f"- Do NOT use emojis.\n"
        f"- Do NOT state that AI insights were not enabled."
    )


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
        prompt = _build_summary_prompt(command, digest, include_schema=False)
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


def generate_external_ai_summary(
    command: str,
    digest: str,
    api_key: str,
    model: str,
    provider: str,
) -> tuple[str, str]:
    """Use Repo360 AIEngine (Gemini/OpenAI/Anthropic) to produce a grounded JSON summary."""
    from repo360.ai.engine import AIEngine

    engine = AIEngine(api_key=api_key, model_name=model, provider=provider or "auto", enabled=True)
    if not engine.is_available():
        raise RuntimeError(engine.init_error or "External AI engine is not configured.")
    prompt = _build_summary_prompt(command, digest, include_schema=True)
    raw = (engine._generate_text(prompt) or "").strip()  # noqa: SLF001
    if not raw:
        raise RuntimeError(f"External AI ({engine.provider}) returned an empty summary.")
    return raw, format_ai_engine_label(engine.provider, engine.model_name)


def build_deterministic_summary_json(digest: str) -> str:
    """Build a compact grounded JSON summary from the workbook digest when external AI is rate-limited."""
    metrics: List[Dict[str, str]] = []
    for line in digest.splitlines():
        if " | " in line and not line.startswith("#") and len(metrics) < 8:
            parts = [p.strip() for p in line.split(" | ", 1)]
            if parts[0] and parts[1] and len(parts[0]) <= 60:
                metrics.append({"metric": parts[0], "value": parts[1][:80]})
    return json.dumps(
        {
            "scope_organization": "",
            "scope_repositories": "",
            "scope_window": "",
            "scope_generated": "",
            "key_metrics": metrics or [{"metric": "Digest Status", "value": "Generated (.xlsx attached)"}],
            "top_risks": [],
            "recommended_actions": [
                "Download the attached .xlsx workbook for complete repository-level findings and remediation details."
            ],
        }
    )


def main() -> int:
    """Generate summary.md from Repo360 output using GitHub Copilot or an external AI provider."""
    command = os.environ.get("REPO360_COMMAND", "audit")
    output_dir = Path(os.environ.get("OUTPUT_DIR", "./repo360-output"))
    run_url = os.environ.get("RUN_URL", "")
    artifact_name = os.environ.get("ARTIFACT_NAME", "repo360-chatops-reports")
    copilot_model = os.environ.get("COPILOT_MODEL", "").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()
    ai_mode = os.environ.get("SUMMARY_AI_MODE", "copilot").strip().lower()
    summary_target = os.environ.get("SUMMARY_TARGET", "issue").strip().lower()
    summary_path = Path(os.environ.get("SUMMARY_PATH", "summary.md"))

    digest = extract_workbook_digest(output_dir)
    workbooks = sorted(output_dir.glob("*.xlsx"))

    if ai_mode == "external":
        ai_api_key = os.environ.get("AI_API_KEY", "").strip()
        ai_model = os.environ.get("AI_MODEL", "").strip()
        ai_provider = os.environ.get("AI_PROVIDER", "auto").strip()
        try:
            ai_raw, ai_engine = generate_external_ai_summary(
                command=command,
                digest=digest,
                api_key=ai_api_key,
                model=ai_model,
                provider=ai_provider,
            )
            markdown = render_structured_markdown(
                command=command,
                raw_ai_output=ai_raw,
                workbooks=workbooks,
                run_url=run_url,
                artifact_name=artifact_name,
                actor=actor,
                ai_engine=ai_engine,
                summary_target=summary_target,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::External AI summary unavailable ({exc}); using deterministic summary.")
            ai_raw = build_deterministic_summary_json(digest)
            base_label = format_ai_engine_label(ai_provider or "auto", ai_model)
            ai_engine = f"{base_label} *(rate-limited / deterministic fallback)*"
            markdown = render_structured_markdown(
                command=command,
                raw_ai_output=ai_raw,
                workbooks=workbooks,
                run_url=run_url,
                artifact_name=artifact_name,
                actor=actor,
                ai_engine=ai_engine,
                summary_target=summary_target,
            )
    else:
        ai_raw = asyncio.run(generate_copilot_summary(command, digest, copilot_model))
        if not ai_raw:
            raise RuntimeError("GitHub Copilot returned an empty summary.")
        ai_engine = format_ai_engine_label("copilot", copilot_model)
        enrich_workbooks_with_copilot(workbooks, ai_raw)
        markdown = render_structured_markdown(
            command=command,
            raw_ai_output=ai_raw,
            workbooks=workbooks,
            run_url=run_url,
            artifact_name=artifact_name,
            actor=actor,
            ai_engine=ai_engine,
            summary_target=summary_target,
        )
    summary_path.write_text(markdown, encoding="utf-8")
    print(f"Wrote {summary_path} ({len(markdown)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
