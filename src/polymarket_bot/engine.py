from __future__ import annotations

import requests
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from polymarket_bot.models import (
    BotConfig,
    MarketCandidate,
    MarketSignalReport,
    OrderBook,
    OutcomeSignal,
    StrategyDecision,
)


class StrategyEngine:
    def __init__(self, config: BotConfig) -> None:
        self.config = config
        self.previous_midpoints: dict[str, float] = {}
        self.previous_imbalances: dict[str, float] = {}
        self.btc_price: float | None = None
        self.ml_model = LogisticRegression()
        self.scaler = StandardScaler()
        self.is_trained = False

    def fetch_btc_price(self) -> float | None:
        try:
            response = requests.get("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd", timeout=5)
            data = response.json()
            return data.get("bitcoin", {}).get("usd")
        except Exception:
            return None

    def evaluate_market(
        self,
        *,
        outcome_name: str,
        book: OrderBook,
        reference_price: float | None = None,
    ) -> StrategyDecision:
        if book.best_bid is None or book.best_ask is None:
            return StrategyDecision(action="skip", reason="No usable bid/ask yet.")

        spread_cents = (book.best_ask - book.best_bid) * 100
        if spread_cents > self.config.risk.max_spread_cents:
            return StrategyDecision(
                action="skip",
                reason=f"Spread too wide at {spread_cents:.2f}c.",
            )

        if self.config.strategy.require_orderbook_depth:
            top_bid_size = book.bids[0].size if book.bids else 0.0
            top_ask_size = book.asks[0].size if book.asks else 0.0
            min_size = self.config.strategy.min_top_level_size
            if top_bid_size < min_size or top_ask_size < min_size:
                return StrategyDecision(
                    action="skip",
                    reason="Top-of-book depth is below the configured threshold.",
                )

        midpoint = (book.best_bid + book.best_ask) / 2
        edge_bps = 0.0
        if reference_price is not None:
            edge_bps = (reference_price - midpoint) * 10_000

        if edge_bps >= self.config.risk.min_edge_bps:
            return StrategyDecision(
                action="watch",
                reason="Positive edge passed the minimum threshold in dry-run mode.",
                estimated_edge_bps=edge_bps,
                target_outcome=outcome_name,
            )

        if self.config.strategy.allow_spread_capture and spread_cents > 0:
            return StrategyDecision(
                action="watch",
                reason="Spread is tradeable, but no validated edge model exists yet.",
                estimated_edge_bps=edge_bps,
                target_outcome=outcome_name,
            )

        return StrategyDecision(action="skip", reason="No clear edge.")

    def evaluate_binary_market(
        self,
        *,
        market: MarketCandidate,
        books_by_outcome: dict[str, OrderBook],
    ) -> MarketSignalReport:
        self.btc_price = self.fetch_btc_price()
        outcome_signals: list[OutcomeSignal] = []

        for outcome_name, token_id in market.outcome_token_map().items():
            book = books_by_outcome.get(outcome_name)
            if book is None:
                continue

            midpoint = _midpoint(book)
            spread_cents = _spread_cents(book)
            imbalance_ratio = _imbalance_ratio(book)
            momentum = self._calculate_momentum(outcome_name, midpoint)
            imbalance_trend = self._calculate_imbalance_trend(outcome_name, imbalance_ratio)
            ml_score = self._ml_prediction(midpoint, spread_cents, imbalance_ratio, momentum, self.btc_price)
            reference_price = midpoint

            if midpoint is not None and spread_cents is not None:
                reference_price = midpoint + max(0.0, imbalance_ratio) * 0.01

            decision = self.evaluate_market(
                outcome_name=outcome_name,
                book=book,
                reference_price=reference_price,
            )

            # Enhance decision with new signals
            if decision.action == "watch":
                if momentum > 0.01 and outcome_name == "UP":  # Momentum up for UP
                    decision.reason += f" Momentum positive ({momentum:.4f})."
                if imbalance_trend > 0.05:
                    decision.reason += f" Imbalance increasing ({imbalance_trend:.4f})."
                if ml_score > 0.6:
                    decision.reason += f" ML confidence high ({ml_score:.2f})."

            if (
                decision.action == "watch"
                and imbalance_ratio < self.config.strategy.min_imbalance_ratio
                and decision.estimated_edge_bps < self.config.risk.min_edge_bps
            ):
                decision = StrategyDecision(
                    action="skip",
                    reason="Microstructure edge is too weak after imbalance filtering.",
                    estimated_edge_bps=decision.estimated_edge_bps,
                    target_outcome=decision.target_outcome,
                )

            outcome_signals.append(
                OutcomeSignal(
                    outcome_name=outcome_name,
                    token_id=token_id,
                    midpoint=midpoint,
                    spread_cents=spread_cents,
                    top_bid_size=book.bids[0].size if book.bids else 0.0,
                    top_ask_size=book.asks[0].size if book.asks else 0.0,
                    imbalance_ratio=imbalance_ratio,
                    decision=decision,
                )
            )

            # Update previous data
            if midpoint is not None:
                self.previous_midpoints[outcome_name] = midpoint
            self.previous_imbalances[outcome_name] = imbalance_ratio

        combined_midpoint_sum = _combined_midpoint_sum(outcome_signals)
        dislocation_cents = None
        if combined_midpoint_sum is not None:
            dislocation_cents = abs(1.0 - combined_midpoint_sum) * 100

        winner = _choose_winner(outcome_signals)
        headline_action = winner.decision.action if winner else "skip"
        headline_reason = winner.decision.reason if winner else "No usable outcome books were available."
        selected_outcome = winner.outcome_name if winner and winner.decision.action != "skip" else None

        if (
            dislocation_cents is not None
            and dislocation_cents >= self.config.strategy.min_cross_market_dislocation_cents
            and winner is not None
            and winner.decision.action == "watch"
        ):
            headline_reason = (
                f"{winner.decision.reason} Cross-market midpoint dislocation is {dislocation_cents:.2f}c."
            )

        return MarketSignalReport(
            question=market.question,
            slug=market.slug,
            end_date=market.end_date,
            selected_outcome=selected_outcome,
            headline_action=headline_action,
            headline_reason=headline_reason,
            combined_midpoint_sum=combined_midpoint_sum,
            cross_market_dislocation_cents=dislocation_cents,
            outcome_signals=outcome_signals,
        )

    def _calculate_momentum(self, outcome_name: str, current_midpoint: float | None) -> float:
        if current_midpoint is None or outcome_name not in self.previous_midpoints:
            return 0.0
        prev = self.previous_midpoints[outcome_name]
        return (current_midpoint - prev) / prev if prev != 0 else 0.0

    def _calculate_imbalance_trend(self, outcome_name: str, current_imbalance: float) -> float:
        if outcome_name not in self.previous_imbalances:
            return 0.0
        prev = self.previous_imbalances[outcome_name]
        return current_imbalance - prev

    def _ml_prediction(self, midpoint: float | None, spread_cents: float | None, imbalance: float, momentum: float, btc_price: float | None) -> float:
        if not self.is_trained or midpoint is None or spread_cents is None or btc_price is None:
            return 0.5  # Neutral
        features = [[midpoint, spread_cents, imbalance, momentum, btc_price]]
        features_scaled = self.scaler.transform(features)
        prob = self.ml_model.predict_proba(features_scaled)[0][1]  # Prob of UP
        return prob


def _midpoint(book: OrderBook) -> float | None:
    if book.best_bid is None or book.best_ask is None:
        return None
    return (book.best_bid + book.best_ask) / 2


def _spread_cents(book: OrderBook) -> float | None:
    if book.best_bid is None or book.best_ask is None:
        return None
    return (book.best_ask - book.best_bid) * 100


def _imbalance_ratio(book: OrderBook) -> float:
    top_bid_size = book.bids[0].size if book.bids else 0.0
    top_ask_size = book.asks[0].size if book.asks else 0.0
    denominator = top_bid_size + top_ask_size
    if denominator == 0:
        return 0.0
    return (top_bid_size - top_ask_size) / denominator


def _combined_midpoint_sum(outcome_signals: list[OutcomeSignal]) -> float | None:
    usable = [signal.midpoint for signal in outcome_signals if signal.midpoint is not None]
    if len(usable) < 2:
        return None
    return sum(usable)


def _choose_winner(outcome_signals: list[OutcomeSignal]) -> OutcomeSignal | None:
    if not outcome_signals:
        return None
    return max(
        outcome_signals,
        key=lambda signal: (
            0 if signal.decision.action == "skip" else 1,
            signal.decision.estimated_edge_bps,
            signal.imbalance_ratio,
            -(signal.spread_cents or 9999.0),
        ),
    )
