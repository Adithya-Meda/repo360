"""Shared concurrency utilities, adaptive worker scaling, and repository pruning helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, TypeVar

from .interrupts import is_shutting_down, iter_completed

T = TypeVar("T")
R = TypeVar("R")


def resolve_worker_count(
    requested_workers: Optional[int],
    item_count: int,
    max_cap: int = 32,
) -> int:
    """Resolve worker thread count for I/O-bound GitHub API workloads.

    When ``requested_workers`` is 0 or None, concurrency auto-tunes based on
    target volume (16 for small, 24 for medium, up to ``max_cap`` for large orgs)
    without being artificially bottlenecked by local CPU core count.
    """
    if item_count <= 1:
        return 1
    if requested_workers is not None and requested_workers > 0:
        return max(1, min(int(requested_workers), item_count))

    if item_count >= 250:
        target = min(max_cap, 32)
    elif item_count >= 50:
        target = min(max_cap, 24)
    else:
        target = min(max_cap, 16)
    return max(1, min(target, item_count))


def map_concurrent(
    items: Sequence[T],
    worker_fn: Callable[[T], R],
    max_workers: int = 0,
    max_cap: int = 32,
    thread_name_prefix: str = "repo360-worker",
) -> List[R]:
    """Execute ``worker_fn`` across ``items`` concurrently, preserving input order."""
    count = len(items)
    if count == 0:
        return []
    if count == 1:
        return [worker_fn(items[0])]

    workers = resolve_worker_count(max_workers, count, max_cap=max_cap)
    if workers <= 1:
        return [worker_fn(item) for item in items]

    results: List[Optional[R]] = [None] * count
    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=thread_name_prefix)
    try:
        future_to_idx = {
            executor.submit(worker_fn, item): idx for idx, item in enumerate(items)
        }
        for future in iter_completed(future_to_idx):
            idx = future_to_idx[future]
            results[idx] = future.result()
    except (KeyboardInterrupt, SystemExit):
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return results  # type: ignore[return-value]


AI_NOT_ENABLED_LABEL = "AI Not Enabled"
AI_NOT_ENABLED_MESSAGE = (
    "AI was not enabled for this run. Run 'repo360 setup' to configure an AI provider."
)
AI_DISCLAIMER_NOTE = (
    "Note: AI recommendations are advisory and may contain inaccuracies. "
    "Review and validate all suggestions before applying or configuring them."
)


def is_ai_live(ai_engine: Optional[Any]) -> bool:
    """Return True if an AI engine is available and not currently rate-limit tripped."""
    if ai_engine is None:
        return False
    is_avail_fn = getattr(ai_engine, "is_available", None)
    if callable(is_avail_fn) and is_avail_fn() is False:
        return False
    is_circuit_fn = getattr(ai_engine, "is_circuit_active", None)
    if callable(is_circuit_fn) and is_circuit_fn() is True:
        return False
    return True


def is_ai_disabled(ai_engine: Optional[Any]) -> bool:
    """Return True when an initialized AI engine is explicitly disabled or offline without circuit-breaker trip."""
    import os

    if ai_engine is None:
        return False
    if (
        str(getattr(ai_engine, "provider", "") or "").lower() == "copilot"
        or os.environ.get("REPO360_COPILOT_SUMMARY_ACTIVE") == "1"
    ):
        return False
    is_circuit_fn = getattr(ai_engine, "is_circuit_active", None)
    if callable(is_circuit_fn) and is_circuit_fn() is True:
        return False
    if getattr(ai_engine, "disabled_by_cli", False) is True:
        return True
    is_avail_fn = getattr(ai_engine, "is_available", None)
    if callable(is_avail_fn) and is_avail_fn() is False:
        return True
    if getattr(ai_engine, "enabled", True) is False:
        return True
    return False


def format_ai_scorecard_status(
    ai_engine: Optional[Any],
    enriched_count: Optional[int] = None,
) -> str:
    """Format a consistent terminal scorecard status string for the AI engine."""
    green = "\033[92m"
    yellow = "\033[93m"
    reset = "\033[0m"

    is_avail_fn = getattr(ai_engine, "is_available", None) if ai_engine is not None else None
    is_circuit_fn = getattr(ai_engine, "is_circuit_active", None) if ai_engine is not None else None
    is_fallback = (
        getattr(ai_engine, "is_fallback", False)
        or (
            getattr(ai_engine, "configured_model", "")
            and ai_engine.configured_model != getattr(ai_engine, "model_name", "")
        )
    )
    fallback_suffix = " - rate limit fallback" if is_fallback else ""

    if (
        ai_engine is not None
        and callable(is_avail_fn)
        and is_avail_fn() is True
        and callable(is_circuit_fn)
        and is_circuit_fn() is True
    ):
        model = getattr(ai_engine, "model_name", "Configured LLM")
        if enriched_count is not None:
            return f"{yellow}RATE LIMITED / FALLBACK ({model}{fallback_suffix} - {enriched_count} AI, remainder deterministic){reset}"
        return f"{yellow}RATE LIMITED / FALLBACK ({model}{fallback_suffix}){reset}"
    if is_ai_live(ai_engine):
        model = getattr(ai_engine, "model_name", "Configured LLM")
        return f"{green}ONLINE ({model}{fallback_suffix}){reset}"
    import os

    if (
        str(getattr(ai_engine, "provider", "") or "").lower() == "copilot"
        or os.environ.get("REPO360_COPILOT_SUMMARY_ACTIVE") == "1"
    ):
        return f"{green}COPILOT SUMMARY (Executive Summary via GitHub Copilot){reset}"
    return f"{yellow}NOT ENABLED (No AI provider configured; run 'repo360 setup' to enable){reset}"


def run_concurrent_ai(
    items: Sequence[T],
    enrich_fn: Callable[[T], R],
    ai_engine: Optional[Any] = None,
    max_workers: int = 8,
) -> List[R]:
    """Execute AI advisory calls concurrently with provider-aware rate-limit throttling."""
    if is_shutting_down():
        raise KeyboardInterrupt
    if not items:
        return []
    if not is_ai_live(ai_engine) or len(items) <= 1:
        return [enrich_fn(item) for item in items]

    rec_fn = getattr(ai_engine, "recommended_max_workers", None)
    capped_workers = max_workers
    if callable(rec_fn):
        # pylint: disable=not-callable
        candidate = rec_fn(max_workers)
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            capped_workers = max(1, min(max_workers, candidate))

    if capped_workers <= 1:
        return [enrich_fn(item) for item in items]

    return map_concurrent(
        items,
        enrich_fn,
        max_workers=min(capped_workers, len(items)),
        max_cap=capped_workers,
        thread_name_prefix="repo360-ai",
    )


def is_empty_repo(meta: Optional[Dict[str, Any]]) -> bool:
    """Return True only when repository metadata explicitly reports size == 0."""
    return isinstance(meta, dict) and meta.get("size") == 0


def is_dormant_repo(
    meta: Optional[Dict[str, Any]],
    since: Optional[datetime],
    parse_ts_fn: Optional[Callable[[str], datetime]] = None,
) -> bool:
    """Return True when metadata guarantees zero repository activity since ``since``."""
    if not isinstance(meta, dict):
        return False
    if meta.get("size") == 0:
        return True
    if since is None or parse_ts_fn is None:
        return False

    pushed_raw = meta.get("pushed_at")
    updated_raw = meta.get("updated_at")
    if not pushed_raw or not updated_raw:
        return False
    try:
        pushed_at = parse_ts_fn(pushed_raw)
        updated_at = parse_ts_fn(updated_raw)
        return pushed_at < since and updated_at < since
    except Exception:
        return False
