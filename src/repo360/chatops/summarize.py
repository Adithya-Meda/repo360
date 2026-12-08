"""Summarize Repo360 Excel reports into a strict, grounded structure using GitHub Copilot SDK."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from openpyxl import load_workbook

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
    """Return a clean human-readable AI engine provider label."""
    del model
    key = (provider or "").strip().lower()
    return PROVIDER_DISPLAY_NAMES.get(key, provider.strip().title() if provider.strip() else "AI")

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
    """Extract a bounded, clean plain-text digest from the latest generated .xlsx report."""
    workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]
    if not workbooks:
        return "No .xlsx workbooks were generated in the output directory."

    latest_wb = max(workbooks, key=lambda p: p.stat().st_mtime)
    sections: List[str] = []
    for wb_path in [latest_wb]:
        try:
            wb = load_workbook(wb_path, read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            sections.append(f"### Workbook: {wb_path.name}\n(Unable to read workbook: {exc})")
            continue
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
    if summary_target == "cli":
        footer_line = f"**Workbooks:** {len(workbooks)} file(s) in `{workbooks[0].parent}`" if workbooks else ""
    elif summary_target == "workflow":
        footer_line = f"**Artifact:** `{artifact_name}` *(available under Workflow Artifacts)*"
    else:
        footer_line = f"**Download Full `.xlsx` Artifact:** [{artifact_name}]({run_url})"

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

    if run_url or footer_line:
        lines.extend(
            [
                "---",
                "### 📎 Generated Workbooks",
                file_list,
            ]
        )
        if footer_line:
            lines.extend(["", footer_line])
    return "\n".join(lines).strip() + "\n"


def sanitize_workbooks_for_chatops(workbooks: List[Path]) -> None:
    """Remove AI_Recommendations sheets, AI placeholder columns, and AI-disabled rows from ChatOps .xlsx files."""
    ai_sheet_titles = ("AI Recommendations", "AI_Recommendations")
    ai_row_markers = (
        "AI was not enabled for this run",
        "AI-Tailored Remediations Synthesized",
        "AI Flow Advisory",
        "AI Remediation Engine",
        "AI Executive Risk & Governance",
    )
    ai_col_prefixes = ("AI ", "AI-")

    for wb_path in workbooks:
        if not wb_path.exists():
            continue
        wb = load_workbook(wb_path)
        try:
            for ai_title in ai_sheet_titles:
                if ai_title in wb.sheetnames and len(wb.sheetnames) > 1:
                    del wb[ai_title]

            for ws in wb.worksheets:
                # 1. Delete rows referencing disabled AI (bottom-to-top, before any column edits)
                rows_to_delete: List[int] = []
                for row_idx in range(1, ws.max_row + 1):
                    row_vals = [str(ws.cell(row=row_idx, column=c).value or "") for c in range(1, min(ws.max_column, 6) + 1)]
                    if any(marker in val for val in row_vals for marker in ai_row_markers):
                        rows_to_delete.append(row_idx)
                for row_idx in reversed(rows_to_delete):
                    for m_range in list(ws.merged_cells.ranges):
                        if m_range.min_row <= row_idx <= m_range.max_row:
                            ws.unmerge_cells(str(m_range))
                    ws.delete_rows(row_idx, 1)

                # 2. Delete ONLY tabular columns whose header explicitly starts with "AI " or "AI-"
                cols_to_delete: List[int] = []
                for col_idx in range(1, ws.max_column + 1):
                    header_val = str(ws.cell(row=1, column=col_idx).value or "").strip()
                    if header_val.startswith(ai_col_prefixes):
                        cols_to_delete.append(col_idx)
                for col_idx in reversed(cols_to_delete):
                    ws.delete_cols(col_idx, 1)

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
        f"- Keep each finding, impact, and recommended action concise (1 short sentence).\n"
        f"- Every number, percentage, repository name, actor name, and sheet name MUST come verbatim from the digest above.\n"
        f"- Do NOT estimate, calculate unprinted counts, or invent facts not present in the digest.\n"
        f"- Do NOT use emojis.\n"
        f"- Do NOT state that AI insights were not enabled."
    )


def ensure_copilot_cli() -> Optional[str]:
    """Ensure the `@github/copilot` npm package CLI is available on PATH or in `~/.repo360/tools`."""
    existing = shutil.which("copilot")
    if existing:
        return existing

    tools_dir = Path.home() / ".repo360" / "tools"
    bin_dir = tools_dir / "node_modules" / ".bin"
    candidates = ("copilot.cmd", "copilot.exe", "copilot") if os.name == "nt" else ("copilot",)
    for name in candidates:
        local_bin = bin_dir / name
        if local_bin.is_file():
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
            return str(local_bin)

    npm_cmd = shutil.which("npm")
    if not npm_cmd:
        print(
            "[WARN] The @github/copilot npm package is required for Copilot summaries. "
            "Install Node.js (npm) or run: npm install -g @github/copilot"
        )
        return None

    tools_dir.mkdir(parents=True, exist_ok=True)
    print(f"Installing @github/copilot npm package into {tools_dir}...")
    try:
        subprocess.run(  # noqa: S603
            [npm_cmd, "install", "--prefix", str(tools_dir), "@github/copilot", "--no-audit", "--no-fund"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=180,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"[WARN] Failed to auto-install @github/copilot npm package ({exc}). Run: npm install -g @github/copilot")
        return None

    for name in candidates:
        local_bin = bin_dir / name
        if local_bin.is_file():
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
            print(f"Installed @github/copilot npm package at {local_bin}.")
            return str(local_bin)
    return None


def _ensure_github_token_from_gh() -> None:
    """Populate GITHUB_TOKEN from `gh auth token` if no token env var is set."""
    if os.environ.get("GITHUB_TOKEN", "").strip() or os.environ.get("GH_TOKEN", "").strip():
        return
    gh_cmd = shutil.which("gh")
    if not gh_cmd:
        return
    try:
        proc = subprocess.run(  # noqa: S603
            [gh_cmd, "auth", "token"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        tok = (proc.stdout or "").strip()
        if tok:
            os.environ["GITHUB_TOKEN"] = tok
    except (subprocess.SubprocessError, OSError):
        pass


def _generate_copilot_summary_via_cli(cli_path: str, prompt: str, model: str = "") -> str:
    """Invoke `copilot -p` directly with a single-line prompt, safely handling Windows shell characters."""
    single_line_prompt = " ".join(prompt.split())[:7000]
    env = os.environ.copy()
    if sys.platform == "win32":
        if cli_path.lower().endswith((".cmd", ".bat")):
            ps1_sibling = Path(cli_path).with_suffix(".ps1")
            if ps1_sibling.is_file():
                cli_path = str(ps1_sibling)
        env["REPO360_COPILOT_PROMPT"] = single_line_prompt.replace('"', "'")
        ps_cmd = f'& \'{cli_path}\' -p "$env:REPO360_COPILOT_PROMPT"'
        if model.strip():
            ps_cmd += f" --model '{model.strip()}'"
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd]
    else:
        cmd = [cli_path, "-p", single_line_prompt]
        if model.strip():
            cmd.extend(["--model", model.strip()])
    proc = subprocess.run(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        raise RuntimeError(f"copilot CLI failed: {err}")
    return (proc.stdout or "").strip()


async def generate_copilot_summary(command: str, digest: str, model: str) -> str:
    """Use github-copilot-sdk (or `copilot -p` CLI on Windows) to produce a grounded JSON summary."""
    from copilot import CopilotClient, PermissionHandler  # type: ignore[import-not-found]
    from copilot.session_events import AssistantMessageData  # type: ignore[import-not-found]

    cli_path = ensure_copilot_cli()
    if sys.platform == "win32" and cli_path:
        fallback_prompt = _build_summary_prompt(command, digest, include_schema=True)
        return _generate_copilot_summary_via_cli(cli_path, fallback_prompt, model)
    try:
        client = CopilotClient({"cli_path": cli_path}) if cli_path else CopilotClient()
    except TypeError:
        client = CopilotClient()
    try:
        await client.start()
    except Exception:
        if cli_path:
            fallback_prompt = _build_summary_prompt(command, digest, include_schema=True)
            return _generate_copilot_summary_via_cli(cli_path, fallback_prompt, model)
        raise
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
        try:
            response = await session.send_and_wait(
                prompt,
                response_schema=SUMMARY_RESPONSE_SCHEMA,
                timeout=120.0,
            )
        except Exception:
            fallback_prompt = _build_summary_prompt(command, digest, include_schema=True)
            response = await session.send_and_wait(
                fallback_prompt,
                timeout=120.0,
            )
        if response is None:
            return ""
        if isinstance(response.data, AssistantMessageData):
            return (response.data.content or "").strip()
        return str(getattr(response.data, "content", "") or "").strip()
    finally:
        try:
            await client.stop()
        except Exception:  # noqa: BLE001
            pass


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


def _write_summary_to_workbooks(
    workbooks: List[Path],
    raw_ai_output: str,
    ai_engine: str,
) -> List[Path]:
    """Write the structured AI Executive Summary directly into each generated .xlsx workbook."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    parsed: Optional[Dict[str, Any]] = None
    cleaned = (raw_ai_output or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        candidate = json.loads(cleaned)
        if isinstance(candidate, dict):
            parsed = candidate
    except (json.JSONDecodeError, TypeError):
        start_brace = cleaned.find("{")
        end_brace = cleaned.rfind("}")
        if start_brace != -1 and end_brace > start_brace:
            try:
                candidate = json.loads(cleaned[start_brace : end_brace + 1])
                if isinstance(candidate, dict):
                    parsed = candidate
            except (json.JSONDecodeError, TypeError):
                parsed = None

    updated: List[Path] = []
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F497D")
    zebra_fill = PatternFill("solid", fgColor="F7F9FC")
    section_font = Font(name="Calibri", size=11, bold=True, color="1F497D")
    body_font = Font(name="Calibri", size=10)
    bold_body = Font(name="Calibri", size=10, bold=True)
    wrap_top = Alignment(vertical="top", wrap_text=True)
    thin_side = Side(style="thin", color="D9D9D9")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    def _coerce_num(val: Any) -> Any:
        s = str(val).strip()
        if s.isdigit():
            return int(s)
        return s

    for wb_path in workbooks:
        if not wb_path.is_file():
            continue
        try:
            wb = load_workbook(wb_path)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] Could not update workbook {wb_path.name} ({exc}).")
            continue
        try:
            sheet_name = "AI Executive Summary"
            if "AI Recommendations" in wb.sheetnames:
                del wb["AI Recommendations"]
            if sheet_name in wb.sheetnames:
                del wb[sheet_name]
            ws = wb.create_sheet(sheet_name, index=1 if wb.sheetnames else 0)
            ws.sheet_view.showGridLines = False

            ws.cell(row=1, column=1, value="AI Executive Summary").font = Font(name="Calibri", size=14, bold=True, color="1F497D")
            ws.cell(row=2, column=1, value="AI Engine").font = section_font
            ws.cell(row=2, column=2, value=ai_engine).font = body_font

            row_idx = 4
            if parsed:
                ws.cell(row=row_idx, column=1, value="Key Metrics").font = section_font
                row_idx += 1
                for col, h in enumerate(("Metric", "Value"), start=1):
                    c = ws.cell(row=row_idx, column=col, value=h)
                    c.font = header_font
                    c.fill = header_fill
                    c.border = cell_border
                row_idx += 1
                for idx, item in enumerate(parsed.get("key_metrics") or []):
                    c1 = ws.cell(row=row_idx, column=1, value=str(item.get("metric", "")))
                    c2 = ws.cell(row=row_idx, column=2, value=_coerce_num(item.get("value", "")))
                    for c in (c1, c2):
                        c.font = body_font
                        c.alignment = wrap_top
                        c.border = cell_border
                        if idx % 2 == 1:
                            c.fill = zebra_fill
                    row_idx += 1

                row_idx += 1
                ws.cell(row=row_idx, column=1, value="Top Risks & Findings").font = section_font
                row_idx += 1
                for col, h in enumerate(("Severity", "Finding", "Impact"), start=1):
                    c = ws.cell(row=row_idx, column=col, value=h)
                    c.font = header_font
                    c.fill = header_fill
                    c.border = cell_border
                row_idx += 1
                for idx, item in enumerate(parsed.get("top_risks") or []):
                    finding = str(item.get("finding", ""))
                    impact = str(item.get("impact", ""))
                    c1 = ws.cell(row=row_idx, column=1, value=str(item.get("severity", "")))
                    c2 = ws.cell(row=row_idx, column=2, value=finding)
                    c3 = ws.cell(row=row_idx, column=3, value=impact)
                    c1.font = bold_body
                    c2.font = body_font
                    c3.font = body_font
                    for c in (c1, c2, c3):
                        c.alignment = wrap_top
                        c.border = cell_border
                        if idx % 2 == 1:
                            c.fill = zebra_fill
                    ws.row_dimensions[row_idx].height = max(22, 16 * max(1, (max(len(finding), len(impact)) // 52) + 1))
                    row_idx += 1

                row_idx += 1
                ws.cell(row=row_idx, column=1, value="Recommended Remediations").font = section_font
                row_idx += 1
                for col, h in enumerate(("#", "Recommended Action"), start=1):
                    c = ws.cell(row=row_idx, column=col, value=h)
                    c.font = header_font
                    c.fill = header_fill
                    c.border = cell_border
                row_idx += 1
                for idx, action in enumerate(parsed.get("recommended_actions") or [], start=1):
                    action_str = str(action)
                    c1 = ws.cell(row=row_idx, column=1, value=idx)
                    c2 = ws.cell(row=row_idx, column=2, value=action_str)
                    c1.font = bold_body
                    c2.font = body_font
                    for c in (c1, c2):
                        c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                        c.border = cell_border
                        if idx % 2 == 0:
                            c.fill = zebra_fill
                    ws.row_dimensions[row_idx].height = max(22, 16 * max(1, (len(action_str) // 58) + 1))
                    row_idx += 1
            else:
                lines = [ln.rstrip() for ln in cleaned.splitlines()]
                i = 0
                while i < len(lines):
                    ln = lines[i].strip()
                    if not ln:
                        i += 1
                        continue
                    if ln.startswith("#"):
                        title_txt = ln.lstrip("#").strip().replace("**", "")
                        ws.cell(row=row_idx, column=1, value=title_txt).font = section_font
                        row_idx += 1
                        i += 1
                        continue
                    if ln.startswith("|") and "|" in ln[1:]:
                        table_rows: List[List[str]] = []
                        while i < len(lines) and lines[i].strip().startswith("|"):
                            raw_cells = [c.strip().strip("`").replace("**", "") for c in lines[i].strip().strip("|").split("|")]
                            if not all(set(c) <= {"-", ":", " "} for c in raw_cells):
                                table_rows.append(raw_cells)
                            i += 1
                        if table_rows:
                            for col, h in enumerate(table_rows[0], start=1):
                                c = ws.cell(row=row_idx, column=col, value=h)
                                c.font = header_font
                                c.fill = header_fill
                                c.border = cell_border
                            row_idx += 1
                            for r_i, r_vals in enumerate(table_rows[1:]):
                                max_len = 1
                                for col, val in enumerate(r_vals, start=1):
                                    c = ws.cell(row=row_idx, column=col, value=_coerce_num(val))
                                    c.font = body_font
                                    c.alignment = wrap_top
                                    c.border = cell_border
                                    if r_i % 2 == 1:
                                        c.fill = zebra_fill
                                    max_len = max(max_len, len(val))
                                ws.row_dimensions[row_idx].height = max(22, 16 * max(1, (max_len // 52) + 1))
                                row_idx += 1
                            row_idx += 1
                        continue
                    clean_ln = ln.replace("**", "").strip()
                    c = ws.cell(row=row_idx, column=1, value=clean_ln)
                    c.font = body_font
                    c.alignment = wrap_top
                    ws.row_dimensions[row_idx].height = max(20, 16 * max(1, (len(clean_ln) // 80) + 1))
                    row_idx += 1
                    i += 1

            ws.column_dimensions["A"].width = 24
            ws.column_dimensions["B"].width = 62
            ws.column_dimensions["C"].width = 54
            ws.column_dimensions["D"].width = 54
            wb.save(wb_path)
            updated.append(wb_path)
        finally:
            wb.close()
    return updated


def run_cli_copilot_summary(command: str, output_dir: Path, model: str = "") -> Optional[Path]:
    """Generate and print a Copilot Executive Summary for a local CLI scan."""
    try:
        import copilot  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        print(
            "[WARN] --copilot-summary requires github-copilot-sdk. "
            "Install with: pip install github-copilot-sdk (and ensure @github/copilot npm package is installed)."
        )
        return None

    _ensure_github_token_from_gh()
    if not ensure_copilot_cli():
        return None

    digest = extract_workbook_digest(output_dir)
    workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]
    print("Generating AI Executive Summary via GitHub Copilot...")
    try:
        ai_raw = asyncio.run(generate_copilot_summary(command, digest, model))
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Copilot Executive Summary skipped ({exc}).")
        return None
    if not ai_raw:
        print("[WARN] GitHub Copilot returned an empty summary.")
        return None

    ai_label = format_ai_engine_label("copilot", model)
    _write_summary_to_workbooks(
        [max(workbooks, key=lambda p: p.stat().st_mtime)] if workbooks else [],
        ai_raw,
        ai_label,
    )
    print(f"\033[92m\033[1m[SUCCESS] AI Executive Summary completed ({ai_label}).\033[0m")
    return workbooks[-1] if workbooks else None


def run_cli_external_ai_summary(command: str, output_dir: Path) -> Optional[Path]:
    """Generate and print an External AI Executive Summary for a local CLI scan."""
    from repo360.credentials import resolve_runtime_credentials

    creds = resolve_runtime_credentials()
    provider = str(creds.get("llm_provider") or "").strip().lower()
    model = str(creds.get("llm_model") or "").strip()
    api_key = str(creds.get("llm_api_key") or "").strip()

    digest = extract_workbook_digest(output_dir)
    workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]
    provider_display = format_ai_engine_label(provider)
    print(f"Generating AI Executive Summary via {provider_display}...")
    try:
        ai_raw, ai_engine_label = generate_external_ai_summary(
            command=command,
            digest=digest,
            api_key=api_key,
            model=model,
            provider=provider,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] External AI Executive Summary skipped ({exc}).")
        return None

    _write_summary_to_workbooks(
        [max(workbooks, key=lambda p: p.stat().st_mtime)] if workbooks else [],
        ai_raw,
        ai_engine_label,
    )
    print(f"\033[92m\033[1m[SUCCESS] AI Executive Summary completed ({ai_engine_label}).\033[0m")
    return workbooks[-1] if workbooks else None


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
    workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]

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
        sanitize_workbooks_for_chatops(workbooks)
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
