from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def load_analysis_records(path: str) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.exists():
        return []

    records: list[dict[str, Any]] = []
    with file_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            raw = line.strip()
            if not raw:
                continue
            records.append(json.loads(raw))
    return records


def build_analysis_report(records: list[dict[str, Any]]) -> list[str]:
    total = len(records)
    if total == 0:
        return ["No analysis records found."]

    status_counts = Counter(record.get("status", "unknown") for record in records)
    book_counts = Counter(record.get("book_status", "unknown") for record in records)
    action_counts = Counter(
        record.get("signal", {}).get("headline_action", "none")
        for record in records
        if isinstance(record.get("signal"), dict)
    )
    reason_counts = Counter(
        record.get("signal", {}).get("headline_reason", record.get("book_error", record.get("status", "unknown")))
        for record in records
    )

    successful = status_counts.get("market_resolved", 0)
    available_books = book_counts.get("available", 0)

    lines = [
        f"total_records={total}",
        f"market_resolved={successful}",
        f"market_lookup_failed={status_counts.get('market_lookup_failed', 0)}",
        f"book_available={available_books}",
        f"book_unavailable={book_counts.get('unavailable', 0)}",
        f"watch_actions={action_counts.get('watch', 0)}",
        f"skip_actions={action_counts.get('skip', 0)}",
        "",
        "top_reasons:",
    ]

    for reason, count in reason_counts.most_common(5):
        lines.append(f"  {count}x {reason}")

    best_markets = _best_markets(records)
    lines.append("")
    lines.append("best_markets:")
    if not best_markets:
        lines.append("  none")
    else:
        for item in best_markets:
            lines.append(
                f"  slug={item['slug']} | action={item['action']} | outcome={item['selected_outcome']} | "
                f"dislocation_cents={item['dislocation_cents']} | reason={item['reason']}"
            )

    return lines


def build_analysis_summary(records: list[dict[str, Any]]) -> list[str]:
    total = len(records)
    if total == 0:
        return ["summary_total_records=0"]

    status_counts = Counter(record.get("status", "unknown") for record in records)
    book_counts = Counter(record.get("book_status", "unknown") for record in records)
    action_counts = Counter(
        record.get("signal", {}).get("headline_action", "none")
        for record in records
        if isinstance(record.get("signal"), dict)
    )

    return [
        f"summary_total_records={total}",
        f"summary_market_resolved={status_counts.get('market_resolved', 0)}",
        f"summary_market_lookup_failed={status_counts.get('market_lookup_failed', 0)}",
        f"summary_book_available={book_counts.get('available', 0)}",
        f"summary_book_unavailable={book_counts.get('unavailable', 0)}",
        f"summary_watch_actions={action_counts.get('watch', 0)}",
        f"summary_skip_actions={action_counts.get('skip', 0)}",
    ]


def _best_markets(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for record in records:
        signal = record.get("signal")
        market = record.get("market")
        if not isinstance(signal, dict) or not isinstance(market, dict):
            continue
        candidates.append(
            {
                "slug": market.get("slug"),
                "action": signal.get("headline_action"),
                "selected_outcome": signal.get("selected_outcome"),
                "dislocation_cents": round(signal.get("cross_market_dislocation_cents") or 0.0, 4),
                "reason": signal.get("headline_reason"),
            }
        )

    candidates.sort(
        key=lambda item: (
            0 if item["action"] == "skip" else 1,
            item["dislocation_cents"],
        ),
        reverse=True,
    )
    return candidates[:5]
