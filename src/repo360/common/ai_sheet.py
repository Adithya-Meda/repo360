"""Shared rendering utility for dedicated AI Recommendations worksheets."""

from __future__ import annotations

from typing import Any, Optional, Sequence, Tuple

AI_REC_HEADERS: Tuple[str, ...] = (
    "Priority",
    "Category",
    "Scope",
    "Finding",
    "Recommended Action",
    "Expected Impact",
)

AI_DISCLAIMER_NOTE: str = (
    "Note: AI recommendations are advisory and may contain inaccuracies. "
    "Review and validate all suggestions before applying or configuring them."
)


def render_ai_recommendations_sheet(
    wb: Any,
    ai_rows: Sequence[Sequence[Any]],
    title: str = "AI Recommendations",
    index: Optional[int] = 1,
) -> Any:
    """No-op: AI Recommendations tab is replaced by the consolidated post-scan AI Executive Summary."""
    del wb, ai_rows, title, index
    return None
