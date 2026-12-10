"""Summarize Repo360 Excel reports into a strict, grounded structure using GitHub Copilot SDK."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import load_workbook

from repo360.chatops.safe_outputs import deny_all_permissions, redact_secrets, sanitize_issue_markdown

MAX_SHEETS_PER_FILE = 12
MAX_ROWS_SUMMARY_SHEET = 50
MAX_ROWS_DETAIL_SHEET = 30
MAX_COLS_PER_ROW = 12
logger = logging.getLogger("repo360.chatops.summarize")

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


def _find_target_workbooks(output_dir: Path, command: str = "") -> List[Path]:
    """Return the latest non-lock .xlsx workbook in output_dir matching the current command."""
    workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]
    if command:
        cmd_lower = command.strip().lower()
        matching = [
            p for p in workbooks
            if f"_{cmd_lower}_" in p.name.lower() or p.stem.lower() == f"repo360_{cmd_lower}"
        ]
        workbooks = matching
    if not workbooks:
        return []
    return [max(workbooks, key=lambda p: p.stat().st_mtime)]


def extract_workbook_digest(
    output_dir: Path,
    command: str = "",
    target_workbook: Optional[Path] = None,
) -> str:
    """Extract a bounded, clean plain-text digest from the target or latest generated .xlsx report."""
    if target_workbook is not None and target_workbook.is_file():
        target_workbooks = [target_workbook]
    else:
        target_workbooks = _find_target_workbooks(output_dir, command=command)
    if not target_workbooks:
        return "No .xlsx workbooks were generated in the output directory."

    from collections import Counter

    priority_tokens = {
        "critical",
        "high",
        "fail",
        "at risk",
        "high waste",
        "warn",
        "warning",
        "medium",
    }
    status_tokens = priority_tokens | {
        "low",
        "pass",
        "active",
        "moderate",
        "dormant",
        "inactive",
        "elite",
        "moderate waste",
        "optimized",
    }

    sheet_blocks: List[str] = []
    wb_header = ""
    for wb_path in target_workbooks:
        try:
            wb = load_workbook(wb_path, read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            sheet_blocks.append(f"### Workbook: {wb_path.name}\n(Unable to read workbook: {exc})")
            continue
        try:
            wb_header = f"### Workbook: {wb_path.name}"
            for sheet_idx, sheet_name in enumerate(wb.sheetnames[:MAX_SHEETS_PER_FILE]):
                if sheet_name in ("AI Executive Summary", "AI Recommendations", "AI_Recommendations"):
                    continue
                ws = wb[sheet_name]
                max_rows = MAX_ROWS_SUMMARY_SHEET if sheet_idx == 0 else MAX_ROWS_DETAIL_SHEET
                all_rows: List[Tuple[str, bool]] = []
                status_counts: Counter[str] = Counter()
                for row in ws.iter_rows(values_only=True):
                    cells = [
                        ("" if c is None else str(c).replace("\n", " ").strip()[:100])
                        for c in row[:MAX_COLS_PER_ROW]
                    ]
                    non_empty = [c for c in cells if c]
                    if not non_empty:
                        continue
                    row_line = " | ".join(non_empty)
                    is_priority = False
                    for c in non_empty:
                        c_low = c.lower()
                        if c_low in status_tokens:
                            status_counts[c] += 1
                        if c_low in priority_tokens:
                            is_priority = True
                    all_rows.append((row_line, is_priority))

                if not all_rows:
                    continue
                if len(all_rows) <= max_rows:
                    rows_preview = [line for line, _ in all_rows]
                else:
                    header_lines = [line for line, _ in all_rows[:12]]
                    priority_lines = [line for line, prio in all_rows[12:] if prio][:15]
                    seen_lines = set(header_lines)
                    combined = list(header_lines)
                    for pl in priority_lines:
                        if pl not in seen_lines:
                            combined.append(pl)
                            seen_lines.add(pl)
                    stats_line = f"[Full-sheet summary: {len(all_rows)} total rows"
                    if status_counts:
                        top_counts = ", ".join(f"{k}={v}" for k, v in status_counts.most_common(8))
                        stats_line += f"; status counts: {top_counts}"
                    stats_line += "]"
                    rows_preview = [stats_line, *combined]
                sheet_blocks.append(f"**Sheet: {sheet_name}**\n" + "\n".join(rows_preview))
        finally:
            wb.close()

    if not sheet_blocks:
        return wb_header or "No .xlsx workbooks were generated in the output directory."

    total_chars = sum(len(b) for b in sheet_blocks)
    if total_chars > 28000 and len(sheet_blocks) > 1:
        budget = max(1200, 28000 // len(sheet_blocks))
        balanced: List[str] = []
        for block in sheet_blocks:
            if len(block) <= budget:
                balanced.append(block)
            else:
                lines_in = block.splitlines()
                kept: List[str] = []
                used = 0
                for ln in lines_in:
                    if used + len(ln) + 1 > budget and len(kept) >= 2:
                        break
                    kept.append(ln)
                    used += len(ln) + 1
                balanced.append("\n".join(kept))
        sheet_blocks = balanced

    return "\n\n".join([wb_header, *sheet_blocks] if wb_header else sheet_blocks)


def _escape_md_cell(text: str) -> str:
    """Escape pipe characters and newlines so Markdown tables stay well-formed."""
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


SEVERITY_ICONS: Dict[str, str] = {
    "Critical": "🔴",
    "High": "🟠",
    "Medium": "🟡",
    "Low": "🟢",
}


def _extract_json_dict(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extract the structured summary JSON object even if CLI tool logs precede or follow it."""
    text = (raw_text or "").strip()
    if not text:
        return None

    cleaned = text
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1]).strip()

    try:
        direct = json.loads(cleaned)
        if isinstance(direct, dict):
            return direct
    except (json.JSONDecodeError, TypeError):
        pass

    decoder = json.JSONDecoder()
    candidates: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(text):
        brace_pos = text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(text, brace_pos)
            if isinstance(obj, dict):
                candidates.append(obj)
            idx = max(end_pos, brace_pos + 1)
        except json.JSONDecodeError:
            idx = brace_pos + 1

    if not candidates:
        return None

    expected_keys = {"scope_organization", "executive_overview", "key_metrics", "top_risks", "recommended_actions"}
    for cand in reversed(candidates):
        if expected_keys & set(cand.keys()):
            return cand
    return candidates[-1]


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

    payload = _extract_json_dict(raw_ai_output)
    if payload is None:
        meta_block = f"{meta_line}\n\n" if meta_line else ""
        fallback_rendered = (
            f"## 📊 Repo360 `/{command}` — Executive Summary\n\n"
            f"{meta_block}"
            f"{raw_ai_output.strip()}\n\n"
            f"---\n"
            f"### 📎 Generated Workbooks\n{file_list}\n\n"
            f"{footer_line}\n"
        )
        if summary_target != "cli":
            return sanitize_issue_markdown(fallback_rendered, allowed_mentions=[actor] if actor else None)
        return fallback_rendered

    org_val = _escape_md_cell(payload.get("scope_organization", ""))
    if not org_val or "not reported" in org_val.lower():
        env_org = os.environ.get("REPO360_TARGET_ORG", "").strip()
        org_val = _escape_md_cell(env_org) if env_org else ""
    repos_val = _escape_md_cell(payload.get("scope_repositories", ""))
    if not repos_val or "not reported" in repos_val.lower():
        env_repos = os.environ.get("REPO360_REPO_FILTER", "").strip()
        repos_val = _escape_md_cell(env_repos) if env_repos else ""
    win_val = _escape_md_cell(payload.get("scope_window", ""))
    req_lookback = os.environ.get("REPO360_LOOKBACK_DAYS", "").strip()
    cmd_low = command.strip().lower()
    if req_lookback == "0":
        win_val = "All time"
    elif req_lookback.isdigit():
        win_val = f"Last {req_lookback} days"
    elif cmd_low == "finops":
        win_val = "Current snapshot"
    elif not win_val or "not reported" in win_val.lower():
        if cmd_low == "bypass":
            win_val = "Last 30 days"
        elif cmd_low in ("activity", "runners", "dora", "all"):
            win_val = "Last 90 days"
        elif cmd_low == "audit":
            win_val = "Current snapshot"
    gen_val = _escape_md_cell(payload.get("scope_generated", ""))
    if "not reported" in gen_val.lower():
        gen_val = ""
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
    rendered = "\n".join(lines).strip() + "\n"
    if summary_target != "cli":
        return sanitize_issue_markdown(rendered, allowed_mentions=[actor] if actor else None)
    return rendered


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
            "scope_window": "Last 90 days",
            "scope_generated": "07-12-2026 12:00 UTC",
            "executive_overview": "2-4 sentence overall assessment naming key repos and priorities.",
            "key_metrics": [{"metric": "Repositories Audited", "value": "42"}],
            "top_risks": [{"severity": "Critical", "finding": "Detailed finding naming affected repos/metrics", "impact": "Operational or security impact"}],
            "recommended_actions": ["Concrete step-by-step remediation naming target repos/workflows and expected outcome"],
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
        f"{schema_note}"
        f"STRICT GROUNDING RULES:\n"
        f"- Analyze ALL sheets present in the digest below (not just the first sheet).\n"
        f"- Populate `scope_organization`, `scope_repositories`, `scope_window` (use friendly phrasing like `Last 30 days`, `Last 90 days`, or `Current snapshot` — avoid acronyms like `YTD`), `scope_generated`, and `executive_overview` (2-4 sentences).\n"
        f"- Write 2-3 informative sentences per finding, impact, and recommended action, explicitly naming affected repositories, workflows, or contributors and exact numbers.\n"
        f"- Every number, percentage, repository name, actor name, and sheet name MUST come verbatim from the digest below.\n"
        f"- Do NOT hallucinate, fabricate, extrapolate, or assume any repository, user, workflow, metric, or root cause not explicitly present in the digest.\n"
        f"- If a detail or metric is missing from the digest, omit it or state that it was not reported rather than guessing.\n"
        f"- For `/finops`: artifact retention shorter than the repo default policy (e.g. 60 days vs 90-day repo default) is cost-efficient, NOT a risk; and Billing & Compute Usage rows with `[Org Monthly Summary]` or `[Org-Level]` reflect organization-wide spend, not a single repository.\n"
        f"- Do NOT use emojis or state that AI insights were not enabled.\n\n"
        f"Below is the extracted digest from ALL sheets of the generated Excel report:\n\n"
        f"{digest[:28000]}"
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
    """Invoke `copilot -p` directly, using a temporary digest file when the prompt exceeds CLI arg limits."""
    import tempfile

    single_line_prompt = " ".join(prompt.split())
    env = os.environ.copy()

    def _run_with_args(prompt_arg: str, extra_flags: Optional[List[str]] = None) -> subprocess.CompletedProcess[str]:
        flags = list(extra_flags or [])
        if sys.platform == "win32":
            target_cli = cli_path
            if target_cli.lower().endswith((".cmd", ".bat")):
                ps1_sibling = Path(target_cli).with_suffix(".ps1")
                if ps1_sibling.is_file():
                    target_cli = str(ps1_sibling)
            def _ps_quote(val: str) -> str:
                return "'" + val.replace("'", "''") + "'"

            env["REPO360_COPILOT_CLI"] = target_cli
            env["REPO360_COPILOT_PROMPT"] = prompt_arg.replace('"', "'")
            extra_str = " ".join(_ps_quote(f) for f in flags)
            ps_cmd = f'& $env:REPO360_COPILOT_CLI -p "$env:REPO360_COPILOT_PROMPT" {extra_str}'.strip()
            if model.strip():
                env["REPO360_COPILOT_MODEL"] = model.strip()
                ps_cmd += ' --model "$env:REPO360_COPILOT_MODEL"'
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd]
        else:
            cmd = [cli_path, "-p", prompt_arg, *flags]
            if model.strip():
                cmd.extend(["--model", model.strip()])
        return subprocess.run(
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

    if len(single_line_prompt) <= 6500:
        proc = _run_with_args(single_line_prompt)
    else:
        with tempfile.TemporaryDirectory() as tmpdir:
            digest_file = Path(tmpdir) / "repo360_digest.txt"
            digest_file.write_text(prompt, encoding="utf-8")
            short_prompt = (
                f"Read the file {digest_file} and follow all instructions inside it exactly. "
                "Return ONLY the requested JSON object."
            )
            proc = _run_with_args(
                short_prompt,
                ["--add-dir", tmpdir, "--allow-all-tools", "--deny-tool", "shell", "--deny-tool", "write"],
            )

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        raise RuntimeError(f"copilot CLI failed: {err}")
    return (proc.stdout or "").strip()


async def generate_copilot_summary(command: str, digest: str, model: str) -> str:
    """Use github-copilot-sdk (or `copilot -p` CLI on Windows) to produce a grounded JSON summary."""
    from copilot import CopilotClient  # type: ignore[import-not-found]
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
            "on_permission_request": deny_all_permissions,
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("Copilot client stop skipped: %s", exc)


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
    """Write the structured AI Executive Summary directly into each .xlsx workbook using Executive Summary styling."""
    from openpyxl.styles import Alignment, Font
    from repo360.activity.reporter import (
        NAVY,
        autofit,
        section_title,
        write_table,
    )

    cleaned = redact_secrets((raw_ai_output or "").strip())
    parsed = _extract_json_dict(cleaned)

    def _coerce_num(val: Any) -> Any:
        s = str(val).strip()
        return int(s) if s.isdigit() else s

    left_wrap = Alignment(horizontal="left", vertical="top", wrap_text=True)

    updated: List[Path] = []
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
            for legacy_name in ("AI Recommendations", "AI_Recommendations"):
                if legacy_name in wb.sheetnames:
                    del wb[legacy_name]
            if sheet_name in wb.sheetnames:
                del wb[sheet_name]
            ws = wb.create_sheet(sheet_name, index=1 if wb.sheetnames else 0)

            ws["A1"] = "Repo360 AI Executive Summary"
            ws["A1"].font = Font(bold=True, size=16, color=NAVY)
            ws["A2"] = f"AI Engine: {ai_engine}"
            ws["A2"].font = Font(italic=True, size=10, color="595959")

            curr_row = 4
            if parsed:
                overview = str(parsed.get("executive_overview") or "").strip()
                if overview:
                    curr_row = section_title(ws, curr_row, "Executive Overview")
                    curr_row = write_table(ws, curr_row, ("Section", "Summary"), [["Overall Assessment", overview]]) + 2

                metrics = [
                    [str(item.get("metric", "")), _coerce_num(item.get("value", ""))]
                    for item in (parsed.get("key_metrics") or [])
                ]
                if metrics:
                    curr_row = section_title(ws, curr_row, "Key Metrics")
                    curr_row = write_table(ws, curr_row, ("Metric", "Value"), metrics) + 2

                risks = [
                    [
                        str(item.get("severity", "")),
                        str(item.get("finding", "")),
                        str(item.get("impact", "")),
                    ]
                    for item in (parsed.get("top_risks") or [])
                ]
                if risks:
                    curr_row = section_title(ws, curr_row, "Top Risks & Findings")
                    curr_row = write_table(ws, curr_row, ("Severity", "Finding", "Impact"), risks) + 2

                actions = [
                    [idx, str(action)]
                    for idx, action in enumerate(parsed.get("recommended_actions") or [], start=1)
                ]
                if actions:
                    curr_row = section_title(ws, curr_row, "Recommended Remediations")
                    curr_row = write_table(ws, curr_row, ("#", "Recommended Action"), actions) + 2
            else:
                lines = [ln.rstrip() for ln in cleaned.splitlines()]
                prose_rows: List[List[str]] = []
                current_section = "Executive Insights"
                section_written = False

                def _flush_prose(target_ws: Any, sec_name: str) -> None:
                    nonlocal curr_row, prose_rows, section_written
                    if not prose_rows:
                        return
                    if not section_written:
                        curr_row = section_title(target_ws, curr_row, sec_name)
                    curr_row = write_table(target_ws, curr_row, ("Category", "Details"), prose_rows) + 2
                    prose_rows = []
                    section_written = True

                def _fallback_label(sec: str, idx: int) -> str:
                    low = sec.lower()
                    if "action" in low or "recommend" in low or "remediat" in low:
                        return f"Action {idx}"
                    if "risk" in low or "finding" in low or "issue" in low:
                        return f"Finding {idx}"
                    if "metric" in low or "kpi" in low:
                        return f"Metric {idx}"
                    return f"Insight {idx}"

                i = 0
                while i < len(lines):
                    ln = lines[i].strip()
                    if not ln:
                        i += 1
                        continue
                    if ln.startswith("#"):
                        _flush_prose(ws, current_section)
                        current_section = ln.lstrip("#").strip().replace("**", "").replace("`", "")
                        curr_row = section_title(ws, curr_row, current_section)
                        section_written = True
                        i += 1
                        continue
                    if ln.startswith("|") and "|" in ln[1:]:
                        _flush_prose(ws, current_section)
                        table_rows: List[List[Any]] = []
                        while i < len(lines) and lines[i].strip().startswith("|"):
                            raw_cells = [
                                c.strip().replace("`", "").replace("**", "")
                                for c in lines[i].strip().strip("|").split("|")
                            ]
                            if not all(set(c) <= {"-", ":", " "} for c in raw_cells):
                                table_rows.append([_coerce_num(c) for c in raw_cells])
                            i += 1
                        if len(table_rows) >= 2:
                            headers = tuple(str(h) for h in table_rows[0])
                            curr_row = write_table(ws, curr_row, headers, table_rows[1:]) + 2
                        continue
                    clean_ln = ln.lstrip("-* ").replace("**", "").replace("`", "").strip()
                    if len(clean_ln) > 2 and clean_ln[0].isdigit() and ". " in clean_ln[:5]:
                        clean_ln = clean_ln.split(". ", 1)[1].strip()
                    if ":" in clean_ln and clean_ln.index(":") <= 35:
                        cat, detail = clean_ln.split(":", 1)
                        prose_rows.append([cat.strip(), detail.strip()])
                    else:
                        prose_rows.append([_fallback_label(current_section, len(prose_rows) + 1), clean_ln])
                    i += 1
                _flush_prose(ws, current_section)

            autofit(ws, skip_rows=2)
            for row in ws.iter_rows(min_row=4, max_row=ws.max_row):
                header_row = all(cell.fill and cell.fill.fgColor and cell.fill.fgColor.rgb == "001F497D" for cell in row if cell.value is not None)
                for cell in row:
                    if cell.value is not None and not header_row:
                        cell.alignment = left_wrap
                    if cell.value is not None and isinstance(cell.value, str) and len(cell.value) > 45:
                        ws.row_dimensions[cell.row].height = max(
                            ws.row_dimensions[cell.row].height or 20,
                            16 * max(1, (len(cell.value) // 45) + 1),
                        )
            wb.save(wb_path)
            updated.append(wb_path)
        finally:
            wb.close()
    return updated


def run_cli_copilot_summary(
    command: str,
    output_dir: Path,
    model: str = "",
    target_workbook: Optional[Path] = None,
) -> Optional[Path]:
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

    workbooks = (
        [target_workbook]
        if target_workbook is not None and target_workbook.is_file()
        else _find_target_workbooks(output_dir, command=command)
    )
    if not workbooks:
        return None
    digest = extract_workbook_digest(output_dir, command=command, target_workbook=workbooks[0])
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
    _write_summary_to_workbooks(workbooks, ai_raw, ai_label)
    print(f"\033[92m\033[1m[SUCCESS] AI Executive Summary completed ({ai_label}).\033[0m")
    return workbooks[-1]


def run_cli_external_ai_summary(
    command: str,
    output_dir: Path,
    target_workbook: Optional[Path] = None,
) -> Optional[Path]:
    """Generate and print an External AI Executive Summary for a local CLI scan."""
    from repo360.credentials import resolve_runtime_credentials

    creds = resolve_runtime_credentials()
    provider = str(creds.get("llm_provider") or "").strip().lower()
    model = str(creds.get("llm_model") or "").strip()
    api_key = str(creds.get("llm_api_key") or "").strip()

    workbooks = (
        [target_workbook]
        if target_workbook is not None and target_workbook.is_file()
        else _find_target_workbooks(output_dir, command=command)
    )
    if not workbooks:
        return None
    digest = extract_workbook_digest(output_dir, command=command, target_workbook=workbooks[0])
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

    _write_summary_to_workbooks(workbooks, ai_raw, ai_engine_label)
    print(f"\033[92m\033[1m[SUCCESS] AI Executive Summary completed ({ai_engine_label}).\033[0m")
    return workbooks[-1]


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

    cmd_filter = "" if command.strip().lower() in ("", "all") else command
    digest = extract_workbook_digest(output_dir, command=cmd_filter)
    all_workbooks = [p for p in sorted(output_dir.glob("*.xlsx")) if not p.name.startswith("~$")]
    if cmd_filter:
        cmd_lower = cmd_filter.strip().lower()
        matched = [
            p
            for p in all_workbooks
            if f"_{cmd_lower}_" in p.name.lower() or p.stem.lower() == f"repo360_{cmd_lower}"
        ]
        workbooks = matched or all_workbooks
    else:
        workbooks = all_workbooks

    def _summarize_one(cmd_name: str, cmd_digest: str) -> Tuple[str, str]:
        if ai_mode == "external":
            ai_api_key = os.environ.get("AI_API_KEY", "").strip()
            ai_model = os.environ.get("AI_MODEL", "").strip()
            ai_provider = os.environ.get("AI_PROVIDER", "auto").strip()
            try:
                return generate_external_ai_summary(
                    command=cmd_name,
                    digest=cmd_digest,
                    api_key=ai_api_key,
                    model=ai_model,
                    provider=ai_provider,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"::warning::External AI summary unavailable ({exc}); using deterministic summary.")
                base_label = format_ai_engine_label(ai_provider or "auto", ai_model)
                return build_deterministic_summary_json(cmd_digest), f"{base_label} *(rate-limited / deterministic fallback)*"

        try:
            raw_out = asyncio.run(generate_copilot_summary(cmd_name, cmd_digest, copilot_model))
            if not raw_out:
                raise RuntimeError("GitHub Copilot returned an empty summary.")
            return raw_out, format_ai_engine_label("copilot", copilot_model)
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::GitHub Copilot summary unavailable ({exc}); using deterministic summary.")
            return build_deterministic_summary_json(cmd_digest), format_ai_engine_label("none")

    def _infer_workbook_command(wb_path: Path) -> str:
        stem = wb_path.stem.lower()
        for known_cmd in ("audit", "activity", "runners", "finops", "dora", "bypass"):
            if f"_{known_cmd}_" in stem or stem == f"repo360_{known_cmd}":
                return known_cmd
        return command

    if command.strip().lower() == "all" and len(workbooks) > 1:
        ai_raw = ""
        ai_engine = ""
        for wb_path in workbooks:
            wb_cmd = _infer_workbook_command(wb_path)
            wb_digest = extract_workbook_digest(output_dir, command=wb_cmd, target_workbook=wb_path)
            wb_raw, wb_engine = _summarize_one(wb_cmd, wb_digest)
            _write_summary_to_workbooks([wb_path], wb_raw, wb_engine)
            if wb_cmd == "audit" or not ai_raw:
                ai_raw, ai_engine = wb_raw, wb_engine
    else:
        ai_raw, ai_engine = _summarize_one(command, digest)
        _write_summary_to_workbooks(workbooks, ai_raw, ai_engine)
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
    missing_orgs = [o.strip() for o in os.environ.get("REPO360_MISSING_ORGS", "").split(",") if o.strip()]
    missing_repos = [r.strip() for r in os.environ.get("REPO360_MISSING_REPOS", "").split(",") if r.strip()]
    warning_parts: list[str] = []
    if missing_orgs:
        org_str = ", ".join(f"`{o}`" for o in missing_orgs)
        warning_parts.append(
            f"> ⚠️ **Organization Access Warning:** The GitHub App does not have access to: {org_str}. "
            f"Those organizations were skipped.\n\n"
        )
    if missing_repos:
        missing_str = ", ".join(f"`{r}`" for r in missing_repos)
        warning_parts.append(
            f"> ⚠️ **Repository Access Warning:** The GitHub App does not have access to: {missing_str}. "
            f"Those repositories were skipped.\n\n"
        )
    if warning_parts:
        markdown = "".join(warning_parts) + markdown
    summary_path.write_text(markdown, encoding="utf-8")
    print(f"Wrote {summary_path} ({len(markdown)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
