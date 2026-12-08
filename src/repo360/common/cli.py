"""Shared CLI argument definitions and bounded validators for Repo360 scan commands."""

from __future__ import annotations

import argparse
from typing import Callable, Optional

from ..ai import add_ai_cli_arguments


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
    add_ai_cli_arguments(
        parser,
        help_text=f"External AI {ai_subject}: yes or no (default: no).",
    )
    parser.add_argument(
        "--copilot-summary",
        action="store_true",
        help="Generate a GitHub Copilot Executive Summary.",
    )
    parser.add_argument(
        "--copilot-model",
        default="",
        metavar="MODEL",
        help="GitHub Copilot model ID for --copilot-summary.",
    )
