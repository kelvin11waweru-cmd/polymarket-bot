"""
LiveTrader: Polymarket MCP Server Integration
This class enables live trading using the py-clob-client SDK.
"""

from clob_client import ClobClient, Side, OrderType
from polymarket_bot.models import BotConfig, MarketCandidate, MarketSignalReport

class LiveTrader:
    def __init__(self, config: BotConfig, signer=None, api_creds=None, signature_type=None, funder_address=None):
        self.config = config
        self.CLOB_HOST = "https://clob.polymarket.com"
        self.CHAIN_ID = 137
        # signer, api_creds, signature_type, funder_address must be provided for authenticated trading
        self.client = ClobClient(
            self.CLOB_HOST, self.CHAIN_ID, signer, api_creds, signature_type, funder_address
        ) if signer and api_creds and signature_type and funder_address else ClobClient(self.CLOB_HOST, self.CHAIN_ID)

    def place_order(self, token_id: str, price: float, size: float, side: str, tick_size: float, neg_risk: bool = False):
        """Place a limit order (GTC) on the CLOB."""
        order_side = Side.BUY if side.upper() == "BUY" else Side.SELL
        order = {
            "tokenID": token_id,
            "price": price,
            "size": size,
            "side": order_side,
        }
        options = {"tickSize": tick_size, "negRisk": neg_risk}
        response = self.client.create_and_post_order(order, options, OrderType.GTC)
        return response

    def cancel_order(self, order_id: str):
        """Cancel a single order by order ID."""
        return self.client.cancel_order(order_id)

    def get_book(self, token_id: str):
        """Fetch the orderbook for a token."""
        return self.client.get_book(token_id)

    # Add more methods as needed for open orders, trades, etc.