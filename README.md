# Polymarket BTC 5-Minute Trader

This project is the foundation for a Polymarket BTC 5-minute up/down trading system.

The goal is not to promise automatic profits. The goal is to build an execution-focused workflow that helps us:

- discover active BTC 5-minute markets
- monitor prices and order book conditions
- score potential entries
- enforce risk limits
- simulate decisions before any live trading logic is enabled

## Why This Shape

The public Polymarket docs separate market discovery, user analytics, and order book trading across different APIs:

- Gamma API: market discovery
- Data API: positions, trades, analytics
- CLOB API: order book, prices, and trading

That maps well to a bot architecture with distinct layers instead of one large script.

## Current Milestone

This first step sets up:

- project structure
- typed configuration and risk controls
- public API clients
- a dry-run strategy engine
- a CLI entry point

No live trading is enabled yet.

## Roadmap

1. Foundation
   Create the project structure, risk configuration, API client layer, and dry-run loop.
2. Discovery
   Add BTC 5-minute market discovery and token resolution so the bot can lock onto the correct up/down market every cycle.
3. Signal Engine
   Add market microstructure logic such as spread checks, imbalance checks, latency edge detection, and minimum expected value rules.
4. Paper Trading
   Record simulated entries and exits with fees, slippage, and cooldown logic.
5. Execution
   Add authenticated order placement only after we trust the dry-run metrics and guardrails.
6. Monitoring
   Add structured logs, PnL reporting, and health alerts.

## Quick Start

```bash
python -m polymarket_bot roadmap
python -m polymarket_bot doctor
python -m polymarket_bot sample-config
python -m polymarket_bot discover-live
python -m polymarket_bot discover-live --slug btc-updown-5m-1776124200
python -m polymarket_bot extract-slug "https://polymarket.com/event/btc-updown-5m-1776126300"
python -m polymarket_bot analyze-embed "https://polymarket.com/event/btc-updown-5m-1776126300"
python -m polymarket_bot auto-analyze --iterations 3 --limit 5
python -m polymarket_bot capture-daemon --iterations 0 --limit 5 --summary-every 10
python -m polymarket_bot serve-dashboard --host 127.0.0.1 --port 8765
python scripts/serve_dashboard.py
python -m polymarket_bot report-analyses
python -m polymarket_bot watch-live --iterations 5
python -m polymarket_bot paper-live --iterations 10
python -m polymarket_bot capture-live --iterations 10
python -m polymarket_bot replay
```

`analyze-embed` appends structured records to `logs/embed_analyses.jsonl` by default.
`capture-daemon` also writes unattended run events to `logs/daemon_events.jsonl` and a live summary snapshot to `logs/daemon_summary.json`.

## Notes

- Start in dry-run mode only.
- Treat this as an execution and risk-management project, not a guaranteed-profit machine.
- Polymarket APIs and market structures can change, so market discovery should stay flexible.
