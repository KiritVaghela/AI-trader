"""Legacy read-only Kite adapter. All former write methods fail closed."""
from typing import Optional

from config.settings import KITE_API_KEY, KITE_ACCESS_TOKEN
from utils.logger import get_logger

logger = get_logger("broker_adapter")


class BrokerAdapter:
    """
    Wraps Zerodha Kite Connect API for order execution.
    Lazy-initializes the KiteConnect client on first use.
    """

    def __init__(self):
        self._kite = None

    def _get_kite(self):
        if self._kite is None:
            try:
                from kiteconnect import KiteConnect

                self._kite = KiteConnect(api_key=KITE_API_KEY)
                self._kite.set_access_token(KITE_ACCESS_TOKEN)
                logger.info("Kite Connect initialized.")
            except ImportError:
                logger.error(
                    "kiteconnect package not installed. "
                    "Install with: pip install kiteconnect"
                )
                raise
            except Exception as e:
                logger.error(f"Kite Connect initialization failed: {e}")
                raise
        return self._kite

    # ── Entry Order ───────────────────────────────────────────────────────────

    def place_order(
        self,
        symbol: str,
        qty: int,
        side: str = "BUY",
        order_type: str = "MARKET",
        price: float = 0,
        exchange: str = "NFO",
        product: str = "MIS",
    ) -> Optional[str]:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Stop Loss Order (Exchange-Managed SL-M) ──────────────────────────────

    def place_sl_order(
        self,
        symbol: str,
        qty: int,
        trigger_price: float,
        side: str = "SELL",
        exchange: str = "NFO",
        product: str = "MIS",
    ) -> Optional[str]:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Target Order (Limit) ──────────────────────────────────────────────────

    def place_target_order(
        self,
        symbol: str,
        qty: int,
        price: float,
        side: str = "SELL",
        exchange: str = "NFO",
        product: str = "MIS",
    ) -> Optional[str]:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Cancel Order ──────────────────────────────────────────────────────────

    def cancel_order(self, order_id: str, variety: str = "regular") -> bool:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Order Status ──────────────────────────────────────────────────────────

    def get_order_status(self, order_id: str) -> dict:
        """Fetch status of a specific order."""
        kite = self._get_kite()
        try:
            orders = kite.order_history(order_id)
            return orders[-1] if orders else {}
        except Exception as e:
            logger.error(f"Status fetch failed: {order_id} – {e}")
            return {}

    def get_positions(self) -> dict:
        """Fetch current positions."""
        kite = self._get_kite()
        try:
            return kite.positions()
        except Exception as e:
            logger.error(f"Positions fetch failed: {e}")
            return {}


# ── Legacy compatibility ──────────────────────────────────────────────────────

_adapter: Optional[BrokerAdapter] = None


def place_order(symbol: str, qty: int, side: str):
    """Legacy function."""
    global _adapter
    if _adapter is None:
        _adapter = BrokerAdapter()
    _adapter.place_order(symbol, qty, side)
