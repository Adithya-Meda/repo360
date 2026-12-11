"""Caller-gated `/admin` actions for Repo360 ChatOps (free-flow natural language + flags)."""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from repo360.auth.github_app_auth import GitHubAppAuth
from repo360.chatops.go_remediate import (
    ALL_CHECKS,
    CHECK_FILE_MAP,
    _copilot_json,
    _gh_headers,
    discover_accessible_repos,
    execute_remediation_plan_async,
    fetch_issue_context,
    file_exists_on_branch,
)

MAX_TARGETS_PER_RUN = 3
REQUEST_TIMEOUT = 30
SUPPORTED_ACTIONS = ("retention", "token_permissions", "push_protection", "archive", "remediate")

_DRY_RUN_RE = re.compile(r"(?:^|\s)(?:--dry-run|\bdry[\s-]+run\b)(?:\s|$)", re.IGNORECASE)
_CONFIRM_RE = re.compile(r"(?:^|\s)(?:--confirm|\bconfirm(?:ed)?\b)(?:\s|$)", re.IGNORECASE)
_REPO_FLAG_RE = re.compile(r"(?:^|\s)--repo(?:=|\s+)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:\s|$)")
_ORG_FLAG_RE = re.compile(r"(?:^|\s)--org(?:=|\s+)([A-Za-z0-9_.-]+)(?:\s|$)")
_DAYS_FLAG_RE = re.compile(r"(?:^|\s)--days(?:=|\s+)(\d+)(?:\s|$)")
_DEFAULT_PERM_RE = re.compile(r"(?:^|\s)--default(?:=|\s+)(read|write)(?:\s|$)", re.IGNORECASE)
_ENABLE_RE = re.compile(r"(?:^|\s)--enable(?:\s|$)", re.IGNORECASE)
_DISABLE_RE = re.compile(r"(?:^|\s)--disable(?:\s|$)", re.IGNORECASE)

ADMIN_PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["actions"],
    "properties": {
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "action",
                    "scope",
                    "target",
                    "days",
                    "permission",
                    "enabled",
                    "checks",
                    "instruction",
                ],
                "properties": {
                    "action": {"type": "string", "enum": list(SUPPORTED_ACTIONS)},
                    "scope": {"type": "string", "enum": ["repo", "org"]},
                    "target": {"type": "string"},
                    "days": {"type": "integer"},
                    "permission": {"type": "string", "enum": ["", "read", "write"]},
                    "enabled": {"type": "boolean"},
                    "checks": {
                        "type": "array",
                        "items": {"type": "string", "enum": ALL_CHECKS},
                    },
                    "instruction": {"type": "string"},
                },
            },
        }
    },
}


def discover_accessible_orgs(auth: GitHubAppAuth, org_filter: str = "") -> Dict[str, int]:
    """Return {org_login_lower: installation_id} for org installations accessible to the App."""
    allowed = {o.strip().lower() for o in org_filter.split(",") if o.strip()} if org_filter else None
    orgs: Dict[str, int] = {}
    for inst in auth.discover_installations():
        acct = inst.get("account") or {}
        login = str(acct.get("login") or "").strip()
        inst_id = inst.get("id")
        if not login or not inst_id:
            continue
        if allowed and login.lower() not in allowed:
            continue
        orgs[login.lower()] = int(inst_id)
    return orgs


def verify_caller_admin(
    api_base: str,
    actor: str,
    actor_type: str,
    scope: str,
    target: str,
    token: str,
) -> Tuple[bool, str]:
    """Verify the comment author is a human user with admin rights on the exact target."""
    if not actor or actor_type != "User":
        return False, "Caller must be a human GitHub `User` account (bot/non-user accounts are blocked)."

    if scope == "repo":
        url = f"{api_base}/repos/{target}/collaborators/{actor}/permission"
        resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
        if resp.status_code == 404:
            return False, f"@{actor} is not a collaborator on `{target}`."
        if not resp.ok:
            return False, f"Could not verify permissions for @{actor} on `{target}` (HTTP {resp.status_code})."
        perm = str((resp.json() or {}).get("permission") or "")
        if perm != "admin":
            return False, f"@{actor} has `{perm or 'none'}` permission on `{target}` (`admin` required)."
        return True, f"Verified @{actor} has `admin` permission on `{target}`."

    if scope == "org":
        url = f"{api_base}/orgs/{target}/memberships/{actor}"
        resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
        if resp.status_code == 404:
            return False, f"@{actor} is not a member of `{target}`."
        if not resp.ok:
            return False, f"Could not verify org membership for @{actor} in `{target}` (HTTP {resp.status_code})."
        data = resp.json() or {}
        state = str(data.get("state") or "")
        role = str(data.get("role") or "")
        if state != "active" or role != "admin":
            return (
                False,
                f"@{actor} has org role `{role or 'none'}` (state=`{state or 'unknown'}`) in `{target}` (`active` `admin` required).",
            )
        return True, f"Verified @{actor} is an active `admin` of `{target}`."

    return False, f"Unsupported privilege check scope `{scope}`."


def parse_deterministic_admin_plan(comment_rest: str) -> List[Dict[str, Any]]:
    """Optional fast-path for explicit `--repo`/`--org` flags; free-flow text uses Copilot."""
    text = (comment_rest or "").strip()
    if not text:
        return []

    first_token = text.split()[0].lower().replace("-", "_")
    if first_token not in ("retention", "token_permissions", "push_protection", "archive"):
        return []

    repo_m = _REPO_FLAG_RE.search(text)
    org_m = _ORG_FLAG_RE.search(text)
    if not repo_m and not org_m:
        return []

    scope = "repo" if repo_m else "org"
    target = repo_m.group(1) if repo_m else org_m.group(1)

    item: Dict[str, Any] = {
        "action": first_token,
        "scope": scope,
        "target": target,
    }
    if first_token == "retention":
        days_m = _DAYS_FLAG_RE.search(text)
        if not days_m:
            return []
        item["days"] = int(days_m.group(1))
    elif first_token == "token_permissions":
        perm_m = _DEFAULT_PERM_RE.search(text)
        if not perm_m:
            return []
        item["permission"] = perm_m.group(1).lower()
    elif first_token == "push_protection":
        if scope != "repo":
            return []
        if _DISABLE_RE.search(text):
            item["enabled"] = False
        elif _ENABLE_RE.search(text):
            item["enabled"] = True
        else:
            item["enabled"] = True
    elif first_token == "archive":
        if scope != "repo":
            return []

    return [item]


async def resolve_admin_plan_async(
    comment_rest: str,
    accessible_repos: List[str],
    accessible_orgs: List[str],
    issue_context: str,
    model: str,
    client: Any = None,
) -> List[Dict[str, Any]]:
    """Resolve free-flow `/admin` text (or explicit flags) into structured admin actions."""
    deterministic = parse_deterministic_admin_plan(comment_rest)
    if deterministic:
        return deterministic[:MAX_TARGETS_PER_RUN]

    prompt = (
        "You are Repo360 ChatOps Admin Planner. Convert the user's free-flow `/admin` request into one or more structured actions.\n"
        "Supported actions:\n"
        "1. `retention`: Set GitHub Actions artifact/log retention days (`scope`: 'repo' or 'org', `days`: integer 1..400).\n"
        "2. `token_permissions`: Set default GITHUB_TOKEN workflow permission (`scope`: 'repo' or 'org', `permission`: 'read' or 'write').\n"
        "3. `push_protection`: Enable/disable Secret Scanning Push Protection (`scope`: 'repo' only, `enabled`: true/false).\n"
        "4. `archive`: Archive a repository (`scope`: 'repo' only).\n"
        "5. `remediate`: Create/update governance or workflow files via Pull Request (`scope`: 'repo' only, `checks`: non-empty list from "
        f"{ALL_CHECKS}, `instruction`: exact slice of user request for this repo such as usernames/paths).\n\n"
        "Accessible repositories:\n" + "\n".join(f"- {r}" for r in accessible_repos[:100]) + "\n\n"
        "Accessible organizations:\n" + "\n".join(f"- {o}" for o in accessible_orgs[:30]) + "\n\n"
        f"Recent Issue context:\n{issue_context[:3000]}\n\n"
        f"User `/admin` request:\n{comment_rest}\n\n"
        f"Rules:\n"
        f"- Match short repo names (e.g. 'repo360-chatops') to their exact `owner/repo` in Accessible repositories.\n"
        f"- If the user asks for multiple tasks across different repos/orgs in one message, emit one action object per task.\n"
        f"- Preserve exact usernames (`@user`), team names, paths, and numbers in `instruction` / fields.\n"
        f"- Max {MAX_TARGETS_PER_RUN} actions per run."
    )
    plan = await _copilot_json(prompt, ADMIN_PLAN_SCHEMA, model, client=client)
    actions = plan.get("actions") or []
    return [a for a in actions if isinstance(a, dict)][:MAX_TARGETS_PER_RUN]


def fetch_current_state(
    api_base: str,
    token: str,
    action: str,
    scope: str,
    target: str,
    checks: Optional[List[str]] = None,
    repos_meta: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Fetch the live current value for an admin setting or remediation file."""
    try:
        if action == "retention":
            url = (
                f"{api_base}/repos/{target}/actions/permissions/artifact-and-log-retention"
                if scope == "repo"
                else f"{api_base}/orgs/{target}/actions/permissions/artifact-and-log-retention"
            )
            resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
            if resp.ok:
                days = (resp.json() or {}).get("days")
                if days is not None:
                    return f"`{days} days`"
            return "Unknown"

        if action == "token_permissions":
            url = (
                f"{api_base}/repos/{target}/actions/permissions/workflow"
                if scope == "repo"
                else f"{api_base}/orgs/{target}/actions/permissions/workflow"
            )
            resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
            if resp.ok:
                perm = (resp.json() or {}).get("default_workflow_permissions")
                if perm:
                    return f"`{perm}`"
            return "Unknown"

        if action in ("push_protection", "archive") and scope == "repo":
            resp = requests.get(f"{api_base}/repos/{target}", headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
            if resp.ok:
                data = resp.json() or {}
                if action == "archive":
                    return "`archived`" if data.get("archived") else "`active`"
                sec = data.get("security_and_analysis") or {}
                pp = (sec.get("secret_scanning_push_protection") or {}).get("status")
                return f"`{pp or 'disabled'}`"
            return "Unknown"

        if action == "remediate" and checks and repos_meta and target in repos_meta:
            branch = repos_meta[target].get("default_branch", "main")
            owner = repos_meta[target].get("owner", "")
            repo_name = repos_meta[target].get("name", "")
            states: List[str] = []
            for chk in checks:
                if chk in CHECK_FILE_MAP:
                    fpath, _ = CHECK_FILE_MAP[chk]
                    exists = file_exists_on_branch(api_base, owner, repo_name, fpath, branch, token)
                    states.append("Exists" if exists else "Missing")
                else:
                    states.append("Workflow check")
            return ", ".join(dict.fromkeys(states)) or "Unknown"
    except Exception:  # noqa: BLE001
        return "Unknown"
    return "—"


def execute_admin_action(
    api_base: str,
    token: str,
    item: Dict[str, Any],
    dry_run: bool,
    confirmed: bool,
) -> Tuple[str, str, str, str]:
    """Validate and execute one API-based `/admin` action. Returns (status, current, after, note)."""
    action = str(item.get("action") or "").strip().lower()
    scope = str(item.get("scope") or "").strip().lower()
    target = str(item.get("target") or "").strip()

    if action == "retention":
        days = item.get("days")
        if not isinstance(days, int) or days < 1 or days > 400:
            return "❌ Invalid", "—", "—", "`retention` requires a number of days between `1` and `400`."
        current = fetch_current_state(api_base, token, action, scope, target)
        proposed = f"`{days} days`"
        url = (
            f"{api_base}/repos/{target}/actions/permissions/artifact-and-log-retention"
            if scope == "repo"
            else f"{api_base}/orgs/{target}/actions/permissions/artifact-and-log-retention"
        )
        if dry_run:
            after = f"{proposed} *(no change)*" if current == proposed else proposed
            return "🔍 Dry Run", current, after, ""
        resp = requests.put(url, headers=_gh_headers(token), json={"days": days}, timeout=REQUEST_TIMEOUT)
        if resp.ok:
            return "✅ Applied", current, proposed, ""
        return "❌ Failed", current, "—", f"GitHub API HTTP {resp.status_code}: {resp.text[:250]}"

    if action == "token_permissions":
        perm = str(item.get("permission") or "").strip().lower()
        if perm not in ("read", "write"):
            return "❌ Invalid", "—", "—", "`token_permissions` requires `read` or `write`."
        current = fetch_current_state(api_base, token, action, scope, target)
        proposed = f"`{perm}`"
        url = (
            f"{api_base}/repos/{target}/actions/permissions/workflow"
            if scope == "repo"
            else f"{api_base}/orgs/{target}/actions/permissions/workflow"
        )
        if dry_run:
            after = f"{proposed} *(no change)*" if current == proposed else proposed
            return "🔍 Dry Run", current, after, ""
        resp = requests.put(
            url,
            headers=_gh_headers(token),
            json={"default_workflow_permissions": perm},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.ok:
            return "✅ Applied", current, proposed, ""
        return "❌ Failed", current, "—", f"GitHub API HTTP {resp.status_code}: {resp.text[:250]}"

    if action == "push_protection":
        if scope != "repo":
            return "❌ Invalid", "—", "—", "`push_protection` is only supported on a repository."
        enabled = bool(item.get("enabled", True))
        status_val = "enabled" if enabled else "disabled"
        current = fetch_current_state(api_base, token, action, scope, target)
        proposed = f"`{status_val}`"
        url = f"{api_base}/repos/{target}"
        payload = {"security_and_analysis": {"secret_scanning_push_protection": {"status": status_val}}}
        if dry_run:
            after = f"{proposed} *(no change)*" if current == proposed else proposed
            return "🔍 Dry Run", current, after, ""
        resp = requests.patch(url, headers=_gh_headers(token), json=payload, timeout=REQUEST_TIMEOUT)
        if resp.ok:
            return "✅ Applied", current, proposed, ""
        return "❌ Failed", current, "—", f"GitHub API HTTP {resp.status_code}: {resp.text[:250]}"

    if action == "archive":
        if scope != "repo":
            return "❌ Invalid", "—", "—", "`archive` is only supported on a repository."
        current = fetch_current_state(api_base, token, action, scope, target)
        if not confirmed:
            return (
                "⛔ Blocked",
                current,
                "—",
                f"Archiving `{target}` requires explicit `confirm` (or `--confirm`) in the `/admin` request.",
            )
        url = f"{api_base}/repos/{target}"
        if dry_run:
            return "🔍 Dry Run", current, "`archived`", ""
        resp = requests.patch(url, headers=_gh_headers(token), json={"archived": True}, timeout=REQUEST_TIMEOUT)
        if resp.ok:
            return "✅ Applied", current, "`archived`", ""
        return "❌ Failed", current, "—", f"GitHub API HTTP {resp.status_code}: {resp.text[:250]}"

    return "❌ Invalid", "—", "—", f"Unsupported `/admin` action `{action}`."


_ACTION_LABELS: Dict[str, str] = {
    "retention": "Actions Retention",
    "token_permissions": "Token Permissions",
    "push_protection": "Push Protection",
    "archive": "Archive Repository",
}


def _format_action_label(action: str) -> str:
    """Convert internal action keys into readable table labels."""
    if action in _ACTION_LABELS:
        return _ACTION_LABELS[action]
    if action.startswith("remediate (") and action.endswith(")"):
        inner = action[len("remediate (") : -1]
        return f"PR: {inner}"
    return action


def render_admin_summary(
    actor: str,
    dry_run: bool,
    results: List[Dict[str, str]],
    run_url: str,
) -> str:
    """Render a clean Markdown report for `/admin` execution."""
    mode_suffix = "Dry Run" if dry_run else "Execution Summary"
    after_col = "Proposed" if dry_run else "After"
    lines = [
        f"## 🛡️ Repo360 `/admin` — {mode_suffix}",
        "",
        f"**Requested by:** `@{actor or 'unknown'}`",
        "",
    ]
    if not results:
        lines.extend(
            [
                "No `/admin` actions were executed. Write natural language requests such as:",
                "- `/admin create codeowners on my-repo with @username`",
                "- `/admin update retention policy to 90 days on my-repo`",
                "- `/admin set default token permissions to read on my-org`",
                "- `/admin enable push protection on my-repo`",
                "- `/admin confirm archive my-old-repo`",
                "- Add `dry run` anywhere to preview without making changes.",
            ]
        )
    else:
        lines.extend([f"| Action | Target | Current | {after_col} | Status |", "|---|---|---|---|---|"])
        notes: List[str] = []
        for r in results:
            label = _format_action_label(r["action"])
            current = r.get("current", "—")
            after = r.get("after", "—")
            lines.append(f"| {label} | `{r['target']}` | {current} | {after} | {r['status']} |")
            note = (r.get("note") or "").strip()
            if note:
                notes.append(f"- **{label} on `{r['target']}`:** {note}")
        if notes:
            lines.extend(["", "<details><summary>Details & Notes</summary>", "", *notes, "", "</details>"])

    if run_url:
        lines.extend(["", f"[View Workflow Run]({run_url})"])
    lines.append("")
    return "\n".join(lines)


async def _async_main() -> int:
    from copilot import CopilotClient  # type: ignore[import-not-found]

    summary_path = Path(os.environ.get("SUMMARY_PATH", "repo360-summary.md"))
    app_id = os.environ.get("REPO360_APP_ID", "").strip()
    private_key = os.environ.get("REPO360_APP_PRIVATE_KEY", "").strip()
    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    gh_repo = os.environ.get("GH_REPO", "").strip()
    issue_number = os.environ.get("ISSUE_NUMBER", "").strip()
    issue_url = os.environ.get("ISSUE_URL", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "0").strip()
    run_url = os.environ.get("RUN_URL", "").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()
    actor_type = os.environ.get("COMMENT_ACTOR_TYPE", "").strip()
    input_org = os.environ.get("INPUT_ORG", "").strip()
    comment_rest = os.environ.get("COMMENT_REST", "").strip()
    model = os.environ.get("COPILOT_MODEL", "").strip()

    dry_run = bool(_DRY_RUN_RE.search(f" {comment_rest} "))
    confirmed = bool(_CONFIRM_RE.search(f" {comment_rest} "))

    if not comment_rest:
        summary_path.write_text(render_admin_summary(actor, dry_run, [], run_url), encoding="utf-8")
        return 0

    auth = GitHubAppAuth(app_id=app_id, private_key=private_key, api_base_url=api_base)
    repos_meta = discover_accessible_repos(auth, api_base, input_org)
    orgs_map = discover_accessible_orgs(auth, input_org)
    issue_context = fetch_issue_context(api_base, gh_repo, issue_number, gh_token)

    results: List[Dict[str, str]] = []
    client = CopilotClient()
    await client.start()
    try:
        plan = await resolve_admin_plan_async(
            comment_rest=comment_rest,
            accessible_repos=sorted(repos_meta.keys()),
            accessible_orgs=sorted(orgs_map.keys()),
            issue_context=issue_context,
            model=model,
            client=client,
        )

        for item in plan[:MAX_TARGETS_PER_RUN]:
            action = str(item.get("action") or "").strip().lower()
            scope = str(item.get("scope") or "").strip().lower()
            target = str(item.get("target") or "").strip()

            inst_id: Optional[int] = None
            if scope == "repo" and target in repos_meta:
                inst_id = int(repos_meta[target]["installation_id"])
            elif scope == "org" and target.lower() in orgs_map:
                inst_id = orgs_map[target.lower()]

            if inst_id is None:
                results.append(
                    {
                        "action": action or "unknown",
                        "target": target or "(unspecified)",
                        "current": "—",
                        "after": "—",
                        "status": "❌ Not Found",
                        "note": f"Target `{target}` is not accessible to the Repo360 GitHub App.",
                    }
                )
                continue

            token = auth.get_installation_token(installation_id=inst_id)
            allowed, auth_detail = verify_caller_admin(api_base, actor, actor_type, scope, target, token)
            if not allowed:
                results.append(
                    {
                        "action": action or "unknown",
                        "target": target,
                        "current": "—",
                        "after": "—",
                        "status": "⛔ Denied",
                        "note": auth_detail,
                    }
                )
                continue

            if action == "remediate":
                checks = [c for c in (item.get("checks") or []) if c in ALL_CHECKS]
                if scope != "repo" or not checks:
                    results.append(
                        {
                            "action": "remediate",
                            "target": target,
                            "current": "—",
                            "after": "—",
                            "status": "❌ Invalid",
                            "note": "`remediate` requires a repository target and at least one valid governance check.",
                        }
                    )
                    continue
                item_instruction = str(item.get("instruction") or comment_rest).strip()
                current_state = fetch_current_state(
                    api_base, token, "remediate", scope, target, checks=checks, repos_meta=repos_meta
                )
                if dry_run:
                    proposed_files = [
                        f"`{CHECK_FILE_MAP[c][0]}` (PR)" if c in CHECK_FILE_MAP else f"`{c}` (PR)"
                        for c in checks
                    ]
                    results.append(
                        {
                            "action": f"remediate ({', '.join(checks)})",
                            "target": target,
                            "current": current_state,
                            "after": ", ".join(proposed_files),
                            "status": "🔍 Dry Run",
                            "note": "",
                        }
                    )
                    continue

                rem_rows = await execute_remediation_plan_async(
                    plan=[{"repo": target, "checks": checks, "instruction": item_instruction}],
                    repos=repos_meta,
                    auth=auth,
                    api_base=api_base,
                    user_instruction=item_instruction,
                    run_id=run_id,
                    issue_url=issue_url,
                    model=model,
                    client=client,
                )
                for row in rem_rows:
                    after_val = f"[PR]({row['pr']}) (`{row['file']}`)" if row["pr"] != "—" else f"`{row['file']}`"
                    results.append(
                        {
                            "action": f"remediate ({row['check']})",
                            "target": row["repo"],
                            "current": current_state,
                            "after": after_val,
                            "status": row["status"],
                            "note": "",
                        }
                    )
                continue

            status, current, after, note = execute_admin_action(api_base, token, item, dry_run=dry_run, confirmed=confirmed)
            results.append(
                {
                    "action": action,
                    "target": target,
                    "current": current,
                    "after": after,
                    "status": status,
                    "note": note,
                }
            )
    finally:
        await client.stop()

    rendered = render_admin_summary(actor, dry_run, results, run_url)
    redacted = re.sub(
        r"(gh[psour]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|Bearer\s+[A-Za-z0-9._\-]+)",
        "[REDACTED]",
        rendered,
    )
    summary_path.write_text(redacted, encoding="utf-8")
    return 0


def main() -> int:
    return asyncio.run(_async_main())


if __name__ == "__main__":
    sys.exit(main())
