"""Safely parse Repo360 slash commands from GitHub Issue comment text."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Dict

AUDIT_COMMANDS = ("audit", "activity", "runners", "finops", "dora", "bypass", "all")
ALL_COMMANDS = AUDIT_COMMANDS + ("go", "admin")
_CMD_RE = re.compile(
    r"^/(audit|activity|runners|finops|dora|bypass|all|go|admin)(?:\s+(.*))?$",
    re.IGNORECASE,
)
_ORG_FLAG_RE = re.compile(r"(?:^|\s)--org(?:=|\s+)([A-Za-z0-9][A-Za-z0-9,._-]*)(?:\s|$)")


@dataclass(frozen=True)
class ParsedCommand:
    """Structured result of parsing a slash command."""

    triggered: bool
    mode: str
    command: str
    org: str
    comment_rest: str
    flags: Dict[str, str]


def parse_comment(body: str, default_org: str = "") -> ParsedCommand:
    """Parse the first line of an issue comment for a supported Repo360 slash command."""
    stripped = (body or "").strip()
    lines = stripped.splitlines() if stripped else []
    first_line = lines[0].strip() if lines else ""
    match = _CMD_RE.match(first_line)
    if not match:
        return ParsedCommand(
            triggered=False,
            mode="",
            command="",
            org="",
            comment_rest="",
            flags={f"collect_{c}": "false" for c in AUDIT_COMMANDS if c != "all"},
        )

    cmd = match.group(1).lower()
    rest_first = (match.group(2) or "").strip()
    extra_lines = "\n".join(lines[1:]).strip()
    comment_rest = f"{rest_first}\n{extra_lines}".strip() if extra_lines else rest_first

    org_match = _ORG_FLAG_RE.search(rest_first)
    org = org_match.group(1).strip(",") if org_match else default_org.strip()

    if cmd in ("go", "admin"):
        mode = cmd
        flags = {f"collect_{name}": "false" for name in AUDIT_COMMANDS if name != "all"}
    else:
        mode = "audit"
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
    )


def write_github_outputs(parsed: ParsedCommand, output_path: str) -> None:
    """Write parsed fields to GITHUB_OUTPUT safely (multiline-safe)."""
    single_lines = [
        f"triggered={'true' if parsed.triggered else 'false'}",
        f"mode={parsed.mode}",
        f"command={parsed.command}",
        f"org={parsed.org}",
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
