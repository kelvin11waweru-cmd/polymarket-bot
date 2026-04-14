from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from time import time as now_ts
from urllib.error import HTTPError, URLError

from polymarket_bot.analysis_log import AnalysisLog
from polymarket_bot.clients import ClobClient, GammaClient
from polymarket_bot.config import load_config
from polymarket_bot.daemon_log import DaemonLog
from polymarket_bot.dashboard import DashboardServerConfig, serve_dashboard
from polymarket_bot.embed import extract_slug
from polymarket_bot.engine import StrategyEngine
from polymarket_bot.models import BotConfig, MarketCandidate, MarketSnapshot, OrderBook
from polymarket_bot.paper import PaperTrader
from polymarket_bot.live_trader import LiveTrader
from polymarket_bot.replay import SnapshotStore
from polymarket_bot.reporting import (
    analysis_summary_dict,
    build_analysis_report,
    build_analysis_summary,
    load_analysis_records,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Polymarket BTC 5-minute trader foundation.")
    parser.add_argument("--config", help="Path to a JSON config file.", default=None)

    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("roadmap", help="Print the current development roadmap.")
    subparsers.add_parser("doctor", help="Validate local configuration assumptions.")
    subparsers.add_parser("sample-config", help="Print a sample config JSON document.")

    scan = subparsers.add_parser("scan", help="Find BTC 5-minute candidates from public market data.")
    scan.add_argument("--limit", type=int, default=50, help="How many active markets to inspect.")
    scan.add_argument("--slug", default=None, help="Optional exact Polymarket market slug.")

    discover = subparsers.add_parser("discover-live", help="Select the most likely active BTC 5-minute market.")
    discover.add_argument("--slug", default=None, help="Optional exact Polymarket market slug.")

    watch = subparsers.add_parser("watch-live", help="Watch the active BTC 5-minute market in dry-run mode.")
    watch.add_argument("--iterations", type=int, default=5, help="How many polling cycles to run.")
    watch.add_argument("--slug", default=None, help="Optional exact Polymarket market slug.")

    paper = subparsers.add_parser("paper-live", help="Run paper trading against the active BTC 5-minute market.")
    paper.add_argument("--iterations", type=int, default=10, help="How many polling cycles to run.")
    paper.add_argument("--slug", default=None, help="Optional exact Polymarket market slug.")

    capture = subparsers.add_parser("capture-live", help="Capture live market snapshots for replay.")
    capture.add_argument("--iterations", type=int, default=10, help="How many polling cycles to capture.")
    capture.add_argument("--slug", default=None, help="Optional exact Polymarket market slug.")

    replay = subparsers.add_parser("replay", help="Replay captured snapshots through the paper trader.")
    replay.add_argument("--limit", type=int, default=None, help="Optional maximum number of snapshots to replay.")

    extract = subparsers.add_parser("extract-slug", help="Extract a Polymarket market slug from text or an embed snippet.")
    extract.add_argument("text", help="Embed HTML, event URL, or raw slug text.")

    inspect_embed = subparsers.add_parser(
        "inspect-embed",
        help="Extract a slug from embed text and run exact market discovery.",
    )
    inspect_embed.add_argument("text", help="Embed HTML, event URL, or raw slug text.")

    analyze_embed = subparsers.add_parser(
        "analyze-embed",
        help="Extract a slug from embed text and run one-shot market, book, and paper-trade analysis.",
    )
    analyze_embed.add_argument("text", help="Embed HTML, event URL, or raw slug text.")

    auto_analyze = subparsers.add_parser(
        "auto-analyze",
        help="Scan BTC 5-minute candidates and analyze each one over repeated cycles.",
    )
    auto_analyze.add_argument("--iterations", type=int, default=3, help="How many scan cycles to run.")
    auto_analyze.add_argument("--limit", type=int, default=5, help="How many candidate markets to analyze per cycle.")

    daemon = subparsers.add_parser(
        "capture-daemon",
        help="Run long-lived BTC 5-minute scanning with periodic summary output.",
    )
    daemon.add_argument("--iterations", type=int, default=0, help="How many cycles to run. Use 0 to run until stopped.")
    daemon.add_argument("--limit", type=int, default=5, help="How many candidate markets to analyze per cycle.")
    daemon.add_argument("--summary-every", type=int, default=10, help="How many cycles between summary prints.")

    subparsers.add_parser(
        "report-analyses",
        help="Summarize the structured embed analysis log.",
    )

    dashboard = subparsers.add_parser(
        "serve-dashboard",
        help="Run the local web dashboard for collector status and analysis logs.",
    )
    dashboard.add_argument("--host", default=None, help="Optional host override.")
    dashboard.add_argument("--port", type=int, default=None, help="Optional port override.")

    inspect = subparsers.add_parser("inspect-book", help="Inspect one token's public order book.")
    inspect.add_argument("token_id", help="Polymarket CLOB token id.")
    inspect.add_argument("--outcome", default="UNKNOWN", help="Outcome label for dry-run evaluation.")
    inspect.add_argument("--reference-price", type=float, default=None, help="Optional fair-value estimate.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)

    # Determine trading mode
    trading_mode = getattr(config, "mode", "dry_run")
    # Credentials for live trading (should be set in config or env)
    signer = getattr(config, "signer", None)
    api_creds = getattr(config, "api_creds", None)
    signature_type = getattr(config, "signature_type", None)
    funder_address = getattr(config, "funder_address", None)

    match args.command:
        case "roadmap":
            print(_roadmap_text())
            return 0
        case "doctor":
            return _run_doctor(config)
        case "sample-config":
            print(json.dumps(asdict(BotConfig()), indent=2))
            return 0
        case "scan":
            return _run_scan(config, args.limit, args.slug)
        case "discover-live":
            return _run_discover_live(config, args.slug)
        case "watch-live":
            return _run_watch_live(config, args.iterations, args.slug)
        case "paper-live":
            if trading_mode == "live":
                return _run_live_trading(config, args.iterations, args.slug, signer, api_creds, signature_type, funder_address)
            else:
                return _run_paper_live(config, args.iterations, args.slug)
        def _run_live_trading(config: BotConfig, iterations: int, slug: str | None, signer, api_creds, signature_type, funder_address) -> int:
            """Run live trading using MCP server integration."""
            engine = StrategyEngine(config)
            trader = LiveTrader(config, signer, api_creds, signature_type, funder_address)
            resolved = _load_market_books(config, slug)
            if resolved is None:
                return 1
            market, books_by_outcome = resolved

            print(f"LIVE trading market: {market.question}")
            print(f"slug={market.slug}")
            print(f"end_date={market.end_date}")

            for iteration in range(1, iterations + 1):
                if iteration > 1:
                    refreshed = _load_market_books(config, slug, quiet=True)
                    if refreshed is None:
                        return 1
                    market, books_by_outcome = refreshed

                report = engine.evaluate_binary_market(market=market, books_by_outcome=books_by_outcome)
                print("")
                print(f"iteration={iteration}")
                print(f"headline_action={report.headline_action}")
                print(f"selected_outcome={report.selected_outcome}")
                print(f"headline_reason={report.headline_reason}")
                # Place order if signal is strong
                if report.headline_action == "watch" and report.selected_outcome:
                    signal = next((s for s in report.outcome_signals if s.outcome_name == report.selected_outcome), None)
                    if signal and signal.midpoint:
                        # Example: Place a BUY order for selected outcome
                        token_id = signal.token_id
                        price = min(0.9999, signal.midpoint + config.paper.slippage_cents / 100)
                        size = config.risk.max_notional_per_trade_usd / price
                        side = "BUY" if report.selected_outcome.upper() == "UP" else "SELL"
                        tick_size = books_by_outcome[report.selected_outcome].tick_size or 0.01
                        neg_risk = False
                        print(f"Placing LIVE order: token_id={token_id} price={price} size={size} side={side}")
                        try:
                            resp = trader.place_order(token_id, price, size, side, tick_size, neg_risk)
                            print(f"Order response: {resp}")
                        except Exception as e:
                            print(f"Order placement failed: {e}")
                if iteration < iterations:
                    time.sleep(config.poll_interval_seconds)
            return 0
        case "capture-live":
            return _run_capture_live(config, args.iterations, args.slug)
        case "replay":
            return _run_replay(config, args.limit)
        case "extract-slug":
            return _run_extract_slug(args.text)
        case "inspect-embed":
            return _run_inspect_embed(config, args.text)
        case "analyze-embed":
            return _run_analyze_embed(config, args.text)
        case "auto-analyze":
            return _run_auto_analyze(config, args.iterations, args.limit)
        case "capture-daemon":
            return _run_capture_daemon(config, args.iterations, args.limit, args.summary_every)
        case "report-analyses":
            return _run_report_analyses(config)
        case "serve-dashboard":
            return _run_serve_dashboard(config, args.host, args.port)
        case "inspect-book":
            return _run_inspect_book(config, args.token_id, args.outcome, args.reference_price)
        case _:
            parser.print_help()
            return 1


def _run_doctor(config: BotConfig) -> int:
    messages = [
        f"mode={config.mode}",
        f"poll_interval_seconds={config.poll_interval_seconds}",
        f"asset={config.market_lookup.asset}",
        f"window_minutes={config.market_lookup.window_minutes}",
        f"max_notional_per_trade_usd={config.risk.max_notional_per_trade_usd}",
        "live trading disabled in this milestone",
    ]
    print("\n".join(messages))
    return 0


def _resolve_target_slug(config: BotConfig, cli_slug: str | None) -> str | None:
    return cli_slug or config.market_lookup.target_slug


def _run_scan(config: BotConfig, limit: int, slug: str | None) -> int:
    client = GammaClient()
    target_slug = _resolve_target_slug(config, slug)
    try:
        candidates = client.find_btc_five_minute_candidates(limit=limit, target_slug=target_slug)
    except (HTTPError, URLError) as exc:
        print(f"Unable to scan public Polymarket data: {exc}")
        return 1
    if not candidates:
        print("No BTC 5-minute candidates found in the current sample.")
        return 0

    for candidate in candidates:
        print(candidate.question)
        print(f"  slug={candidate.slug}")
        print(f"  event_title={candidate.event_title}")
        print(f"  end_date={candidate.end_date}")
        print(f"  liquidity={candidate.liquidity}")
        print(f"  token_ids={candidate.token_ids}")
        print(f"  prices={candidate.outcome_prices}")
    return 0


def _run_discover_live(config: BotConfig, slug: str | None) -> int:
    client = GammaClient()
    target_slug = _resolve_target_slug(config, slug)
    try:
        selection = client.select_active_btc_five_minute_market(limit=100, target_slug=target_slug)
    except (HTTPError, URLError) as exc:
        print(f"Unable to discover the live BTC 5-minute market: {exc}")
        return 1
    print(selection.selection_reason)
    if selection.selected is None:
        return 0

    market = selection.selected
    print(f"question={market.question}")
    print(f"event_title={market.event_title}")
    print(f"slug={market.slug}")
    print(f"end_date={market.end_date}")
    print(f"liquidity={market.liquidity}")
    print(f"volume={market.volume}")
    for outcome, token_id in market.outcome_token_map().items():
        print(f"{outcome}_token_id={token_id}")
    return 0


def _run_watch_live(config: BotConfig, iterations: int, slug: str | None) -> int:
    engine = StrategyEngine(config)
    resolved = _load_market_books(config, slug)
    if resolved is None:
        return 1
    market, books_by_outcome = resolved

    print(f"Watching market: {market.question}")
    print(f"slug={market.slug}")
    print(f"end_date={market.end_date}")
    print(f"poll_interval_seconds={config.poll_interval_seconds}")

    for iteration in range(1, iterations + 1):
        if iteration > 1:
            refreshed = _load_market_books(config, slug, quiet=True)
            if refreshed is None:
                return 1
            market, books_by_outcome = refreshed

        report = engine.evaluate_binary_market(market=market, books_by_outcome=books_by_outcome)
        print("")
        print(f"iteration={iteration}")
        print(f"headline_action={report.headline_action}")
        print(f"headline_reason={report.headline_reason}")
        print(f"selected_outcome={report.selected_outcome}")
        print(f"combined_midpoint_sum={_format_optional(report.combined_midpoint_sum)}")
        print(f"cross_market_dislocation_cents={_format_optional(report.cross_market_dislocation_cents)}")
        for signal in report.outcome_signals:
            print(
                " | ".join(
                    [
                        f"outcome={signal.outcome_name}",
                        f"midpoint={_format_optional(signal.midpoint)}",
                        f"spread_cents={_format_optional(signal.spread_cents)}",
                        f"imbalance_ratio={signal.imbalance_ratio:.4f}",
                        f"edge_bps={signal.decision.estimated_edge_bps:.2f}",
                        f"decision={signal.decision.action}",
                        f"reason={signal.decision.reason}",
                    ]
                )
            )
        if iteration < iterations:
            time.sleep(config.poll_interval_seconds)
    return 0


def _run_paper_live(config: BotConfig, iterations: int, slug: str | None) -> int:
    engine = StrategyEngine(config)
    trader = PaperTrader(config)
    resolved = _load_market_books(config, slug)
    if resolved is None:
        return 1
    market, books_by_outcome = resolved

    print(f"Paper trading market: {market.question}")
    print(f"slug={market.slug}")
    print(f"end_date={market.end_date}")
    print(f"journal_path={config.paper.journal_path}")

    for iteration in range(1, iterations + 1):
        if iteration > 1:
            refreshed = _load_market_books(config, slug, quiet=True)
            if refreshed is None:
                return 1
            market, books_by_outcome = refreshed

        report = engine.evaluate_binary_market(market=market, books_by_outcome=books_by_outcome)
        events = trader.step(market=market, report=report)
        summary = trader.summary()

        print("")
        print(f"iteration={iteration}")
        print(f"headline_action={report.headline_action}")
        print(f"selected_outcome={report.selected_outcome}")
        print(f"headline_reason={report.headline_reason}")
        if events:
            for event in events:
                print(
                    " | ".join(
                        [
                            f"paper_event={event.event_type}",
                            f"outcome={event.outcome_name}",
                            f"price={event.price:.4f}",
                            f"quantity={event.quantity:.4f}",
                            f"realized_pnl_usd={event.realized_pnl_usd:.4f}",
                            f"reason={event.reason}",
                        ]
                    )
                )
        else:
            print("paper_event=none")
        print(f"realized_pnl_usd={summary['realized_pnl_usd']:.4f}")
        print(f"unrealized_pnl_usd={summary['unrealized_pnl_usd']:.4f}")
        print(f"total_fees_usd={summary['total_fees_usd']:.4f}")
        print(f"open_outcome={summary['open_outcome']}")
        if iteration < iterations:
            time.sleep(config.poll_interval_seconds)
    return 0


def _run_capture_live(config: BotConfig, iterations: int, slug: str | None) -> int:
    store = SnapshotStore(config.replay.snapshot_path)
    resolved = _load_market_books(config, slug)
    if resolved is None:
        return 1
    market, books_by_outcome = resolved

    print(f"Capturing market: {market.question}")
    print(f"slug={market.slug}")
    print(f"snapshot_path={config.replay.snapshot_path}")

    for iteration in range(1, iterations + 1):
        if iteration > 1:
            refreshed = _load_market_books(config, slug, quiet=True)
            if refreshed is None:
                return 1
            market, books_by_outcome = refreshed

        snapshot = MarketSnapshot(timestamp=now_ts(), market=market, books_by_outcome=books_by_outcome)
        store.append(snapshot)
        print(f"captured_iteration={iteration}")
        print(f"captured_outcomes={','.join(sorted(books_by_outcome.keys()))}")
        if iteration < iterations:
            time.sleep(config.poll_interval_seconds)
    return 0


def _run_replay(config: BotConfig, limit: int | None) -> int:
    engine = StrategyEngine(config)
    trader = PaperTrader(config)
    store = SnapshotStore(config.replay.snapshot_path)
    snapshots = store.load_all()
    if limit is not None:
        snapshots = snapshots[:limit]
    if not snapshots:
        print(f"No snapshots found at {config.replay.snapshot_path}")
        return 0

    print(f"Replaying snapshots from {config.replay.snapshot_path}")
    print(f"snapshot_count={len(snapshots)}")

    for index, snapshot in enumerate(snapshots, start=1):
        report = engine.evaluate_binary_market(
            market=snapshot.market,
            books_by_outcome=snapshot.books_by_outcome,
        )
        events = trader.step(market=snapshot.market, report=report)
        summary = trader.summary()
        print("")
        print(f"snapshot_index={index}")
        print(f"timestamp={snapshot.timestamp}")
        print(f"headline_action={report.headline_action}")
        print(f"selected_outcome={report.selected_outcome}")
        if events:
            for event in events:
                print(
                    " | ".join(
                        [
                            f"paper_event={event.event_type}",
                            f"outcome={event.outcome_name}",
                            f"price={event.price:.4f}",
                            f"quantity={event.quantity:.4f}",
                            f"realized_pnl_usd={event.realized_pnl_usd:.4f}",
                            f"reason={event.reason}",
                        ]
                    )
                )
        else:
            print("paper_event=none")
        print(f"realized_pnl_usd={summary['realized_pnl_usd']:.4f}")
        print(f"unrealized_pnl_usd={summary['unrealized_pnl_usd']:.4f}")
        print(f"open_outcome={summary['open_outcome']}")
    return 0


def _run_extract_slug(text: str) -> int:
    slug = extract_slug(text)
    if slug is None:
        print("No Polymarket market slug could be extracted from the provided text.")
        return 1
    print(slug)
    return 0


def _run_inspect_embed(config: BotConfig, text: str) -> int:
    slug = extract_slug(text)
    if slug is None:
        print("No Polymarket market slug could be extracted from the provided text.")
        return 1
    print(f"extracted_slug={slug}")
    return _run_discover_live(config, slug)


def _run_analyze_embed(config: BotConfig, text: str) -> int:
    slug = extract_slug(text)
    if slug is None:
        print("No Polymarket market slug could be extracted from the provided text.")
        return 1

    print(f"extracted_slug={slug}")
    return _analyze_slug(config, slug, input_text=text)


def _load_market_books(
    config: BotConfig,
    slug: str | None,
    *,
    quiet: bool = False,
) -> tuple[MarketCandidate, dict[str, OrderBook]] | None:
    resolved = _load_market(config, slug, quiet=quiet)
    if resolved is None:
        return None
    market, books_by_outcome, book_error = resolved
    if book_error is not None:
        message = "Unable to fetch the live order books" if not quiet else "Iteration fetch failed"
        print(f"{message}: {book_error}")
        return None
    return market, books_by_outcome


def _load_market(
    config: BotConfig,
    slug: str | None,
    *,
    quiet: bool = False,
) -> tuple[MarketCandidate, dict[str, OrderBook], str | None] | None:
    gamma = GammaClient()
    clob = ClobClient()
    target_slug = _resolve_target_slug(config, slug)

    try:
        selection = gamma.select_active_btc_five_minute_market(limit=100, target_slug=target_slug)
    except (HTTPError, URLError) as exc:
        print(f"Unable to discover the live BTC 5-minute market: {exc}")
        return None

    market = selection.selected
    if market is None:
        print(selection.selection_reason)
        return None

    try:
        books_by_outcome = {
            outcome: clob.get_book(token_id)
            for outcome, token_id in market.outcome_token_map().items()
        }
    except (HTTPError, URLError) as exc:
        if quiet:
            return market, {}, str(exc)
        return market, {}, str(exc)

    return market, books_by_outcome, None


def _run_inspect_book(
    config: BotConfig,
    token_id: str,
    outcome: str,
    reference_price: float | None,
) -> int:
    client = ClobClient()
    try:
        book = client.get_book(token_id)
    except (HTTPError, URLError) as exc:
        print(f"Unable to fetch the public order book: {exc}")
        return 1
    engine = StrategyEngine(config)
    decision = engine.evaluate_market(
        outcome_name=outcome,
        book=book,
        reference_price=reference_price,
    )

    print(f"best_bid={book.best_bid}")
    print(f"best_ask={book.best_ask}")
    print(f"tick_size={book.tick_size}")
    print(f"decision={decision.action}")
    print(f"reason={decision.reason}")
    print(f"estimated_edge_bps={decision.estimated_edge_bps:.2f}")
    return 0


def _run_report_analyses(config: BotConfig) -> int:
    records = load_analysis_records(config.analysis.log_path)
    for line in build_analysis_report(records):
        print(line)
    print(f"analysis_log_path={config.analysis.log_path}")
    return 0


def _run_auto_analyze(config: BotConfig, iterations: int, limit: int) -> int:
    client = GammaClient()
    for iteration in range(1, iterations + 1):
        try:
            candidates = client.find_btc_five_minute_candidates(limit=limit)
        except (HTTPError, URLError) as exc:
            print(f"Unable to scan public Polymarket data: {exc}")
            return 1

        print(f"scan_iteration={iteration}")
        print(f"candidate_count={len(candidates)}")
        if not candidates:
            print("No BTC 5-minute candidates found in the current scan.")
        for candidate in candidates:
            print("")
            print(f"candidate_slug={candidate.slug}")
            _analyze_slug(config, candidate.slug, input_text=f"auto:{candidate.slug}")

        if iteration < iterations:
            time.sleep(config.poll_interval_seconds)
    print(f"analysis_log_path={config.analysis.log_path}")
    return 0


def _run_capture_daemon(config: BotConfig, iterations: int, limit: int, summary_every: int) -> int:
    client = GammaClient()
    daemon_log = DaemonLog(config.daemon.event_log_path, config.daemon.summary_path)
    run_id = _run_id()
    cycle = 0
    print("capture_mode=daemon")
    print(f"poll_interval_seconds={config.poll_interval_seconds}")
    print(f"candidate_limit={limit}")
    print(f"summary_every={summary_every}")
    print(f"analysis_log_path={config.analysis.log_path}")
    print(f"daemon_event_log_path={config.daemon.event_log_path}")
    print(f"daemon_summary_path={config.daemon.summary_path}")

    daemon_log.append_event(
        {
            "timestamp": _now_iso(),
            "event_type": "run_started",
            "run_id": run_id,
            "candidate_limit": limit,
            "summary_every": summary_every,
            "poll_interval_seconds": config.poll_interval_seconds,
        }
    )

    try:
        while iterations == 0 or cycle < iterations:
            cycle += 1
            try:
                candidates = client.find_btc_five_minute_candidates(limit=limit)
            except (HTTPError, URLError) as exc:
                print("")
                print(f"cycle={cycle}")
                print(f"scan_error={exc}")
                daemon_log.append_event(
                    {
                        "timestamp": _now_iso(),
                        "event_type": "scan_error",
                        "run_id": run_id,
                        "cycle": cycle,
                        "scan_error": str(exc),
                    }
                )
                if summary_every > 0 and cycle % summary_every == 0:
                    print("")
                    print(f"periodic_summary_cycle={cycle}")
                    _write_and_print_summary_snapshot(
                        config,
                        daemon_log,
                        run_id,
                        cycle,
                        candidate_count=None,
                        summary_label="periodic collector summary",
                    )
                if iterations != 0 and cycle >= iterations:
                    break
                time.sleep(config.poll_interval_seconds)
                continue

            print("")
            print(f"cycle={cycle}")
            print(f"candidate_count={len(candidates)}")
            if not candidates:
                print("No BTC 5-minute candidates found in the current scan.")
            daemon_log.append_event(
                {
                    "timestamp": _now_iso(),
                    "event_type": "cycle_complete",
                    "run_id": run_id,
                    "cycle": cycle,
                    "candidate_count": len(candidates),
                    "message": "No BTC 5-minute candidates found in the current scan."
                    if not candidates
                    else "Analyzed BTC 5-minute candidates.",
                }
            )

            for candidate in candidates:
                print(f"candidate_slug={candidate.slug}")
                _analyze_slug(config, candidate.slug, input_text=f"daemon:{candidate.slug}")

            if summary_every > 0 and cycle % summary_every == 0:
                print("")
                print(f"periodic_summary_cycle={cycle}")
                _write_and_print_summary_snapshot(
                    config,
                    daemon_log,
                    run_id,
                    cycle,
                    candidate_count=len(candidates),
                    summary_label="periodic collector summary",
                )

            if iterations != 0 and cycle >= iterations:
                break
            time.sleep(config.poll_interval_seconds)
    except KeyboardInterrupt:
        print("")
        print("capture_daemon_stopped=keyboard_interrupt")
        daemon_log.append_event(
            {
                "timestamp": _now_iso(),
                "event_type": "run_stopped",
                "run_id": run_id,
                "cycle": cycle,
                "message": "capture daemon stopped by keyboard interrupt",
            }
        )

    print("")
    print("final_summary:")
    _write_and_print_summary_snapshot(
        config,
        daemon_log,
        run_id,
        cycle,
        candidate_count=None,
        summary_label="final collector summary",
    )
    daemon_log.append_event(
        {
            "timestamp": _now_iso(),
            "event_type": "run_finished",
            "run_id": run_id,
            "cycle": cycle,
            "message": "capture daemon finished",
        }
    )
    return 0


def _analyze_slug(config: BotConfig, slug: str, *, input_text: str) -> int:
    logger = AnalysisLog(config.analysis.log_path)
    record = {
        "timestamp": now_ts(),
        "input_text": input_text,
        "extracted_slug": slug,
    }

    market_resolved = _load_market(config, slug)
    if market_resolved is None:
        record["status"] = "market_lookup_failed"
        logger.append(record)
        print(f"analysis_log_path={config.analysis.log_path}")
        return 1
    market, books_by_outcome, book_error = market_resolved

    record.update(
        {
            "status": "market_resolved",
            "market": {
                "question": market.question,
                "slug": market.slug,
                "end_date": market.end_date,
                "liquidity": market.liquidity,
                "volume": market.volume,
                "token_map": market.outcome_token_map(),
            },
        }
    )

    print(f"question={market.question}")
    print(f"slug={market.slug}")
    print(f"end_date={market.end_date}")
    print(f"liquidity={market.liquidity}")
    print(f"volume={market.volume}")
    for outcome, token_id in market.outcome_token_map().items():
        print(f"{outcome}_token_id={token_id}")
    if book_error is not None:
        print("book_status=unavailable")
        print(f"book_error={book_error}")
        record["book_status"] = "unavailable"
        record["book_error"] = book_error
        logger.append(record)
        return 0

    engine = StrategyEngine(config)
    trader = PaperTrader(config)
    report = engine.evaluate_binary_market(market=market, books_by_outcome=books_by_outcome)
    events = trader.step(market=market, report=report)
    summary = trader.summary()

    record["book_status"] = "available"
    record["signal"] = {
        "headline_action": report.headline_action,
        "headline_reason": report.headline_reason,
        "selected_outcome": report.selected_outcome,
        "combined_midpoint_sum": report.combined_midpoint_sum,
        "cross_market_dislocation_cents": report.cross_market_dislocation_cents,
        "outcomes": [
            {
                "outcome_name": signal.outcome_name,
                "midpoint": signal.midpoint,
                "spread_cents": signal.spread_cents,
                "imbalance_ratio": signal.imbalance_ratio,
                "edge_bps": signal.decision.estimated_edge_bps,
                "decision": signal.decision.action,
                "reason": signal.decision.reason,
            }
            for signal in report.outcome_signals
        ],
    }
    record["paper"] = {
        "events": [
            {
                "event_type": event.event_type,
                "outcome_name": event.outcome_name,
                "price": event.price,
                "quantity": event.quantity,
                "realized_pnl_usd": event.realized_pnl_usd,
                "reason": event.reason,
            }
            for event in events
        ],
        "summary": summary,
    }

    print(f"headline_action={report.headline_action}")
    print(f"headline_reason={report.headline_reason}")
    print(f"selected_outcome={report.selected_outcome}")
    print(f"combined_midpoint_sum={_format_optional(report.combined_midpoint_sum)}")
    print(f"cross_market_dislocation_cents={_format_optional(report.cross_market_dislocation_cents)}")
    for signal in report.outcome_signals:
        print(
            " | ".join(
                [
                    f"outcome={signal.outcome_name}",
                    f"midpoint={_format_optional(signal.midpoint)}",
                    f"spread_cents={_format_optional(signal.spread_cents)}",
                    f"imbalance_ratio={signal.imbalance_ratio:.4f}",
                    f"edge_bps={signal.decision.estimated_edge_bps:.2f}",
                    f"decision={signal.decision.action}",
                    f"reason={signal.decision.reason}",
                ]
            )
        )
    if events:
        for event in events:
            print(
                " | ".join(
                    [
                        f"paper_event={event.event_type}",
                        f"outcome={event.outcome_name}",
                        f"price={event.price:.4f}",
                        f"quantity={event.quantity:.4f}",
                        f"realized_pnl_usd={event.realized_pnl_usd:.4f}",
                        f"reason={event.reason}",
                    ]
                )
            )
    else:
        print("paper_event=none")
    print(f"realized_pnl_usd={summary['realized_pnl_usd']:.4f}")
    print(f"unrealized_pnl_usd={summary['unrealized_pnl_usd']:.4f}")
    print(f"total_fees_usd={summary['total_fees_usd']:.4f}")
    print(f"open_outcome={summary['open_outcome']}")
    logger.append(record)
    return 0


def _print_summary_snapshot(config: BotConfig) -> None:
    records = load_analysis_records(config.analysis.log_path)
    for line in build_analysis_summary(records):
        print(line)


def _write_and_print_summary_snapshot(
    config: BotConfig,
    daemon_log: DaemonLog,
    run_id: str,
    cycle: int,
    candidate_count: int | None,
    summary_label: str,
) -> None:
    records = load_analysis_records(config.analysis.log_path)
    summary_lines = build_analysis_summary(records)
    summary_map = analysis_summary_dict(records)
    payload = {
        "timestamp": _now_iso(),
        "run_id": run_id,
        "last_cycle": cycle,
        "last_candidate_count": candidate_count,
        "last_updated": _now_iso(),
        "analysis_summary": summary_map,
    }
    daemon_log.write_summary(payload)
    daemon_log.append_event(
        {
            "timestamp": _now_iso(),
            "event_type": "summary_snapshot",
            "run_id": run_id,
            "cycle": cycle,
            "summary_label": summary_label,
            "analysis_summary": summary_map,
        }
    )
    for line in summary_lines:
        print(line)


def _run_replay(config: BotConfig, limit: int | None) -> int:
    store = SnapshotStore(config.replay.snapshot_path)
    snapshots = store.load_all()
    if not snapshots:
        print("No snapshots found for replay.")
        return 1

    if limit is not None:
        snapshots = snapshots[:limit]

    engine = StrategyEngine(config)
    trader = PaperTrader(config)
    total_trades = 0
    winning_trades = 0
    total_pnl = 0.0
    pnls = []

    for snapshot in snapshots:
        report = engine.evaluate_binary_market(market=snapshot.market, books_by_outcome=snapshot.books_by_outcome)
        events = trader.step(market=snapshot.market, report=report)
        for event in events:
            if event.event_type == "exit":
                total_trades += 1
                pnl = event.realized_pnl_usd
                total_pnl += pnl
                pnls.append(pnl)
                if pnl > 0:
                    winning_trades += 1

    summary = trader.summary()
    win_rate = winning_trades / total_trades if total_trades > 0 else 0
    avg_pnl = total_pnl / total_trades if total_trades > 0 else 0
    sharpe = _calculate_sharpe(pnls)

    print(f"replayed_snapshots={len(snapshots)}")
    print(f"total_trades={total_trades}")
    print(f"winning_trades={winning_trades}")
    print(f"win_rate={win_rate:.2%}")
    print(f"total_pnl_usd={total_pnl:.4f}")
    print(f"avg_pnl_per_trade={avg_pnl:.4f}")
    print(f"sharpe_ratio={sharpe:.2f}")
    print(f"final_realized_pnl_usd={summary['realized_pnl_usd']:.4f}")
    print(f"final_unrealized_pnl_usd={summary['unrealized_pnl_usd']:.4f}")
    return 0


def _calculate_sharpe(pnls: list[float]) -> float:
    if not pnls or len(pnls) < 2:
        return 0.0
    mean_return = sum(pnls) / len(pnls)
    variance = sum((x - mean_return) ** 2 for x in pnls) / (len(pnls) - 1)
    std_return = variance ** 0.5
    if std_return == 0:
        return 0.0
    return mean_return / std_return * (252 ** 0.5)  # Annualized assuming daily
    resolved_host = host or config.dashboard.host
    resolved_port = port or config.dashboard.port
    print(f"dashboard_url=http://{resolved_host}:{resolved_port}")
    print(f"analysis_log_path={config.analysis.log_path}")
    print(f"daemon_event_log_path={config.daemon.event_log_path}")
    print(f"daemon_summary_path={config.daemon.summary_path}")
    serve_dashboard(
        resolved_host,
        resolved_port,
        DashboardServerConfig(
            analysis_log_path=config.analysis.log_path,
            daemon_event_log_path=config.daemon.event_log_path,
            daemon_summary_path=config.daemon.summary_path,
            recent_limit=config.dashboard.recent_limit,
            refresh_seconds=config.dashboard.refresh_seconds,
        ),
    )
    return 0


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _run_id() -> str:
    return datetime.now(UTC).strftime("run-%Y%m%dT%H%M%SZ")


def _roadmap_text() -> str:
    return "\n".join(
        [
            "Phase 1: foundation and dry-run architecture",
            "Phase 2: automatic BTC 5-minute market discovery",
            "Phase 3: signal model and fair-value estimation",
            "Phase 4: paper trading, logging, and backtesting",
            "Phase 5: authenticated execution with strict guardrails",
        ]
    )


def _format_optional(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.4f}"


if __name__ == "__main__":
    sys.exit(main())
