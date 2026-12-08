"""Autonomous PR remediation for Repo360 ChatOps triggered by `/go`."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
import yaml

from repo360.auth.github_app_auth import GitHubAppAuth
from repo360.chatops.safe_outputs import deny_all_permissions, validate_generated_file

MAX_REPOS_PER_RUN = 3
REQUEST_TIMEOUT = 30
_USES_RE = re.compile(r"^(\s*(?:-\s*)?uses:\s*)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)@([^\s#]+)(.*)$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)

CHECK_FILE_MAP: Dict[str, Tuple[str, str]] = {
    "codeowners": (".github/CODEOWNERS", "Add CODEOWNERS for review governance"),
    "dependabot": (".github/dependabot.yml", "Add Dependabot dependency update config"),
    "copilot_instructions": (".github/copilot-instructions.md", "Add GitHub Copilot repository instructions"),
    "pull_request_template": (".github/pull_request_template.md", "Add standardized Pull Request template"),
    "issue_template": (".github/ISSUE_TEMPLATE/bug_report.md", "Add standardized Issue template"),
    "devcontainer": (".devcontainer/devcontainer.json", "Add DevContainer onboarding configuration"),
    "pre_commit": (".pre-commit-config.yaml", "Add pre-commit hook configuration"),
}

WORKFLOW_CHECK_TITLES: Dict[str, str] = {
    "sha_pinning": "Pin GitHub Actions to immutable commit SHAs",
    "concurrency": "Add concurrency cancel-in-progress and timeout-minutes to workflows",
    "workflow_retention": "Set retention-days on actions/upload-artifact steps",
}

ALL_CHECKS = sorted(list(CHECK_FILE_MAP.keys()) + list(WORKFLOW_CHECK_TITLES.keys()))

PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["targets"],
    "properties": {
        "targets": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["repo", "checks"],
                "properties": {
                    "repo": {"type": "string"},
                    "checks": {
                        "type": "array",
                        "items": {"type": "string", "enum": ALL_CHECKS},
                    },
                },
            },
        }
    },
}

FILE_GEN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["content", "rationale"],
    "properties": {
        "content": {"type": "string"},
        "rationale": {"type": "string"},
    },
}


def _gh_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_issue_context(api_base: str, gh_repo: str, issue_number: str, gh_token: str) -> str:
    """Fetch recent comments from the triggering Issue for contextual `/proceed` resolution."""
    if not gh_repo or not issue_number or not gh_token:
        return ""
    url = f"{api_base}/repos/{gh_repo}/issues/{issue_number}/comments?per_page=15"
    resp = requests.get(url, headers=_gh_headers(gh_token), timeout=REQUEST_TIMEOUT)
    if not resp.ok:
        return ""
    comments = resp.json()
    snippets: List[str] = []
    for c in comments[-6:]:
        body = (c.get("body") or "").strip()
        if body:
            snippets.append(body[:2000])
    return "\n\n---\n\n".join(snippets)[:8000]


def discover_accessible_repos(auth: GitHubAppAuth, api_base: str, org_filter: str) -> Dict[str, Dict[str, Any]]:
    """Return {owner/repo: repo_meta} for repositories accessible to the GitHub App."""
    installs = auth.discover_installations()
    allowed_orgs = {o.strip().lower() for o in org_filter.split(",") if o.strip()} if org_filter else None
    repos: Dict[str, Dict[str, Any]] = {}

    for inst in installs:
        acct = (inst.get("account") or {}).get("login", "")
        if allowed_orgs and acct.lower() not in allowed_orgs:
            continue
        inst_id = inst.get("id")
        if not inst_id:
            continue
        token = auth.get_installation_token(installation_id=inst_id)
        url = f"{api_base}/installation/repositories?per_page=100"
        resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
        if not resp.ok:
            continue
        for item in resp.json().get("repositories", []):
            if item.get("archived"):
                continue
            full_name = item.get("full_name", "")
            if full_name:
                repos[full_name] = {
                    "owner": (item.get("owner") or {}).get("login", acct),
                    "name": item.get("name", ""),
                    "default_branch": item.get("default_branch", "main") or "main",
                    "installation_id": inst_id,
                }
    return repos


async def _copilot_json(
    prompt: str,
    schema: Dict[str, Any],
    model: str,
    client: Any = None,
    max_retries: int = 2,
) -> Dict[str, Any]:
    """Run a structured JSON query via github-copilot-sdk with retry and diagnostics."""
    from copilot import CopilotClient  # type: ignore[import-not-found]
    from copilot.session_events import AssistantMessageData  # type: ignore[import-not-found]

    owns_client = client is None
    active_client = client if client is not None else CopilotClient()
    if owns_client:
        await active_client.start()
    try:
        kwargs: Dict[str, Any] = {
            "streaming": False,
            "on_permission_request": deny_all_permissions,
            "available_tools": [],
        }
        if model.strip():
            kwargs["model"] = model.strip()

        required_fields = schema.get("required", [])
        for attempt in range(1, max_retries + 1):
            session = await active_client.create_session(**kwargs)
            response = await session.send_and_wait(prompt, response_schema=schema, timeout=120.0)
            if response is None:
                print(f"::warning::Copilot returned None (attempt {attempt}/{max_retries}).")
                continue
            raw = (
                response.data.content
                if isinstance(response.data, AssistantMessageData)
                else str(getattr(response.data, "content", "") or "")
            ).strip()
            if not raw:
                print(f"::warning::Copilot returned empty content (attempt {attempt}/{max_retries}).")
                continue
            if raw.startswith("```"):
                raw = raw.strip("`")
                if raw.lower().startswith("json"):
                    raw = raw[4:].strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                print(f"::warning::Copilot returned invalid JSON (attempt {attempt}/{max_retries}): {exc}")
                continue
            if not isinstance(parsed, dict):
                print(f"::warning::Copilot returned non-object JSON (attempt {attempt}/{max_retries}).")
                continue
            if "content" in required_fields and not str(parsed.get("content") or "").strip():
                print(f"::warning::Copilot returned empty 'content' field (attempt {attempt}/{max_retries}).")
                continue
            return parsed
        return {}
    finally:
        if owns_client:
            await active_client.stop()


async def resolve_remediation_plan_async(
    user_instruction: str,
    issue_context: str,
    accessible_repos: List[str],
    model: str,
    client: Any = None,
) -> List[Dict[str, Any]]:
    """Use Copilot to map `/go` + Issue context into bounded (repo, checks) targets."""
    repo_list_str = "\n".join(f"- {r}" for r in accessible_repos[:100])
    prompt = (
        f"You are planning safe, human-reviewed Pull Request remediations for Repo360.\n"
        f"User `/go` instruction: {user_instruction or '(no extra text — pick top safe fix from Issue context)'}\n\n"
        f"Recent Issue Context:\n{issue_context or '(none)'}\n\n"
        f"Accessible Repositories (choose ONLY exact `owner/repo` names from this list, max {MAX_REPOS_PER_RUN} repos):\n"
        f"{repo_list_str}\n\n"
        f"Rules:\n"
        f"- Only include repositories explicitly requested by the user or directly relevant from the Issue context.\n"
        f"- If the user names a short repo name (e.g. `repo360-chatops`), match it to the full `owner/repo` from the list.\n"
        f"- Cap targets to at most {MAX_REPOS_PER_RUN} repositories."
    )
    data = await _copilot_json(prompt, PLAN_SCHEMA, model, client=client)
    targets = data.get("targets", []) or []
    return targets[:MAX_REPOS_PER_RUN]


def resolve_remediation_plan(
    user_instruction: str,
    issue_context: str,
    accessible_repos: List[str],
    model: str,
) -> List[Dict[str, Any]]:
    """Synchronous wrapper for `resolve_remediation_plan_async`."""
    return asyncio.run(
        resolve_remediation_plan_async(user_instruction, issue_context, accessible_repos, model)
    )


def gather_repo_context(api_base: str, owner: str, repo: str, token: str) -> str:
    """Fetch languages, root files, and top contributors for tailored file generation."""
    headers = _gh_headers(token)
    langs = {}
    r_lang = requests.get(f"{api_base}/repos/{owner}/{repo}/languages", headers=headers, timeout=REQUEST_TIMEOUT)
    if r_lang.ok:
        langs = r_lang.json()

    root_files: List[str] = []
    r_tree = requests.get(f"{api_base}/repos/{owner}/{repo}/contents/", headers=headers, timeout=REQUEST_TIMEOUT)
    if r_tree.ok and isinstance(r_tree.json(), list):
        root_files = [item.get("name", "") for item in r_tree.json()[:30]]

    contribs: List[str] = []
    r_contrib = requests.get(
        f"{api_base}/repos/{owner}/{repo}/contributors?per_page=5", headers=headers, timeout=REQUEST_TIMEOUT
    )
    if r_contrib.ok and isinstance(r_contrib.json(), list):
        contribs = [
            f"@{c.get('login')} ({c.get('contributions')} commits)"
            for c in r_contrib.json()
            if c.get("login") and c.get("type") == "User"
        ]

    return (
        f"Repository: {owner}/{repo}\n"
        f"Languages (bytes): {json.dumps(langs)}\n"
        f"Root files: {', '.join(root_files) or 'none'}\n"
        f"Top contributors: {', '.join(contribs) or f'@{owner}'}"
    )


def file_exists_on_branch(api_base: str, owner: str, repo: str, path: str, branch: str, token: str) -> bool:
    """Check whether a file already exists on the target branch."""
    url = f"{api_base}/repos/{owner}/{repo}/contents/{path}?ref={branch}"
    resp = requests.get(url, headers=_gh_headers(token), timeout=REQUEST_TIMEOUT)
    return resp.status_code == 200


def _resolve_action_sha(action_slug: str, ref: str, token: str, cache: Dict[str, str]) -> Optional[str]:
    """Resolve an external GitHub Action tag/branch to its 40-char commit SHA."""
    parts = action_slug.split("/")
    if len(parts) < 2:
        return None
    repo_slug = f"{parts[0]}/{parts[1]}"
    cache_key = f"{repo_slug}@{ref}"
    if cache_key in cache:
        return cache[cache_key]
    resp = requests.get(
        f"https://api.github.com/repos/{repo_slug}/commits/{ref}",
        headers=_gh_headers(token),
        timeout=REQUEST_TIMEOUT,
    )
    if resp.ok:
        sha = (resp.json().get("sha") or "").strip()
        if _HEX40_RE.match(sha):
            cache[cache_key] = sha
            return sha
    return None


def pin_workflow_shas(yaml_text: str, token: str) -> Tuple[str, bool]:
    """Deterministically pin unpinned third-party `uses:` tags in a workflow YAML to commit SHAs."""
    cache: Dict[str, str] = {}
    changed = False
    out_lines: List[str] = []
    for line in yaml_text.splitlines():
        m = _USES_RE.match(line)
        if m:
            prefix, slug, ref, suffix = m.groups()
            if not _HEX40_RE.match(ref):
                sha = _resolve_action_sha(slug, ref, token, cache)
                if sha:
                    comment = suffix.strip() or f"# {ref}"
                    if not comment.startswith("#"):
                        comment = f"# {ref} {comment}"
                    line = f"{prefix}{slug}@{sha} {comment}"
                    changed = True
        out_lines.append(line)
    return ("\n".join(out_lines) + "\n", changed)


def is_valid_workflow_yaml(text: str) -> bool:
    """Validate that generated workflow content is parseable YAML with top-level jobs."""
    stripped = (text or "").strip()
    if not stripped or stripped.startswith("```"):
        return False
    try:
        parsed = yaml.safe_load(stripped)
    except yaml.YAMLError:
        return False
    return isinstance(parsed, dict) and isinstance(parsed.get("jobs"), dict)


def list_workflow_files(api_base: str, owner: str, repo: str, branch: str, token: str) -> List[Dict[str, str]]:
    """Fetch `.github/workflows/*.yml` and `*.yaml` files with their decoded contents and blob SHAs."""
    headers = _gh_headers(token)
    resp = requests.get(
        f"{api_base}/repos/{owner}/{repo}/contents/.github/workflows?ref={branch}",
        headers=headers,
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok or not isinstance(resp.json(), list):
        return []
    files: List[Dict[str, str]] = []
    for entry in resp.json():
        name = entry.get("name", "")
        if not name.endswith((".yml", ".yaml")):
            continue
        f_resp = requests.get(
            f"{api_base}/repos/{owner}/{repo}/contents/{entry['path']}?ref={branch}",
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        if not f_resp.ok:
            continue
        data = f_resp.json()
        raw_b64 = data.get("content", "")
        decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace")
        files.append({"path": entry["path"], "sha": data["sha"], "content": decoded})
    return files


def open_multi_file_pr(
    api_base: str,
    owner: str,
    repo: str,
    default_branch: str,
    check: str,
    title: str,
    file_updates: List[Dict[str, Optional[str]]],
    rationale: str,
    run_id: str,
    token: str,
    issue_url: str,
) -> str:
    """Create a branch, commit one or more file updates/creations, and open a Pull Request."""
    headers = _gh_headers(token)
    ref_resp = requests.get(
        f"{api_base}/repos/{owner}/{repo}/git/ref/heads/{default_branch}",
        headers=headers,
        timeout=REQUEST_TIMEOUT,
    )
    ref_resp.raise_for_status()
    base_sha = ref_resp.json()["object"]["sha"]

    branch_name = f"repo360/remediate-{check.replace('_', '-')}-{run_id}"
    create_ref = requests.post(
        f"{api_base}/repos/{owner}/{repo}/git/refs",
        headers=headers,
        json={"ref": f"refs/heads/{branch_name}", "sha": base_sha},
        timeout=REQUEST_TIMEOUT,
    )
    if create_ref.status_code not in (200, 201):
        raise RuntimeError(f"Failed to create branch '{branch_name}': {create_ref.status_code} {create_ref.text}")

    changed_paths: List[str] = []
    for item in file_updates:
        fpath = str(item["path"])
        encoded = base64.b64encode(str(item["content"]).encode("utf-8")).decode("ascii")
        payload: Dict[str, Any] = {
            "message": f"chore(repo360): {title}",
            "content": encoded,
            "branch": branch_name,
        }
        if item.get("sha"):
            payload["sha"] = item["sha"]
        put_resp = requests.put(
            f"{api_base}/repos/{owner}/{repo}/contents/{fpath}",
            headers=headers,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
        if put_resp.status_code not in (200, 201):
            raise RuntimeError(f"Failed to update '{fpath}': {put_resp.status_code} {put_resp.text}")
        changed_paths.append(f"`{fpath}`")

    pr_body = (
        f"## Automated Repo360 Remediation (`{check}`)\n\n"
        f"- **Files Updated:** {', '.join(changed_paths)}\n"
        f"- **Rationale:** {rationale}\n"
        f"- **Triggered From:** {issue_url}\n\n"
        f"> **Advisory Only:** Review the generated changes carefully before merging."
    )
    pr_resp = requests.post(
        f"{api_base}/repos/{owner}/{repo}/pulls",
        headers=headers,
        json={
            "title": f"chore(repo360): {title}",
            "head": branch_name,
            "base": default_branch,
            "body": pr_body,
        },
        timeout=REQUEST_TIMEOUT,
    )
    if pr_resp.status_code not in (200, 201):
        raise RuntimeError(f"Failed to open PR: {pr_resp.status_code} {pr_resp.text}")
    return pr_resp.json()["html_url"]


def open_remediation_pr(
    api_base: str,
    owner: str,
    repo: str,
    default_branch: str,
    check: str,
    file_path: str,
    content: str,
    rationale: str,
    run_id: str,
    token: str,
    issue_url: str,
) -> str:
    """Create a branch, commit the generated file, and open a Pull Request."""
    headers = _gh_headers(token)
    ref_resp = requests.get(
        f"{api_base}/repos/{owner}/{repo}/git/ref/heads/{default_branch}",
        headers=headers,
        timeout=REQUEST_TIMEOUT,
    )
    ref_resp.raise_for_status()
    base_sha = ref_resp.json()["object"]["sha"]

    branch_name = f"repo360/remediate-{check.replace('_', '-')}-{run_id}"
    create_ref = requests.post(
        f"{api_base}/repos/{owner}/{repo}/git/refs",
        headers=headers,
        json={"ref": f"refs/heads/{branch_name}", "sha": base_sha},
        timeout=REQUEST_TIMEOUT,
    )
    if create_ref.status_code not in (200, 201):
        raise RuntimeError(f"Failed to create branch '{branch_name}': {create_ref.status_code} {create_ref.text}")

    _, commit_msg = CHECK_FILE_MAP[check]
    encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
    put_resp = requests.put(
        f"{api_base}/repos/{owner}/{repo}/contents/{file_path}",
        headers=headers,
        json={
            "message": f"chore(repo360): {commit_msg}",
            "content": encoded,
            "branch": branch_name,
        },
        timeout=REQUEST_TIMEOUT,
    )
    if put_resp.status_code not in (200, 201):
        raise RuntimeError(f"Failed to commit '{file_path}': {put_resp.status_code} {put_resp.text}")

    pr_body = (
        f"## Automated Repo360 Remediation (`{check}`)\n\n"
        f"- **File Added:** `{file_path}`\n"
        f"- **Rationale:** {rationale}\n"
        f"- **Triggered From:** {issue_url}\n\n"
        f"> **Advisory Only:** Review the generated configuration carefully before merging."
    )
    pr_resp = requests.post(
        f"{api_base}/repos/{owner}/{repo}/pulls",
        headers=headers,
        json={
            "title": f"chore(repo360): {commit_msg}",
            "head": branch_name,
            "base": default_branch,
            "body": pr_body,
        },
        timeout=REQUEST_TIMEOUT,
    )
    if pr_resp.status_code not in (200, 201):
        raise RuntimeError(f"Failed to open PR: {pr_resp.status_code} {pr_resp.text}")
    return pr_resp.json()["html_url"]


def render_proceed_summary(results: List[Dict[str, str]], run_url: str, actor: str = "") -> str:
    """Render a clean Markdown summary of `/go` PR outcomes."""
    lines = ["## 🛠️ Repo360 `/go` — Remediation Summary", ""]
    if actor:
        lines.extend([f"**Requested by:** `@{actor}`", ""])
    lines.extend(
        [
            "| Repository | Check | File | Status | Pull Request |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for r in results:
        lines.append(
            f"| `{r['repo']}` | `{r['check']}` | `{r['file']}` | {r['status']} | {r['pr']} |"
        )
    if not results:
        lines.append("| *(none)* | — | — | No matching repositories or checks resolved | — |")
    if run_url:
        lines.extend(["", f"[View Workflow Run]({run_url})"])
    lines.append("")
    return "\n".join(lines)


async def execute_remediation_plan_async(
    plan: List[Dict[str, Any]],
    repos: Dict[str, Dict[str, Any]],
    auth: GitHubAppAuth,
    api_base: str,
    user_instruction: str,
    run_id: str,
    issue_url: str,
    model: str,
    client: Any = None,
) -> List[Dict[str, str]]:
    """Execute resolved `/go` or `/admin` PR remediation targets and return summary rows."""
    from copilot import CopilotClient  # type: ignore[import-not-found]

    owns_client = client is None
    active_client = client if client is not None else CopilotClient()
    if owns_client:
        await active_client.start()

    results: List[Dict[str, str]] = []
    try:
        for target in plan:
            full_name = target.get("repo", "")
            meta = repos.get(full_name)
            if not meta:
                results.append({"repo": full_name, "check": "-", "file": "-", "status": "⚠️ Skipped (not accessible)", "pr": "—"})
                continue

            owner = meta["owner"]
            repo_name = meta["name"]
            default_branch = meta["default_branch"]
            token = auth.get_installation_token(installation_id=meta["installation_id"])
            repo_ctx = gather_repo_context(api_base, owner, repo_name, token)
            item_instruction = str(target.get("instruction") or user_instruction or "").strip()

            for check in target.get("checks", []):
                if check in WORKFLOW_CHECK_TITLES:
                    wf_files = list_workflow_files(api_base, owner, repo_name, default_branch, token)
                    if not wf_files:
                        results.append(
                            {"repo": full_name, "check": check, "file": ".github/workflows/", "status": "ℹ️ No Workflows Found", "pr": "—"}
                        )
                        continue
                    updates: List[Dict[str, Optional[str]]] = []
                    for wf in wf_files:
                        if check == "sha_pinning":
                            new_text, changed = pin_workflow_shas(wf["content"], token)
                        else:
                            wf_prompt = (
                                f"You are generating the COMPLETE updated YAML text for `{wf['path']}` inside the JSON `content` field.\n"
                                f"Do NOT attempt to edit files on disk or output prose/instructions or markdown ``` fences — return ONLY the full valid YAML file in `content`.\n"
                                f"Apply ONLY `{check}`:\n"
                                f"- If `concurrency`: add top-level `concurrency: {{ group: ${{{{ github.workflow }}}}-${{{{ github.ref }}}}, cancel-in-progress: true }}` if missing, and `timeout-minutes: 30` on jobs lacking `timeout-minutes`.\n"
                                f"- If `workflow_retention`: add `retention-days: 14` (or user-specified days) under `actions/upload-artifact` `with:` blocks lacking `retention-days`.\n"
                                f"- Preserve all existing triggers, permissions, jobs, and steps verbatim.\n"
                                f"User instruction: {item_instruction or 'standard best practice'}\n\n"
                                f"Original `{wf['path']}`:\n{wf['content']}"
                            )
                            gen = await _copilot_json(wf_prompt, FILE_GEN_SCHEMA, model, client=active_client)
                            new_text = (gen.get("content") or "").strip() + "\n"
                            if not is_valid_workflow_yaml(new_text):
                                raise RuntimeError(f"Generated invalid workflow YAML for {wf['path']}")
                            safe_ok, safe_reason = validate_generated_file(wf["path"], new_text)
                            if not safe_ok:
                                raise RuntimeError(f"Safe-output check rejected {wf['path']}: {safe_reason}")
                            changed = new_text.strip() != wf["content"].strip()
                        if changed:
                            updates.append({"path": wf["path"], "sha": wf["sha"], "content": new_text})
                    if not updates:
                        results.append(
                            {"repo": full_name, "check": check, "file": ".github/workflows/*.yml", "status": "ℹ️ Already Compliant", "pr": "—"}
                        )
                        continue
                    try:
                        pr_url = open_multi_file_pr(
                            api_base=api_base,
                            owner=owner,
                            repo=repo_name,
                            default_branch=default_branch,
                            check=check,
                            title=WORKFLOW_CHECK_TITLES[check],
                            file_updates=updates,
                            rationale=f"Applied {check} across {len(updates)} workflow file(s).",
                            run_id=run_id,
                            token=token,
                            issue_url=issue_url,
                        )
                        results.append(
                            {"repo": full_name, "check": check, "file": f"{len(updates)} workflow(s)", "status": "✅ PR Opened", "pr": pr_url}
                        )
                    except Exception as exc:  # noqa: BLE001
                        results.append(
                            {"repo": full_name, "check": check, "file": ".github/workflows/*.yml", "status": f"❌ {type(exc).__name__}: {exc}", "pr": "—"}
                        )
                    continue

                if check not in CHECK_FILE_MAP:
                    continue
                file_path, _ = CHECK_FILE_MAP[check]
                if file_exists_on_branch(api_base, owner, repo_name, file_path, default_branch, token):
                    results.append(
                        {"repo": full_name, "check": check, "file": file_path, "status": "ℹ️ Already Exists", "pr": "—"}
                    )
                    continue

                gen_prompt = (
                    f"Generate a clean, production-ready `{file_path}` file for `{check}`.\n\n"
                    f"{repo_ctx}\n\n"
                    f"User instruction: {item_instruction or 'standard best-practice baseline'}\n"
                    f"Rules:\n"
                    f"- If the user instruction specifies GitHub usernames/teams (e.g. `@user`, `@org/team`) or file/path patterns (e.g. `/scripts/`, `*.py`, `*`), you MUST use those exact owners and path mappings.\n"
                    f"- Otherwise fall back to the repository's top contributors or owner.\n"
                    f"- Do NOT invent usernames not present in the user instruction or repository context.\n"
                    f"Return valid JSON with `content` (exact file contents) and `rationale` (1 sentence)."
                )
                generated = await _copilot_json(gen_prompt, FILE_GEN_SCHEMA, model, client=active_client)
                content = (generated.get("content") or "").strip() + "\n"
                rationale = (generated.get("rationale") or "Baseline governance configuration.").strip()
                if not content.strip():
                    results.append(
                        {"repo": full_name, "check": check, "file": file_path, "status": "❌ Empty Copilot Output", "pr": "—"}
                    )
                    continue
                safe_ok, safe_reason = validate_generated_file(
                    file_path,
                    content,
                    allowed_paths=[p for p, _ in CHECK_FILE_MAP.values()],
                )
                if not safe_ok:
                    results.append(
                        {"repo": full_name, "check": check, "file": file_path, "status": f"❌ Safe Output Blocked ({safe_reason})", "pr": "—"}
                    )
                    continue

                try:
                    pr_url = open_remediation_pr(
                        api_base=api_base,
                        owner=owner,
                        repo=repo_name,
                        default_branch=default_branch,
                        check=check,
                        file_path=file_path,
                        content=content,
                        rationale=rationale,
                        run_id=run_id,
                        token=token,
                        issue_url=issue_url,
                    )
                    results.append(
                        {"repo": full_name, "check": check, "file": file_path, "status": "✅ PR Opened", "pr": pr_url}
                    )
                except Exception as exc:  # noqa: BLE001
                    results.append(
                        {"repo": full_name, "check": check, "file": file_path, "status": f"❌ {type(exc).__name__}: {exc}", "pr": "—"}
                    )
    finally:
        if owns_client:
            await active_client.stop()

    return results


async def _async_main() -> int:
    """Execute `/go` autonomous PR remediation."""
    from copilot import CopilotClient  # type: ignore[import-not-found]

    api_base = os.environ.get("REPO360_API_BASE_URL", "https://api.github.com").rstrip("/")
    app_id = os.environ.get("REPO360_APP_ID", "").strip()
    private_key = os.environ.get("REPO360_APP_PRIVATE_KEY", "").strip()
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    gh_repo = os.environ.get("GH_REPO", "").strip()
    issue_number = os.environ.get("ISSUE_NUMBER", "").strip()
    issue_url = os.environ.get("ISSUE_URL", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "0").strip()
    run_url = os.environ.get("RUN_URL", "").strip()
    org_filter = os.environ.get("INPUT_ORG", "").strip()
    user_instruction = os.environ.get("COMMENT_REST", "").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()
    model = os.environ.get("COPILOT_MODEL", "").strip()
    summary_path = Path(os.environ.get("SUMMARY_PATH", "summary.md"))

    auth = GitHubAppAuth(app_id=app_id, private_key=private_key, api_base_url=api_base)
    repos = discover_accessible_repos(auth, api_base, org_filter)
    issue_context = fetch_issue_context(api_base, gh_repo, issue_number, gh_token)

    client = CopilotClient()
    await client.start()
    try:
        plan = await resolve_remediation_plan_async(
            user_instruction, issue_context, sorted(repos.keys()), model, client=client
        )
        results = await execute_remediation_plan_async(
            plan=plan,
            repos=repos,
            auth=auth,
            api_base=api_base,
            user_instruction=user_instruction,
            run_id=run_id,
            issue_url=issue_url,
            model=model,
            client=client,
        )
    finally:
        await client.stop()

    markdown = render_proceed_summary(results, run_url, actor=actor)
    summary_path.write_text(markdown, encoding="utf-8")
    print(f"Wrote {summary_path} ({len(markdown)} bytes)")
    return 0


def main() -> int:
    """Execute `/go` autonomous PR remediation."""
    return asyncio.run(_async_main())


if __name__ == "__main__":
    sys.exit(main())
