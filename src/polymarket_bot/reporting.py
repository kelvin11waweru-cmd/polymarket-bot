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
    summary = analysis_summary_dict(records)
    if summary["total_records"] == 0:
        return ["No analysis records found."]

    lines = [
        f"total_records={summary['total_records']}",
        f"market_resolved={summary['market_resolved']}",
        f"market_lookup_failed={summary['market_lookup_failed']}",
        f"book_available={summary['book_available']}",
        f"book_unavailable={summary['book_unavailable']}",
        f"watch_actions={summary['watch_actions']}",
        f"skip_actions={summary['skip_actions']}",
        "",
        "top_reasons:",
    ]

    for reason, count in top_reason_items(records, limit=5):
        lines.append(f"  {count}x {reason}")

    best_markets = best_market_items(records, limit=5)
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
    summary = analysis_summary_dict(records)
    if summary["total_records"] == 0:
        return ["summary_total_records=0"]

    return [
        f"summary_total_records={summary['total_records']}",
        f"summary_market_resolved={summary['market_resolved']}",
        f"summary_market_lookup_failed={summary['market_lookup_failed']}",
        f"summary_book_available={summary['book_available']}",
        f"summary_book_unavailable={summary['book_unavailable']}",
        f"summary_watch_actions={summary['watch_actions']}",
        f"summary_skip_actions={summary['skip_actions']}",
    ]


def analysis_summary_dict(records: list[dict[str, Any]]) -> dict[str, int]:
    status_counts = Counter(record.get("status", "unknown") for record in records)
    book_counts = Counter(record.get("book_status", "unknown") for record in records)
    action_counts = Counter(
        record.get("signal", {}).get("headline_action", "none")
        for record in records
        if isinstance(record.get("signal"), dict)
    )
    return {
        "total_records": len(records),
        "market_resolved": status_counts.get("market_resolved", 0),
        "market_lookup_failed": status_counts.get("market_lookup_failed", 0),
        "book_available": book_counts.get("available", 0),
        "book_unavailable": book_counts.get("unavailable", 0),
        "watch_actions": action_counts.get("watch", 0),
        "skip_actions": action_counts.get("skip", 0),
    }


def top_reason_items(records: list[dict[str, Any]], limit: int = 5) -> list[tuple[str, int]]:
    reason_counts = Counter(
        record.get("signal", {}).get("headline_reason", record.get("book_error", record.get("status", "unknown")))
        for record in records
    )
    return reason_counts.most_common(limit)


def best_market_items(records: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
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
    return candidates[:limit]


def recent_analysis_items(records: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for record in records[-limit:]:
        market = record.get("market", {})
        signal = record.get("signal", {})
        items.append(
            {
                "timestamp": record.get("timestamp"),
                "slug": record.get("extracted_slug"),
                "status": record.get("status"),
                "book_status": record.get("book_status"),
                "question": market.get("question"),
                "headline_action": signal.get("headline_action"),
                "headline_reason": signal.get("headline_reason", record.get("book_error")),
                "selected_outcome": signal.get("selected_outcome"),
            }
        )
    return list(reversed(items))
