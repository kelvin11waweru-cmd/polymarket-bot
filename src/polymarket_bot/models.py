from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class MarketLookupConfig:
    asset: str = "BTC"
    window_minutes: int = 5
    max_candidates: int = 10
    target_slug: str | None = None


@dataclass(slots=True)
class RiskConfig:
    max_notional_per_trade_usd: float = 50.0
    max_open_notional_usd: float = 150.0
    max_daily_loss_usd: float = 75.0
    min_edge_bps: int = 40
    max_spread_cents: int = 4
    cooldown_seconds: int = 20
    enable_dynamic_sizing: bool = True
    stop_loss_pct: float = 0.05  # 5% stop loss
    take_profit_pct: float = 0.10  # 10% take profit


@dataclass(slots=True)
class StrategyConfig:
    require_orderbook_depth: bool = True
    min_top_level_size: float = 25.0
    allow_momentum_entries: bool = False
    allow_spread_capture: bool = True
    min_imbalance_ratio: float = 0.15
    min_cross_market_dislocation_cents: float = 1.0
    momentum_threshold: float = 0.005  # 0.5% change
    imbalance_trend_threshold: float = 0.02


@dataclass(slots=True)
class PaperConfig:
    enabled: bool = True
    journal_path: str = "logs/paper_trades.jsonl"
    fee_bps: float = 0.0
    slippage_cents: float = 1.0
    max_hold_seconds: int = 45


@dataclass(slots=True)
class ReplayConfig:
    snapshot_path: str = "logs/market_snapshots.jsonl"


@dataclass(slots=True)
class AnalysisConfig:
    log_path: str = "logs/embed_analyses.jsonl"


@dataclass(slots=True)
class DaemonConfig:
    event_log_path: str = "logs/daemon_events.jsonl"
    summary_path: str = "logs/daemon_summary.json"


@dataclass(slots=True)
class DashboardConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    recent_limit: int = 20
    refresh_seconds: int = 5


@dataclass(slots=True)
class BotConfig:
    mode: str = "dry_run"
    poll_interval_seconds: float = 2.0
    market_lookup: MarketLookupConfig = field(default_factory=MarketLookupConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    paper: PaperConfig = field(default_factory=PaperConfig)
    replay: ReplayConfig = field(default_factory=ReplayConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "BotConfig":
        return cls(
            mode=str(payload.get("mode", "dry_run")),
            poll_interval_seconds=float(payload.get("poll_interval_seconds", 2.0)),
            market_lookup=MarketLookupConfig(**payload.get("market_lookup", {})),
            risk=RiskConfig(**payload.get("risk", {})),
            strategy=StrategyConfig(**payload.get("strategy", {})),
            paper=PaperConfig(**payload.get("paper", {})),
            replay=ReplayConfig(**payload.get("replay", {})),
            analysis=AnalysisConfig(**payload.get("analysis", {})),
            daemon=DaemonConfig(**payload.get("daemon", {})),
            dashboard=DashboardConfig(**payload.get("dashboard", {})),
        )


@dataclass(slots=True)
class MarketCandidate:
    market_id: str
    event_id: str | None
    event_title: str | None
    slug: str
    question: str
    active: bool
    end_date: str | None
    liquidity: float | None
    volume: float | None
    outcome_names: list[str]
    outcome_prices: list[float]
    token_ids: list[str]
    raw: dict[str, Any]

    def outcome_token_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for index, outcome in enumerate(self.outcome_names):
            if index < len(self.token_ids):
                mapping[outcome.upper()] = self.token_ids[index]
        return mapping


@dataclass(slots=True)
class ActiveMarketSelection:
    selected: MarketCandidate | None
    candidates: list[MarketCandidate]
    selection_reason: str


@dataclass(slots=True)
class BookLevel:
    price: float
    size: float


@dataclass(slots=True)
class OrderBook:
    token_id: str
    best_bid: float | None
    best_ask: float | None
    bids: list[BookLevel]
    asks: list[BookLevel]
    tick_size: float | None
    min_order_size: float | None
    raw: dict[str, Any]


@dataclass(slots=True)
class StrategyDecision:
    action: str
    reason: str
    estimated_edge_bps: float = 0.0
    target_outcome: str | None = None


@dataclass(slots=True)
class OutcomeSignal:
    outcome_name: str
    token_id: str
    midpoint: float | None
    spread_cents: float | None
    top_bid_size: float
    top_ask_size: float
    imbalance_ratio: float
    decision: StrategyDecision


@dataclass(slots=True)
class MarketSignalReport:
    question: str
    slug: str
    end_date: str | None
    selected_outcome: str | None
    headline_action: str
    headline_reason: str
    combined_midpoint_sum: float | None
    cross_market_dislocation_cents: float | None
    outcome_signals: list[OutcomeSignal]


@dataclass(slots=True)
class PaperPosition:
    market_slug: str
    outcome_name: str
    token_id: str
    quantity: float
    entry_price: float
    entry_notional_usd: float
    entry_timestamp: float
    last_midpoint: float | None = None


@dataclass(slots=True)
class PaperTradeEvent:
    event_type: str
    timestamp: float
    market_slug: str
    outcome_name: str
    price: float
    quantity: float
    notional_usd: float
    fee_usd: float
    realized_pnl_usd: float
    reason: str


@dataclass(slots=True)
class PaperPortfolioState:
    open_position: PaperPosition | None = None
    realized_pnl_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    total_fees_usd: float = 0.0
    last_entry_timestamp: float | None = None
    trade_count: int = 0


@dataclass(slots=True)
class MarketSnapshot:
    timestamp: float
    market: MarketCandidate
    books_by_outcome: dict[str, OrderBook]
