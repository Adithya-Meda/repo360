"""Copilot-backed natural-language intent resolver for Repo360 ChatOps audit commands."""

from __future__ import annotations

import asyncio
import os
import re
import sys
from typing import Any, Dict, List, Sequence

from repo360.auth.github_app_auth import GitHubAppAuth
from repo360.chatops.go_remediate import _copilot_json, discover_accessible_repos

INTENT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "orgs": {"type": "array", "items": {"type": "string"}},
        "repos": {"type": "array", "items": {"type": "string"}},
        "lookback_days": {"type": ["integer", "null"]},
        "include_archived": {"type": "boolean"},
        "unsupported_request_reason": {"type": "string"},
    },
    "required": ["orgs", "repos", "lookback_days", "include_archived", "unsupported_request_reason"],
}


def _normalize_orgs(raw_orgs: Sequence[str], accessible_orgs: Sequence[str]) -> List[str]:
    """Canonicalize matching org names against accessible GitHub App orgs; preserve unknown orgs for scope warnings."""
    if not accessible_orgs:
        return [o.strip() for o in raw_orgs if str(o).strip()]
    lookup = {o.lower(): o for o in accessible_orgs}
    matched: List[str] = []
    for item in raw_orgs:
        tok = str(item).strip()
        if not tok:
            continue
        canon = lookup.get(tok.lower()) or tok
        if canon not in matched:
            matched.append(canon)
    return matched


def _normalize_repos(
    raw_repos: Sequence[str],
    accessible_repos: Sequence[str],
    org_scope: Sequence[str],
) -> List[str]:
    """Validate extracted repo names (`owner/repo` or short name) against accessible repos."""
    if not accessible_repos:
        return [r.strip() for r in raw_repos if str(r).strip()]
    allowed_orgs = {o.lower() for o in org_scope} if org_scope else None
    by_full = {r.lower(): r for r in accessible_repos}
    by_short: Dict[str, List[str]] = {}
    for full_name in accessible_repos:
        owner, _, short = full_name.partition("/")
        if allowed_orgs and owner.lower() not in allowed_orgs:
            continue
        by_short.setdefault(short.lower(), []).append(full_name)

    matched: List[str] = []
    for item in raw_repos:
        tok = str(item).strip()
        if not tok:
            continue
        tok_low = tok.lower()
        if "/" in tok_low:
            canon = by_full.get(tok_low)
            target = canon or tok
            if target not in matched:
                matched.append(target)
        else:
            matches = by_short.get(tok_low, [])
            if matches:
                for canon in matches:
                    if canon not in matched:
                        matched.append(canon)
            elif tok not in matched:
                matched.append(tok)
    return matched


def _prioritize_repos_for_prompt(
    accessible_repos: Sequence[str],
    comment_rest: str,
    limit: int = 100,
) -> List[str]:
    """Put repos matching tokens in `comment_rest` first so large orgs still surface mentioned repos."""
    if len(accessible_repos) <= limit:
        return list(accessible_repos)
    comment_low = comment_rest.lower()
    tokens = {tok for tok in re.findall(r"[a-z0-9][a-z0-9._-]*", comment_low) if len(tok) >= 3}

    def _rank(full_name: str) -> int:
        full_low = full_name.lower()
        short_low = full_low.split("/", 1)[-1]
        if full_low in comment_low or short_low in tokens:
            return 0
        if any(tok in short_low for tok in tokens):
            return 1
        return 2

    ranked = sorted(accessible_repos, key=_rank)
    return ranked[:limit]


async def resolve_audit_intent_async(
    command: str,
    comment_rest: str,
    accessible_repos: Sequence[str],
    default_org: str = "",
    model: str = "",
    client: Any = None,
) -> Dict[str, Any]:
    """Use Copilot to extract structured audit scope from free-form natural-language text."""
    accessible_orgs = sorted({r.split("/", 1)[0] for r in accessible_repos if "/" in r})
    orgs_str = ", ".join(accessible_orgs[:50]) if accessible_orgs else "(none)"
    prioritized_repos = _prioritize_repos_for_prompt(accessible_repos, comment_rest, limit=100)
    repos_str = ", ".join(prioritized_repos) if prioritized_repos else "(none)"

    prompt = (
        f"Extract the audit scope from this Repo360 ChatOps comment.\n"
        f"Slash command: /{command}\n"
        f"User text: {comment_rest}\n"
        f"Default org (only use if user does not name an org or repo): {default_org or '(none)'}\n\n"
        f"Accessible organizations: {orgs_str}\n"
        f"Accessible repositories: {repos_str}\n\n"
        f"Rules:\n"
        f"- `orgs`: organization names requested by the user (match to exact name from Accessible organizations when present; if the user explicitly names an unknown or inaccessible organization, still include that requested name as-is; return [] only if no specific organizations were requested).\n"
        f"- `repos`: repository names requested by the user (match to exact `owner/repo` from Accessible repositories when present; if the user explicitly names an unknown or inaccessible repository, still include that requested name as-is; return [] only if no specific repositories were requested).\n"
        f"- `lookback_days`: integer number of days (e.g. 7 for a week, 30 for a month, 90 for a quarter, 365 for a year, 0 for all-time/full history), or null if not mentioned.\n"
        f"- `include_archived`: true only if the user asks to include archived repositories, otherwise false.\n"
        f"- `unsupported_request_reason`: if the user asks for an action outside Repo360's read-only `/{command}` analytics/audit scope (e.g. deleting branches/repos, deploying code, merging PRs, sending emails, or unrelated general/off-topic requests), provide a concise 1-sentence boundary message explaining what `/{command}` supports (mention `/go` for governance PRs or `/admin` for admin settings if relevant); otherwise return `\"\"`."
    )
    data = await _copilot_json(prompt, INTENT_SCHEMA, model, client=client)
    if not data:
        return {}

    orgs = _normalize_orgs(data.get("orgs") or [], accessible_orgs)
    repos = _normalize_repos(data.get("repos") or [], accessible_repos, orgs)
    if repos and not orgs:
        orgs = sorted({r.split("/", 1)[0] for r in repos if "/" in r})

    raw_days = data.get("lookback_days")
    lookback_days = ""
    if isinstance(raw_days, int) and not isinstance(raw_days, bool) and raw_days >= 0:
        lookback_days = str(min(raw_days, 3650))

    return {
        "org": ",".join(orgs),
        "repos": ",".join(repos),
        "lookback_days": lookback_days,
        "include_archived": bool(data.get("include_archived", False)),
        "unsupported_request_reason": str(data.get("unsupported_request_reason") or "").strip(),
    }


def merge_resolved_intent(
    regex_org: str,
    regex_repos: str,
    regex_lookback_days: str,
    regex_include_archived: bool,
    ai_intent: Dict[str, Any],
    default_org: str = "",
    accessible_orgs: Sequence[str] = (),
) -> Dict[str, Any]:
    """Merge AI-resolved scope into regex-parsed values; explicit regex values take precedence."""
    ai_org = str(ai_intent.get("org") or "").strip()
    ai_repos = str(ai_intent.get("repos") or "").strip()
    ai_days = str(ai_intent.get("lookback_days") or "").strip()
    ai_arch = bool(ai_intent.get("include_archived", False))

    final_repos = regex_repos.strip() or ai_repos
    if regex_org.strip() and regex_org.strip() != default_org.strip():
        raw_orgs = [o.strip() for o in regex_org.split(",") if o.strip()]
        if accessible_orgs:
            acc_lookup = {o.lower(): o for o in accessible_orgs}
            has_valid_regex_org = any(o.lower() in acc_lookup for o in raw_orgs)
            if has_valid_regex_org:
                final_org = ",".join(acc_lookup.get(o.lower(), o) for o in raw_orgs)
            elif ai_org:
                final_org = ai_org
            else:
                final_org = ",".join(raw_orgs)
        else:
            final_org = regex_org.strip()
    elif ai_org:
        final_org = ai_org
    else:
        final_org = regex_org.strip() or default_org.strip()

    final_days = regex_lookback_days.strip() or ai_days
    final_arch = bool(regex_include_archived or ai_arch)

    return {
        "org": final_org,
        "repos": final_repos,
        "lookback_days": final_days,
        "include_archived": final_arch,
        "unsupported_request_reason": str(ai_intent.get("unsupported_request_reason") or "").strip(),
    }


def main() -> int:
    """CLI entrypoint for GitHub Actions natural-language scope resolution."""
    comment_rest = os.environ.get("COMMENT_REST", "").strip()
    command = os.environ.get("REPO360_COMMAND", "audit").strip()
    regex_org = os.environ.get("INPUT_ORG", "").strip()
    regex_repos = os.environ.get("INPUT_REPOS", "").strip()
    regex_days = os.environ.get("INPUT_LOOKBACK_DAYS", "").strip()
    regex_arch = os.environ.get("INPUT_INCLUDE_ARCHIVED", "").strip().lower() == "true"
    default_org = os.environ.get("DEFAULT_ORG", "").strip()
    model = os.environ.get("COPILOT_MODEL", "").strip()
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()

    resolved = {
        "org": regex_org,
        "repos": regex_repos,
        "lookback_days": regex_days,
        "include_archived": regex_arch,
        "unsupported_request_reason": "",
    }

    app_id = os.environ.get("REPO360_APP_ID", "").strip()
    private_key = os.environ.get("REPO360_APP_PRIVATE_KEY", "").strip()
    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    summary_path_str = os.environ.get("SUMMARY_PATH", "").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()

    if comment_rest and app_id and private_key:
        try:
            auth = GitHubAppAuth(app_id=app_id, private_key=private_key, api_base_url=api_base)
            accessible_map = discover_accessible_repos(auth, api_base, "", include_archived=True)
            accessible_repos = sorted(accessible_map.keys())
            ai_intent = asyncio.run(
                resolve_audit_intent_async(
                    command=command,
                    comment_rest=comment_rest,
                    accessible_repos=accessible_repos,
                    default_org=default_org,
                    model=model,
                )
            )
            if ai_intent:
                accessible_orgs = sorted({r.split("/", 1)[0] for r in accessible_repos if "/" in r})
                resolved = merge_resolved_intent(
                    regex_org=regex_org,
                    regex_repos=regex_repos,
                    regex_lookback_days=regex_days,
                    regex_include_archived=regex_arch,
                    ai_intent=ai_intent,
                    default_org=default_org,
                    accessible_orgs=accessible_orgs,
                )
        except Exception as exc:
            print(f"::warning::Copilot natural-language scope fallback skipped: {exc}")

    out_of_scope_reason = str(resolved.get("unsupported_request_reason") or "").strip()
    out_of_scope = bool(out_of_scope_reason)
    if out_of_scope and summary_path_str:
        from pathlib import Path

        who = f"**Requested by:** `@{actor}`\n\n" if actor else ""
        Path(summary_path_str).write_text(
            f"## ⚠️ Repo360 `/{command}` — Unsupported Request\n\n"
            f"{who}"
            f"{out_of_scope_reason}\n\n"
            f"**Supported `/ {command}` scope:** Read-only GitHub organization/repository analytics and compliance reporting. "
            f"Use `/go` for governance PRs or `/admin` for supported repository/organization settings.\n".replace("/ ", "/"),
            encoding="utf-8",
        )

    if output_path:
        with open(output_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"org={resolved['org']}\n")
            fh.write(f"repos={resolved['repos']}\n")
            fh.write(f"lookback_days={resolved['lookback_days']}\n")
            fh.write(f"include_archived={'true' if resolved['include_archived'] else 'false'}\n")
            fh.write(f"out_of_scope={'true' if out_of_scope else 'false'}\n")
    else:
        print(resolved)
    return 0


if __name__ == "__main__":
    sys.exit(main())
