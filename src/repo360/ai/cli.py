"""Shared AI CLI argument definitions and validation for Repo360 subcommands."""

from __future__ import annotations

import argparse
from typing import Optional


def parse_yes_no(value: str) -> bool:
    """Parse a strict case-insensitive 'yes' or 'no' CLI option value."""
    normalized = value.strip().lower()
    if normalized == "yes":
        return True
    if normalized == "no":
        return False
    raise argparse.ArgumentTypeError(
        f"invalid choice: {value!r} (choose from 'yes', 'no')"
    )


def add_ai_cli_arguments(
    parser: argparse.ArgumentParser,
    help_text: Optional[str] = None,
) -> None:
    """Register unified '--external-ai {yes,no}' option (hidden alias: '--require-ai', default: no)."""
    parser.add_argument(
        "--external-ai",
        dest="external_ai",
        nargs="?",
        const=True,
        default=False,
        type=parse_yes_no,
        metavar="{yes,no}",
        help=help_text or "External AI insights: yes or no (default: no).",
    )
    parser.add_argument(
        "--require-ai",
        dest="external_ai",
        nargs="?",
        const=True,
        default=argparse.SUPPRESS,
        type=parse_yes_no,
        help=argparse.SUPPRESS,
    )


def resolve_ai_cli_flag(
    args: argparse.Namespace,
    parser: Optional[argparse.ArgumentParser] = None,
) -> bool:
    """Resolve effective external AI enablement from parsed '--external-ai' (or '--require-ai') CLI option."""
    del parser
    return bool(getattr(args, "external_ai", getattr(args, "require_ai", False)))
