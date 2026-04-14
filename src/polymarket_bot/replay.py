from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from polymarket_bot.models import BookLevel, MarketCandidate, MarketSnapshot, OrderBook


class SnapshotStore:
    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def append(self, snapshot: MarketSnapshot) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_snapshot_to_dict(snapshot)) + "\n")

    def load_all(self) -> list[MarketSnapshot]:
        if not self.path.exists():
            return []

        snapshots: list[MarketSnapshot] = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                raw = line.strip()
                if not raw:
                    continue
                payload = json.loads(raw)
                snapshots.append(_snapshot_from_dict(payload))
        return snapshots


def _snapshot_to_dict(snapshot: MarketSnapshot) -> dict:
    return {
        "timestamp": snapshot.timestamp,
        "market": asdict(snapshot.market),
        "books_by_outcome": {
            outcome: {
                "token_id": book.token_id,
                "best_bid": book.best_bid,
                "best_ask": book.best_ask,
                "bids": [asdict(level) for level in book.bids],
                "asks": [asdict(level) for level in book.asks],
                "tick_size": book.tick_size,
                "min_order_size": book.min_order_size,
                "raw": book.raw,
            }
            for outcome, book in snapshot.books_by_outcome.items()
        },
    }


def _snapshot_from_dict(payload: dict) -> MarketSnapshot:
    market_payload = payload["market"]
    market = MarketCandidate(**market_payload)
    books_by_outcome = {
        outcome: OrderBook(
            token_id=book_payload["token_id"],
            best_bid=book_payload["best_bid"],
            best_ask=book_payload["best_ask"],
            bids=[BookLevel(**level) for level in book_payload.get("bids", [])],
            asks=[BookLevel(**level) for level in book_payload.get("asks", [])],
            tick_size=book_payload.get("tick_size"),
            min_order_size=book_payload.get("min_order_size"),
            raw=book_payload.get("raw", {}),
        )
        for outcome, book_payload in payload["books_by_outcome"].items()
    }
    return MarketSnapshot(timestamp=float(payload["timestamp"]), market=market, books_by_outcome=books_by_outcome)
