from __future__ import annotations

import json
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from polymarket_bot.daemon_log import load_daemon_events, load_daemon_summary
from polymarket_bot.reporting import (
    analysis_summary_dict,
    best_market_items,
    load_analysis_records,
    recent_analysis_items,
    top_reason_items,
)


@dataclass(slots=True)
class DashboardServerConfig:
    analysis_log_path: str
    daemon_event_log_path: str
    daemon_summary_path: str
    recent_limit: int
    refresh_seconds: int


from polymarket_bot.live_trader import LiveTrader
from polymarket_bot.config import load_config
import threading

def serve_dashboard(host: str, port: int, config: DashboardServerConfig) -> None:
  handler = _build_handler(config)
  server = ThreadingHTTPServer((host, port), handler)
  # Store a LiveTrader instance for live trading controls (singleton for demo)
  serve_dashboard.live_trader = None
  serve_dashboard.config = config
  serve_dashboard.lock = threading.Lock()
  try:
    server.serve_forever()
  finally:
    server.server_close()


def _build_handler(config: DashboardServerConfig) -> type[BaseHTTPRequestHandler]:
  class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
      parsed = urlparse(self.path)
      if parsed.path == "/":
        self._send_html(_dashboard_html(config.refresh_seconds))
        return
      if parsed.path == "/api/overview":
        self._send_json(_build_payload(config))
        return
      if parsed.path == "/health":
        self._send_json({"ok": True})
        return
      self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
      parsed = urlparse(self.path)
      if parsed.path == "/api/live-order":
        self._handle_live_order()
        return
      if parsed.path == "/api/cancel-order":
        self._handle_cancel_order()
        return
      self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def _handle_live_order(self):
      content_length = int(self.headers.get('Content-Length', 0))
      body = self.rfile.read(content_length)
      try:
        data = json.loads(body)
        token_id = data["token_id"]
        price = float(data["price"])
        size = float(data["size"])
        side = data["side"]
        tick_size = float(data.get("tick_size", 0.01))
        neg_risk = bool(data.get("neg_risk", False))
        # Lazy singleton LiveTrader (for demo; in prod, use session/user context)
        with serve_dashboard.lock:
          if serve_dashboard.live_trader is None:
            # Load config and credentials for live trading
            bot_config = load_config(None)
            serve_dashboard.live_trader = LiveTrader(bot_config)
          trader = serve_dashboard.live_trader
        resp = trader.place_order(token_id, price, size, side, tick_size, neg_risk)
        self._send_json({"ok": True, "response": str(resp)})
      except Exception as e:
        self._send_json({"ok": False, "error": str(e)})

    def _handle_cancel_order(self):
      content_length = int(self.headers.get('Content-Length', 0))
      body = self.rfile.read(content_length)
      try:
        data = json.loads(body)
        order_id = data["order_id"]
        with serve_dashboard.lock:
          if serve_dashboard.live_trader is None:
            bot_config = load_config(None)
            serve_dashboard.live_trader = LiveTrader(bot_config)
          trader = serve_dashboard.live_trader
        resp = trader.cancel_order(order_id)
        self._send_json({"ok": True, "response": str(resp)})
      except Exception as e:
        self._send_json({"ok": False, "error": str(e)})

    def log_message(self, format: str, *args: object) -> None:
      return

    def _send_html(self, body: str) -> None:
      encoded = body.encode("utf-8")
      self.send_response(HTTPStatus.OK)
      self.send_header("Content-Type", "text/html; charset=utf-8")
      self.send_header("Content-Length", str(len(encoded)))
      self.end_headers()
      self.wfile.write(encoded)

    def _send_json(self, payload: dict[str, Any]) -> None:
      encoded = json.dumps(payload).encode("utf-8")
      self.send_response(HTTPStatus.OK)
      self.send_header("Content-Type", "application/json; charset=utf-8")
      self.send_header("Cache-Control", "no-store")
      self.send_header("Content-Length", str(len(encoded)))
      self.end_headers()
      self.wfile.write(encoded)

  return DashboardHandler


def _build_payload(config: DashboardServerConfig) -> dict[str, Any]:
    analysis_records = load_analysis_records(config.analysis_log_path)
    daemon_events = load_daemon_events(config.daemon_event_log_path)
    daemon_summary = load_daemon_summary(config.daemon_summary_path)
    return {
        "analysis_summary": analysis_summary_dict(analysis_records),
        "top_reasons": [
            {"reason": reason, "count": count}
            for reason, count in top_reason_items(analysis_records, limit=5)
        ],
        "best_markets": best_market_items(analysis_records, limit=5),
        "recent_analyses": recent_analysis_items(analysis_records, limit=config.recent_limit),
        "recent_daemon_events": list(reversed(daemon_events[-config.recent_limit :])),
        "daemon_summary": daemon_summary,
    }


def _dashboard_html(refresh_seconds: int) -> str:
    return f"""<!doctype html>
<html lang=\"en\">
<head>
  <meta charset=\"utf-8\">
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
  <title>Polymarket Bot Dashboard</title>
  <style>
    ...existing code...
  </style>
</head>
<body>
  <main class=\"shell\">
    <section class=\"hero\">
      <div class=\"eyebrow\">Polymarket BTC 5-minute collector</div>
      <h1>Collector Dashboard</h1>
      <p class=\"sub\">Live view of daemon activity, market-analysis outcomes, and tradeability patterns pulled from the same JSON logs the collector writes during unattended runs.</p>
      <div class=\"timestamp\" id=\"updated\">Waiting for first refresh…</div>
    </section>

    <section class=\"grid\">
      ...existing code...
      <article class=\"card span-12\">
        <h2>Live Trading Controls</h2>
        <form id=\"live-order-form\" style=\"display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end;\">
          <div><label>Token ID<br><input name=\"token_id\" required style=\"width: 180px;\"></label></div>
          <div><label>Price<br><input name=\"price\" type=\"number\" step=\"0.0001\" required></label></div>
          <div><label>Size<br><input name=\"size\" type=\"number\" step=\"0.0001\" required></label></div>
          <div><label>Side<br><select name=\"side\"><option>BUY</option><option>SELL</option></select></label></div>
          <div><label>Tick Size<br><input name=\"tick_size\" type=\"number\" step=\"0.0001\" value=\"0.01\"></label></div>
          <div><label>Neg Risk<br><input name=\"neg_risk\" type=\"checkbox\"></label></div>
          <button type=\"submit\">Place Order</button>
        </form>
        <div id=\"live-order-result\" style=\"margin-top: 10px; color: #b85c38;\"></div>
        <form id=\"cancel-order-form\" style=\"margin-top: 18px; display: flex; gap: 10px; align-items: flex-end;\">
          <div><label>Order ID<br><input name=\"order_id\" required style=\"width: 220px;\"></label></div>
          <button type=\"submit\">Cancel Order</button>
        </form>
        <div id=\"cancel-order-result\" style=\"margin-top: 10px; color: #b85c38;\"></div>
      </article>
      ...existing code...
    </section>
  </main>
  <script>
    ...existing code...

    // Live trading controls
    document.getElementById('live-order-form').onsubmit = async function(e) {
      e.preventDefault();
      const form = e.target;
      const data = Object.fromEntries(new FormData(form));
      data.neg_risk = !!form.neg_risk.checked;
      try {
        const resp = await fetch('/api/live-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        });
        const result = await resp.json();
        document.getElementById('live-order-result').textContent = result.ok ? 'Order placed: ' + result.response : 'Error: ' + result.error;
      } catch (err) {
        document.getElementById('live-order-result').textContent = 'Error: ' + err;
      }
    };
    document.getElementById('cancel-order-form').onsubmit = async function(e) {
      e.preventDefault();
      const form = e.target;
      const data = Object.fromEntries(new FormData(form));
      try {
        const resp = await fetch('/api/cancel-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        });
        const result = await resp.json();
        document.getElementById('cancel-order-result').textContent = result.ok ? 'Order cancelled: ' + result.response : 'Error: ' + result.error;
      } catch (err) {
        document.getElementById('cancel-order-result').textContent = 'Error: ' + err;
      }
    };
  </script>
</body>
</html>"""
