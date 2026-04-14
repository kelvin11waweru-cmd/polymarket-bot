from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from polymarket_bot.models import ActiveMarketSelection, BookLevel, MarketCandidate, OrderBook


def _get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    final_url = url
    if params:
        final_url = f"{url}?{urlencode(params)}"

    request = Request(
        final_url,
        headers={
            "Accept": "application/json",
            "User-Agent": "polymarket-bot/0.1 (+https://github.com/example/polymarket-bot)",
        },
    )

    with urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


@dataclass(slots=True)
class GammaClient:
    base_url: str = "https://gamma-api.polymarket.com"

    def list_events(
        self,
        *,
        limit: int = 10,
        offset: int = 0,
        active: bool = True,
        closed: bool = False,
    ) -> list[dict[str, Any]]:
        return _get_json(
            f"{self.base_url}/events",
            {"limit": limit, "offset": offset, "active": str(active).lower(), "closed": str(closed).lower()},
        )

    def list_markets(
        self,
        *,
        limit: int = 10,
        offset: int = 0,
        active: bool = True,
        closed: bool = False,
    ) -> list[dict[str, Any]]:
        return _get_json(
            f"{self.base_url}/markets",
            {"limit": limit, "offset": offset, "active": str(active).lower(), "closed": str(closed).lower()},
        )

    def get_market_by_slug(self, slug: str) -> list[dict[str, Any]]:
        return _get_json(f"{self.base_url}/markets", {"slug": slug})

    def get_market_candidate_by_slug(self, slug: str) -> MarketCandidate | None:
        markets = self.get_market_by_slug(slug)
        for market in markets:
            candidate = _market_candidate_from_payload(market, event_id=None, event_title=None)
            if candidate is not None:
                return candidate
        return None

    def find_btc_five_minute_candidates(self, limit: int = 50, target_slug: str | None = None) -> list[MarketCandidate]:
        if target_slug:
            exact = self.get_market_candidate_by_slug(target_slug)
            if exact is None:
                return []
            return [exact]

        results: list[MarketCandidate] = []
        seen_market_ids: set[str] = set()

        for event in self.list_events(limit=limit, active=True, closed=False):
            event_title = str(event.get("title", ""))
            event_id = _optional_str(event.get("id"))
            event_haystack = f"{event_title} {event.get('slug', '')}".lower()
            if "btc" not in event_haystack or "5 minute" not in event_haystack:
                continue

            for market in _event_markets(event):
                candidate = _market_candidate_from_payload(
                    market,
                    event_id=event_id,
                    event_title=event_title,
                )
                if candidate is None or candidate.market_id in seen_market_ids:
                    continue
                seen_market_ids.add(candidate.market_id)
                results.append(candidate)

        if results:
            return _sort_candidates(results)

        raw_markets = self.list_markets(limit=limit, active=True, closed=False)
        for market in raw_markets:
            candidate = _market_candidate_from_payload(market, event_id=None, event_title=None)
            if candidate is None or candidate.market_id in seen_market_ids:
                continue
            seen_market_ids.add(candidate.market_id)
            results.append(candidate)

        return _sort_candidates(results)

    def select_active_btc_five_minute_market(
        self,
        limit: int = 100,
        target_slug: str | None = None,
    ) -> ActiveMarketSelection:
        candidates = self.find_btc_five_minute_candidates(limit=limit, target_slug=target_slug)
        if not candidates:
            return ActiveMarketSelection(
                selected=None,
                candidates=[],
                selection_reason=_no_market_reason(target_slug),
            )

        selected = candidates[0]
        reason = (
            f"Selected the exact requested market slug: {target_slug}."
            if target_slug
            else "Selected the nearest active BTC 5-minute market with valid token mapping."
        )
        return ActiveMarketSelection(selected=selected, candidates=candidates, selection_reason=reason)


def _market_candidate_from_payload(
    market: dict[str, Any],
    *,
    event_id: str | None,
    event_title: str | None,
) -> MarketCandidate | None:
    question = str(market.get("question", ""))
    slug = str(market.get("slug", ""))
    haystack = f"{question} {slug} {event_title or ''}".lower()
    if not _matches_btc_five_minute_market(haystack):
        return None

    outcomes = _decode_json_list(market.get("outcomes"))
    outcome_prices = [float(x) for x in _decode_json_list(market.get("outcomePrices"))]
    token_ids = [str(x) for x in _extract_token_ids(market)]
    market_id = str(market.get("id", ""))
    if not market_id or len(outcomes) < 2 or len(token_ids) < 2:
        return None

    return MarketCandidate(
        market_id=market_id,
        event_id=event_id,
        event_title=event_title,
        slug=slug,
        question=question,
        active=bool(market.get("active", False)),
        end_date=_optional_str(market.get("endDate")),
        liquidity=_to_float(market.get("liquidity")),
        volume=_to_float(market.get("volume")),
        outcome_names=outcomes,
        outcome_prices=outcome_prices,
        token_ids=token_ids,
        raw=market,
    )


def _sort_candidates(candidates: list[MarketCandidate]) -> list[MarketCandidate]:
    return sorted(
        candidates,
        key=lambda candidate: (
            _seconds_until(candidate.end_date),
            -(candidate.liquidity or 0.0),
            -(candidate.volume or 0.0),
        ),
    )


@dataclass(slots=True)
class ClobClient:
    base_url: str = "https://clob.polymarket.com"

    def get_book(self, token_id: str) -> OrderBook:
        payload = _get_json(f"{self.base_url}/book", {"token_id": token_id})
        bids = [_level_from_payload(item) for item in payload.get("bids", [])]
        asks = [_level_from_payload(item) for item in payload.get("asks", [])]

        return OrderBook(
            token_id=token_id,
            best_bid=bids[0].price if bids else None,
            best_ask=asks[0].price if asks else None,
            bids=bids,
            asks=asks,
            tick_size=_to_float(payload.get("tick_size")),
            min_order_size=_to_float(payload.get("min_order_size")),
            raw=payload,
        )


def _decode_json_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [value]
        return parsed if isinstance(parsed, list) else [parsed]
    return [value]


def _extract_token_ids(market: dict[str, Any]) -> list[str]:
    if market.get("clobTokenIds") is not None:
        return [str(x) for x in _decode_json_list(market.get("clobTokenIds"))]

    tokens = market.get("tokens")
    if isinstance(tokens, list):
        token_ids: list[str] = []
        for item in tokens:
            token_id = item.get("token_id") or item.get("tokenId")
            if token_id is not None:
                token_ids.append(str(token_id))
        return token_ids

    return []


def _event_markets(event: dict[str, Any]) -> list[dict[str, Any]]:
    markets = event.get("markets")
    return markets if isinstance(markets, list) else []


def _matches_btc_five_minute_market(text: str) -> bool:
    normalized = text.lower()
    btc_markers = ("btc", "bitcoin")
    time_markers = ("5 minute", "5-minute", "5 minutes", "5m")
    direction_markers = ("up or down", "up/down", "updown", "up", "down")
    return (
        any(marker in normalized for marker in btc_markers)
        and any(marker in normalized for marker in time_markers)
        and any(marker in normalized for marker in direction_markers)
    )


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def _optional_str(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def _seconds_until(date_str: str | None) -> float:
    if not date_str:
        return float("inf")

    normalized = date_str.replace("Z", "+00:00")
    try:
        target = datetime.fromisoformat(normalized)
    except ValueError:
        return float("inf")

    now = datetime.now(UTC)
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    return abs((target - now).total_seconds())


def _level_from_payload(item: dict[str, Any]) -> BookLevel:
    return BookLevel(price=float(item["price"]), size=float(item["size"]))


def _no_market_reason(target_slug: str | None) -> str:
    if target_slug:
        return f"No BTC 5-minute market was found for the requested slug: {target_slug}"
    return "No active BTC 5-minute candidates were found in the current public feed."
