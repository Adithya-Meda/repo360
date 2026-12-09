"""Shared CLI argument definitions and bounded validators for Repo360 scan commands."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..ai import add_ai_cli_arguments  # noqa: F401
from .text import pluralize


class Repo360HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Consistent, spacious CLI help formatter across all Repo360 commands."""

    def __init__(
        self,
        prog: str,
        indent_increment: int = 2,
        max_help_position: int = 40,
        width: int = 120,
    ) -> None:
        super().__init__(
            prog,
            indent_increment=indent_increment,
            max_help_position=max_help_position,
            width=width,
        )


def make_bounded_int_parser(min_value: int, max_value: Optional[int] = None) -> Callable[[str], int]:
    """Return an argparse type converter enforcing ``min_value <= value <= max_value``."""

    def _parse(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"invalid integer value: {value!r}") from exc
        if max_value is not None and (parsed < min_value or parsed > max_value):
            raise argparse.ArgumentTypeError(f"must be between {min_value} and {max_value}")
        if parsed < min_value:
            raise argparse.ArgumentTypeError(f"must be >= {min_value}")
        return parsed

    return _parse


parse_workers_arg = make_bounded_int_parser(0, 32)
parse_days_in_year_arg = make_bounded_int_parser(1, 365)
parse_lookback_arg = make_bounded_int_parser(0)
parse_max_runs_arg = make_bounded_int_parser(0, 1000)


def add_common_scan_arguments(
    parser: argparse.ArgumentParser,
    *,
    ai_subject: str,
    include_lookback: bool = True,
    output_dir_default: str = "./repo360-output",
) -> None:
    """Register unified organization, output, scope, worker, and AI options."""
    parser.add_argument(
        "--org",
        default="",
        metavar="ORGS",
        help="Comma-separated orgs (default: all).",
    )
    parser.add_argument(
        "--output-dir",
        default=output_dir_default,
        metavar="DIR",
        help="Output directory for .xlsx reports (default: ./repo360-output).",
    )
    if include_lookback:
        parser.add_argument(
            "--lookback-days",
            type=parse_lookback_arg,
            default=90,
            metavar="DAYS",
            help="Lookback window in days (0=all; default: 90).",
        )
    parser.add_argument(
        "--include-archived",
        action="store_true",
        help="Include archived repos (default: skipped).",
    )
    parser.add_argument(
        "--workers",
        "--worker",
        type=parse_workers_arg,
        default=0,
        metavar="N",
        help="Worker threads (0=auto, 1-32; default: 0).",
    )


def load_scan_credentials(
    resolve_fn: Callable[[], Dict[str, Any]],
) -> Optional[Tuple[Dict[str, Any], str, str, str]]:
    """Load and validate GitHub App credentials, printing a clear error if unconfigured."""
    creds = resolve_fn()
    app_id = creds.get("app_id")
    private_key = creds.get("private_key")
    api_base_url = creds.get("api_base_url", "https://api.github.com")
    if not app_id or not private_key:
        print("\n\033[91m[FAIL] Missing GitHub App credentials.\033[0m")
        print("Run 'repo360 setup' or configure REPO360_APP_ID and REPO360_APP_PRIVATE_KEY.\n")
        return None
    return creds, app_id, private_key, api_base_url


def discover_scan_orgs(
    auth: Any,
    org_arg: str,
    discover_fn: Callable[..., List[str]],
    discovery_note: str = "",
) -> Optional[Tuple[Optional[List[str]], List[str]]]:
    """Discover installed GitHub App organizations and print standard progress messages."""
    org_filter = [o.strip() for o in org_arg.split(",") if o.strip()] if org_arg else None
    discovered_orgs = discover_fn(auth=auth, org_filter=org_filter)
    if not discovered_orgs:
        target_noun = "organization" if (org_filter and len(org_filter) == 1) else "organizations"
        print(f"\033[91m[FAIL] No active GitHub App installations found for the specified {target_noun}.\033[0m\n")
        return None
    org_list_str = ", ".join(discovered_orgs)
    print(
        f"\033[96m[INFO]\033[0m Discovered "
        f"{pluralize(len(discovered_orgs), 'organization', include_count=True)} "
        f"with GitHub App installed: {org_list_str}"
    )
    suffix = f" {discovery_note}" if discovery_note else ""
    print(f"\033[96m[INFO]\033[0m Auto-discovering repositories directly from GitHub App installations{suffix}...")
    return org_filter, discovered_orgs
