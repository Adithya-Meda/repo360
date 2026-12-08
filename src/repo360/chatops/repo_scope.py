"""Repository scope validation and GitHub App access verification for Repo360 ChatOps."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from repo360.auth.github_app_auth import GitHubAppAuth
from repo360.chatops.go_remediate import discover_accessible_repos


def parse_repo_filter(raw_filter: Optional[str] = None) -> List[str]:
    """Parse comma-separated repository names or `owner/repo` values from env or string."""
    val = os.environ.get("REPO360_REPO_FILTER", "") if raw_filter is None else raw_filter
    return [item.strip() for item in (val or "").split(",") if item.strip()]


def repo_matches_filter(owner: str, repo_name: str, raw_filter: Optional[str] = None) -> bool:
    """Return True when (owner, repo_name) matches `REPO360_REPO_FILTER` or no filter is set."""
    items = parse_repo_filter(raw_filter)
    if not items:
        return True
    full_low = f"{owner}/{repo_name}".lower()
    short_low = repo_name.lower()
    for token in items:
        tok_low = token.lower()
        if "/" in tok_low:
            if full_low == tok_low:
                return True
        elif short_low == tok_low:
            return True
    return False


def evaluate_repo_scope(
    requested_repos: Sequence[str],
    accessible_repo_map: Dict[str, Dict[str, object]],
    org_filter: str = "",
) -> Tuple[List[str], List[str]]:
    """Split requested repo tokens into accessible `owner/repo` targets and inaccessible tokens."""
    allowed_orgs = {o.strip().lower() for o in org_filter.split(",") if o.strip()} if org_filter else None
    by_full = {k.lower(): k for k in accessible_repo_map}
    by_short: Dict[str, List[str]] = {}
    for full_name in accessible_repo_map:
        owner, _, short = full_name.partition("/")
        if allowed_orgs and owner.lower() not in allowed_orgs:
            continue
        by_short.setdefault(short.lower(), []).append(full_name)

    accessible: List[str] = []
    missing: List[str] = []
    for req in requested_repos:
        tok = req.strip()
        if not tok:
            continue
        tok_low = tok.lower()
        if "/" in tok_low:
            matched = by_full.get(tok_low)
            if matched:
                if matched not in accessible:
                    accessible.append(matched)
            else:
                missing.append(tok)
        else:
            matches = by_short.get(tok_low, [])
            if matches:
                for m in matches:
                    if m not in accessible:
                        accessible.append(m)
            else:
                missing.append(tok)
    return accessible, missing


def render_no_access_warning(command: str, missing_repos: Sequence[str], actor: str = "") -> str:
    """Render a clear GitHub Issue warning when the GitHub App lacks access to requested repos."""
    repo_list = ", ".join(f"`{r}`" for r in missing_repos)
    who = f"**Requested by:** `@{actor}`\n\n" if actor else ""
    return (
        f"## ⚠️ Repo360 `/{command}` — Repository Access Warning\n\n"
        f"{who}"
        f"The Repo360 GitHub App does not have access to the requested repository/repositories: {repo_list}.\n\n"
        f"Please install or grant the GitHub App access to those repositories in GitHub Settings and try again.\n"
    )


def main() -> int:
    """CLI entrypoint for ChatOps repository scope verification."""
    raw_repos = os.environ.get("INPUT_REPOS", "").strip()
    requested = parse_repo_filter(raw_repos)
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    summary_path = Path(os.environ.get("SUMMARY_PATH", "repo360-summary.md"))

    if not requested:
        if output_path:
            with open(output_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write("has_access=true\naccessible_repos=\nmissing_repos=\n")
        return 0

    app_id = os.environ.get("REPO360_APP_ID", "").strip()
    private_key = os.environ.get("REPO360_APP_PRIVATE_KEY", "").strip()
    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    org_filter = os.environ.get("INPUT_ORG", "").strip()
    command = os.environ.get("REPO360_COMMAND", "audit").strip()
    actor = os.environ.get("COMMENT_ACTOR", "").strip()

    auth = GitHubAppAuth(app_id=app_id, private_key=private_key, api_base_url=api_base)
    accessible_map = discover_accessible_repos(auth, api_base, org_filter)
    accessible, missing = evaluate_repo_scope(requested, accessible_map, org_filter=org_filter)

    has_access = bool(accessible)
    if missing:
        print(f"::warning::GitHub App does not have access to requested repos: {', '.join(missing)}")

    if not has_access:
        summary_path.write_text(render_no_access_warning(command, missing, actor=actor), encoding="utf-8")

    if output_path:
        with open(output_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"has_access={'true' if has_access else 'false'}\n")
            fh.write(f"accessible_repos={','.join(accessible)}\n")
            fh.write(f"missing_repos={','.join(missing)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
