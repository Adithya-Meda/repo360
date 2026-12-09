"""Safely parse Repo360 slash commands from GitHub Issue comment text."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Dict

AUDIT_COMMANDS = ("audit", "activity", "runners", "finops", "dora", "bypass", "all")
ALL_COMMANDS = AUDIT_COMMANDS + ("go", "admin", "help")
_CMD_RE = re.compile(
    r"^/(audit|activity|runners|finops|dora|bypass|all|go|admin|help)(?:\s+(.*))?$",
    re.IGNORECASE,
)
_UNKNOWN_CMD_RE = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_-]{0,40})(?:\s|$)")
_ORG_FLAG_RE = re.compile(r"(?:^|\s)--org(?:=|\s+)([A-Za-z0-9][A-Za-z0-9,._-]*)(?:\s|$)")
_LOOKBACK_FLAG_RE = re.compile(r"(?:^|\s)--(?:lookback-days|days)(?:=|\s+)(\d+)(?:\s|$)", re.IGNORECASE)
_ALL_TIME_RE = re.compile(r"\b(?:all[\s-]+time|full\s+history|entire\s+history)\b", re.IGNORECASE)
_WINDOW_NUM_RE = re.compile(
    r"(?:\b(?:last|past|over|for|in)\s+)?(\d+)\s*(days?|d|weeks?|w|months?|mo|years?|y)\b",
    re.IGNORECASE,
)
_ONE_UNIT_RE = re.compile(r"\b(?:last|past)\s+(week|month|year)\b", re.IGNORECASE)
_ARCHIVED_RE = re.compile(r"(?:--include-archived|\b(?:include|including|with)\s+archived\b)", re.IGNORECASE)
_REPO_FLAG_RE = re.compile(
    r"(?:^|\s)--repos?(?:=|\s+)([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?(?:\s*,\s*[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)*)",
    re.IGNORECASE,
)
_OWNER_REPO_RE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})\b")
_REPO_NATURAL_RE = re.compile(
    r"\b(?:for|on|in|across)\s+(?:the\s+)?(?:repos?|repositories)\s+(.+?)(?=\s+(?:last|past|over|for|all[\s-]+time|full\s+history|entire\s+history|include|including|with|--|\d+\s*(?:days?|d|weeks?|w|months?|mo|years?|y))\b|$)",
    re.IGNORECASE,
)
_ORG_NATURAL_RE = re.compile(
    r"\b(?:for|on|in|across)\s+(?:(?:the\s+)?(?:orgs?|organizations?)\s+)?(.+?)(?=\s+(?:last|past|over|for|all[\s-]+time|full\s+history|entire\s+history|include|including|with|--|\d+\s*(?:days?|d|weeks?|w|months?|mo|years?|y))\b|$)",
    re.IGNORECASE,
)
_NON_ORG_TOKENS = {
    "the",
    "all",
    "org",
    "orgs",
    "organization",
    "organizations",
    "repo",
    "repos",
    "repository",
    "repositories",
    "and",
    "last",
    "past",
    "me",
    "please",
}


def _extract_natural_repos(text: str) -> str:
    """Extract comma-separated repository targets (`owner/repo` or `repo`) from natural text."""
    flag_m = _REPO_FLAG_RE.search(text)
    if flag_m:
        parts = [p.strip().strip(",") for p in flag_m.group(1).split(",") if p.strip()]
        if parts:
            return ",".join(parts)

    owner_repos = _OWNER_REPO_RE.findall(text)
    if owner_repos:
        seen: list[str] = []
        for item in owner_repos:
            if item not in seen:
                seen.append(item)
        return ",".join(seen)

    nat_m = _REPO_NATURAL_RE.search(text)
    if nat_m:
        raw_chunk = nat_m.group(1).strip()
        parts = re.split(r"\s*,\s*|\s+and\s+", raw_chunk, flags=re.IGNORECASE)
        repos: list[str] = []
        for p in parts:
            tok = p.strip().strip(",")
            if not tok or tok.lower() in _NON_ORG_TOKENS:
                continue
            if re.fullmatch(r"[A-Za-z0-9._-]{1,100}", tok):
                repos.append(tok)
        if repos:
            return ",".join(repos)
    return ""


def _extract_lookback_days(text: str) -> str:
    """Extract lookback window in days ('0' for all-time, '' if unspecified) from natural text."""
    flag_m = _LOOKBACK_FLAG_RE.search(text)
    if flag_m:
        return flag_m.group(1)
    if _ALL_TIME_RE.search(text):
        return "0"
    num_m = _WINDOW_NUM_RE.search(text)
    if num_m:
        qty = int(num_m.group(1))
        unit = num_m.group(2).lower()
        if unit.startswith("w"):
            return str(qty * 7)
        if unit.startswith("m"):
            return str(qty * 30)
        if unit.startswith("y"):
            return str(qty * 365)
        return str(qty)
    one_m = _ONE_UNIT_RE.search(text)
    if one_m:
        unit = one_m.group(1).lower()
        return {"week": "7", "month": "30", "year": "365"}.get(unit, "")
    return ""


def _extract_natural_orgs(text: str, default_org: str) -> str:
    """Extract comma-separated organization names from `--org` or natural phrases."""
    org_match = _ORG_FLAG_RE.search(text)
    if org_match:
        return org_match.group(1).strip(",")
    nat_m = _ORG_NATURAL_RE.search(text)
    if nat_m:
        raw_chunk = nat_m.group(1).strip()
        # Split on commas or 'and'
        parts = re.split(r"\s*,\s*|\s+and\s+", raw_chunk, flags=re.IGNORECASE)
        orgs: list[str] = []
        for p in parts:
            tok = p.strip().strip(",")
            if not tok or tok.lower() in _NON_ORG_TOKENS:
                continue
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,38}", tok):
                orgs.append(tok)
        if orgs:
            return ",".join(orgs)
    return default_org.strip()


@dataclass(frozen=True)
class ParsedCommand:
    """Structured result of parsing a slash command."""

    triggered: bool
    mode: str
    command: str
    org: str
    comment_rest: str
    flags: Dict[str, str]
    lookback_days: str = ""
    include_archived: bool = False
    repos: str = ""
    needs_ai_parse: bool = False
    unsupported_command: str = ""


def parse_comment(body: str, default_org: str = "") -> ParsedCommand:
    """Parse the first line of an issue comment for a supported Repo360 slash command."""
    stripped = (body or "").strip()
    lines = stripped.splitlines() if stripped else []
    first_line = lines[0].strip() if lines else ""
    match = _CMD_RE.match(first_line)
    if not match:
        unknown_match = _UNKNOWN_CMD_RE.match(first_line)
        unsupported_cmd = unknown_match.group(1).lower() if unknown_match else ""
        return ParsedCommand(
            triggered=False,
            mode="",
            command="",
            org="",
            comment_rest="",
            flags={f"collect_{c}": "false" for c in AUDIT_COMMANDS if c != "all"},
            unsupported_command=unsupported_cmd,
        )

    cmd = match.group(1).lower()
    rest_first = (match.group(2) or "").strip()
    extra_lines = "\n".join(lines[1:]).strip()
    comment_rest = f"{rest_first}\n{extra_lines}".strip() if extra_lines else rest_first

    if cmd == "help":
        return ParsedCommand(
            triggered=False,
            mode="help",
            command="help",
            org="",
            comment_rest="",
            flags={f"collect_{c}": "false" for c in AUDIT_COMMANDS if c != "all"},
        )

    if cmd in ("go", "admin"):
        mode = cmd
        org_match = _ORG_FLAG_RE.search(rest_first)
        org = org_match.group(1).strip(",") if org_match else default_org.strip()
        lookback_days = ""
        include_archived = False
        repos = ""
        needs_ai_parse = False
        flags = {f"collect_{name}": "false" for name in AUDIT_COMMANDS if name != "all"}
    else:
        mode = "audit"
        repos = _extract_natural_repos(rest_first)
        if repos and "/" in repos and not _ORG_FLAG_RE.search(rest_first):
            owners: list[str] = []
            for r in repos.split(","):
                if "/" in r:
                    owner = r.split("/", 1)[0].strip()
                    if owner and owner not in owners:
                        owners.append(owner)
            org = ",".join(owners) if owners else _extract_natural_orgs(rest_first, default_org)
        elif repos and _REPO_NATURAL_RE.search(rest_first):
            org = default_org.strip()
        else:
            org = _extract_natural_orgs(rest_first, default_org)
        lookback_days = _extract_lookback_days(rest_first)
        include_archived = bool(_ARCHIVED_RE.search(rest_first))
        non_flag_text = _ORG_FLAG_RE.sub(" ", rest_first)
        non_flag_text = _REPO_FLAG_RE.sub(" ", non_flag_text)
        non_flag_text = _LOOKBACK_FLAG_RE.sub(" ", non_flag_text)
        non_flag_text = _ARCHIVED_RE.sub(" ", non_flag_text).strip()
        has_explicit_org = bool(_ORG_FLAG_RE.search(rest_first) or _ORG_NATURAL_RE.search(rest_first))
        needs_ai_parse = bool(non_flag_text) and not (has_explicit_org and repos and lookback_days)
        flags = {
            f"collect_{name}": ("true" if (cmd == "all" or cmd == name) else "false")
            for name in AUDIT_COMMANDS
            if name != "all"
        }

    return ParsedCommand(
        triggered=True,
        mode=mode,
        command=cmd,
        org=org,
        comment_rest=comment_rest,
        flags=flags,
        lookback_days=lookback_days,
        include_archived=include_archived,
        repos=repos,
        needs_ai_parse=needs_ai_parse,
    )


def write_github_outputs(parsed: ParsedCommand, output_path: str) -> None:
    """Write parsed fields to GITHUB_OUTPUT safely (multiline-safe)."""
    single_lines = [
        f"triggered={'true' if parsed.triggered else 'false'}",
        f"mode={parsed.mode}",
        f"command={parsed.command}",
        f"org={parsed.org}",
        f"lookback_days={parsed.lookback_days}",
        f"include_archived={'true' if parsed.include_archived else 'false'}",
        f"repos={parsed.repos}",
        f"needs_ai_parse={'true' if parsed.needs_ai_parse else 'false'}",
        f"unsupported_command={parsed.unsupported_command}",
    ]
    for key, val in parsed.flags.items():
        single_lines.append(f"{key}={val}")

    with open(output_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(single_lines) + "\n")
        fh.write("comment_rest<<__REPO360_EOF__\n")
        fh.write(parsed.comment_rest + "\n")
        fh.write("__REPO360_EOF__\n")


def main() -> int:
    """CLI entrypoint for GitHub Actions step."""
    comment_body = os.environ.get("COMMENT_BODY", "")
    default_org = os.environ.get("DEFAULT_ORG", "")
    parsed = parse_comment(comment_body, default_org=default_org)

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        write_github_outputs(parsed, output_path)
    else:
        print(parsed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
