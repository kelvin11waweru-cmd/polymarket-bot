from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from time import time

from polymarket_bot.models import (
    BotConfig,
    MarketCandidate,
    MarketSignalReport,
    OutcomeSignal,
    PaperPortfolioState,
    PaperPosition,
    PaperTradeEvent,
)


class PaperTrader:
    def __init__(self, config: BotConfig) -> None:
        self.config = config
        self.state = PaperPortfolioState()
        self.journal_path = Path(config.paper.journal_path)

    def step(self, *, market: MarketCandidate, report: MarketSignalReport) -> list[PaperTradeEvent]:
        now = time()
        events: list[PaperTradeEvent] = []

        self._mark_to_market(report)

        if self.state.open_position is not None:
            exit_event = self._maybe_exit(now=now, report=report)
            if exit_event is not None:
                events.append(exit_event)

        if self.state.open_position is None:
            entry_event = self._maybe_enter(now=now, market=market, report=report)
            if entry_event is not None:
                events.append(entry_event)

        for event in events:
            self._write_event(event)

        return events

    def summary(self) -> dict[str, float | int | str | None]:
        position = self.state.open_position
        return {
            "trade_count": self.state.trade_count,
            "realized_pnl_usd": round(self.state.realized_pnl_usd, 4),
            "unrealized_pnl_usd": round(self.state.unrealized_pnl_usd, 4),
            "total_fees_usd": round(self.state.total_fees_usd, 4),
            "open_outcome": position.outcome_name if position else None,
            "open_entry_price": round(position.entry_price, 4) if position else None,
        }

    def _maybe_enter(
        self,
        *,
        now: float,
        market: MarketCandidate,
        report: MarketSignalReport,
    ) -> PaperTradeEvent | None:
        if report.headline_action != "watch" or report.selected_outcome is None:
            return None

        if self.state.realized_pnl_usd <= -self.config.risk.max_daily_loss_usd:
            return None

        if self.state.last_entry_timestamp is not None:
            elapsed = now - self.state.last_entry_timestamp
            if elapsed < self.config.risk.cooldown_seconds:
                return None

        signal = _find_signal(report, report.selected_outcome)
        if signal is None:
            return None

        if signal.midpoint is None:
            return None

        entry_price = min(0.9999, signal.midpoint + self.config.paper.slippage_cents / 100)
        if entry_price <= 0:
            return None

        notional = min(
            self.config.risk.max_notional_per_trade_usd,
            self.config.risk.max_open_notional_usd,
        )
        quantity = notional / entry_price
        fee_usd = notional * (self.config.paper.fee_bps / 10_000)

        self.state.open_position = PaperPosition(
            market_slug=market.slug,
            outcome_name=signal.outcome_name,
            token_id=signal.token_id,
            quantity=quantity,
            entry_price=entry_price,
            entry_notional_usd=notional,
            entry_timestamp=now,
            last_midpoint=signal.midpoint,
        )
        self.state.last_entry_timestamp = now
        self.state.trade_count += 1
        self.state.total_fees_usd += fee_usd

        return PaperTradeEvent(
            event_type="entry",
            timestamp=now,
            market_slug=market.slug,
            outcome_name=signal.outcome_name,
            price=entry_price,
            quantity=quantity,
            notional_usd=notional,
            fee_usd=fee_usd,
            realized_pnl_usd=0.0,
            reason=report.headline_reason,
        )

    def _maybe_exit(self, *, now: float, report: MarketSignalReport) -> PaperTradeEvent | None:
        position = self.state.open_position
        if position is None:
            return None

        signal = _find_signal(report, position.outcome_name)
        if signal is None or signal.midpoint is None:
            return None

        position.last_midpoint = signal.midpoint
        should_exit = False
        reason = "Hold position."

        if report.headline_action == "skip":
            should_exit = True
            reason = "Signal lost conviction."
        elif report.selected_outcome is not None and report.selected_outcome != position.outcome_name:
            should_exit = True
            reason = "Opposite outcome became preferred."
        elif now - position.entry_timestamp >= self.config.paper.max_hold_seconds:
            should_exit = True
            reason = "Maximum simulated hold time reached."

        if not should_exit:
            return None

        exit_price = max(0.0001, signal.midpoint - self.config.paper.slippage_cents / 100)
        notional = position.quantity * exit_price
        fee_usd = notional * (self.config.paper.fee_bps / 10_000)
        realized_pnl = (exit_price - position.entry_price) * position.quantity - fee_usd

        self.state.open_position = None
        self.state.realized_pnl_usd += realized_pnl
        self.state.unrealized_pnl_usd = 0.0
        self.state.total_fees_usd += fee_usd

        return PaperTradeEvent(
            event_type="exit",
            timestamp=now,
            market_slug=position.market_slug,
            outcome_name=position.outcome_name,
            price=exit_price,
            quantity=position.quantity,
            notional_usd=notional,
            fee_usd=fee_usd,
            realized_pnl_usd=realized_pnl,
            reason=reason,
        )

    def _mark_to_market(self, report: MarketSignalReport) -> None:
        position = self.state.open_position
        if position is None:
            self.state.unrealized_pnl_usd = 0.0
            return

        signal = _find_signal(report, position.outcome_name)
        if signal is None or signal.midpoint is None:
            return

        position.last_midpoint = signal.midpoint
        self.state.unrealized_pnl_usd = (signal.midpoint - position.entry_price) * position.quantity

    def _write_event(self, event: PaperTradeEvent) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self.journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(event)) + "\n")


def _find_signal(report: MarketSignalReport, outcome_name: str) -> OutcomeSignal | None:
    for signal in report.outcome_signals:
        if signal.outcome_name == outcome_name:
            return signal
    return None
