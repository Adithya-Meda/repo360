"""Safe-output validation, sanitization, and least-privilege helpers for Repo360 ChatOps."""

from __future__ import annotations

import re
from typing import Any, Optional, Sequence, Tuple

import yaml

MAX_ISSUE_COMMENT_CHARS = 60000
MAX_GENERATED_FILE_BYTES = 100_000

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_PAT]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
)

_DANGEROUS_HTML_RE = re.compile(
    r"<\s*(?:script|iframe|object|embed|form)\b[^>]*>[\s\S]*?<\s*/\s*(?:script|iframe|object|embed|form)\s*>|"
    r"<\s*(?:script|iframe|object|embed|form)\b[^>]*\/?>",
    re.IGNORECASE,
)
_IMAGE_BEACON_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)", re.IGNORECASE)
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_`])@([A-Za-z0-9](?:[A-Za-z0-9-]|/(?=[A-Za-z0-9])){0,63})")
_PIPE_EXEC_RE = re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:ba)?sh\b", re.IGNORECASE)


def deny_all_permissions(request: Any, invocation: Any) -> Any:
    """Deny all runtime tool/permission requests in read-only Copilot SDK sessions."""
    del request, invocation
    try:
        from copilot import PermissionNoResult  # type: ignore[import-not-found]

        return PermissionNoResult()
    except ImportError:
        return {"kind": "denied-by-rules"}


def redact_secrets(text: str) -> str:
    """Redact common token and private-key patterns from text."""
    result = text or ""
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def sanitize_issue_markdown(
    markdown: str,
    allowed_mentions: Optional[Sequence[str]] = None,
    max_length: int = MAX_ISSUE_COMMENT_CHARS,
) -> str:
    """Sanitize AI-generated Markdown before posting to GitHub Issues or Pull Requests."""
    text = redact_secrets(markdown or "")
    text = _DANGEROUS_HTML_RE.sub("", text)
    text = _IMAGE_BEACON_RE.sub(lambda m: f"[image: {m.group(1) or 'external'}]", text)

    allowed = {m.lstrip("@").strip().lower() for m in (allowed_mentions or ()) if m and m.strip()}

    def _neutralize_mention(match: re.Match[str]) -> str:
        handle = match.group(1)
        if handle.lower() in allowed:
            return f"@{handle}"
        return f"`@{handle}`"

    # Preserve inline code spans while neutralizing bare @mentions outside them.
    parts = re.split(r"(`[^`\n]*`)", text)
    for idx in range(0, len(parts), 2):
        parts[idx] = _MENTION_RE.sub(_neutralize_mention, parts[idx])
    text = "".join(parts)

    if len(text) > max_length:
        suffix = "\n\n_(Truncated to stay within GitHub comment size limits.)_\n"
        text = text[: max_length - len(suffix)].rstrip() + suffix
    return text


def validate_generated_file(
    file_path: str,
    content: str,
    allowed_paths: Optional[Sequence[str]] = None,
    max_bytes: int = MAX_GENERATED_FILE_BYTES,
) -> Tuple[bool, str]:
    """Validate AI-generated repository file content before opening a remediation PR."""
    norm_path = (file_path or "").strip().replace("\\", "/")
    if not norm_path or norm_path.startswith("/") or ".." in norm_path.split("/"):
        return False, f"Unsafe target path: {file_path!r}"

    is_workflow = norm_path.startswith(".github/workflows/") and norm_path.endswith((".yml", ".yaml"))
    if allowed_paths is not None:
        allowed_set = {p.strip().replace("\\", "/") for p in allowed_paths}
        if norm_path not in allowed_set and not is_workflow:
            return False, f"Path {norm_path!r} is outside the allowed remediation paths."

    if not content or not content.strip():
        return False, "Generated file content is empty."

    if len(content.encode("utf-8")) > max_bytes:
        return False, f"Generated file exceeds maximum allowed size ({max_bytes} bytes)."

    for pattern, _ in _SECRET_PATTERNS:
        if pattern.search(content):
            return False, "Generated file contains a secret or private-key pattern."

    if _PIPE_EXEC_RE.search(content):
        return False, "Generated file contains a dangerous curl/wget pipe-to-shell command."

    if is_workflow:
        try:
            parsed = yaml.safe_load(content)
        except yaml.YAMLError as exc:
            return False, f"Generated workflow is not valid YAML: {exc}"
        if not isinstance(parsed, dict):
            return False, "Generated workflow YAML must be a mapping."
        triggers = parsed.get("on") if "on" in parsed else parsed.get(True)
        has_prt = (
            triggers == "pull_request_target"
            or (isinstance(triggers, list) and "pull_request_target" in triggers)
            or (isinstance(triggers, dict) and "pull_request_target" in triggers)
        )
        if has_prt and "pull_request.head" in content:
            return False, "Generated workflow combines pull_request_target with PR head reference."

    return True, "OK"
