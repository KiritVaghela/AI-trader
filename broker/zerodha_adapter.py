"""
Zerodha Kite Connect Adapter
─────────────────────────────
Legacy authentication and queries only. Production writes live in production/engine.py.

Authentication flow:
  1. Server generates a login URL → user opens in browser
  2. Zerodha redirects back with a `request_token`
  3. Server exchanges request_token for `access_token` (valid ~6am next day)
  4. All subsequent API calls use the access_token

Required env vars:
  ZERODHA_API_KEY       — from https://developers.kite.trade
  ZERODHA_API_SECRET    — from Kite developer console
  ZERODHA_ACCESS_TOKEN  — set after OAuth flow (or by /api/broker/auth callback)

Optional:
  ZERODHA_USER_ID       — for display purposes only

Install:
  pip install kiteconnect

Docs: https://kite.trade/docs/connect/v3/
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

from broker.base_adapter import (
    BrokerAdapter,
    OrderRequest,
    OrderResponse,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    ProductType,
)
from utils.logger import get_logger

logger = get_logger("zerodha_adapter")

class ZerodhaAdapter(BrokerAdapter):
    """Legacy read-only compatibility adapter. Mutations raise RuntimeError."""

    def __init__(self):
        self._api_key = os.getenv("ZERODHA_API_KEY", "")
        self._api_secret = os.getenv("ZERODHA_API_SECRET", "")
        self._access_token = os.getenv("ZERODHA_ACCESS_TOKEN", "")
        self._user_id = os.getenv("ZERODHA_USER_ID", "")
        self._kite = None  # kiteconnect.KiteConnect instance
        self._connected = False

    # ── Authentication ────────────────────────────────────────────────

    def authenticate(self) -> bool:
        """
        Authenticate with Kite Connect using the stored access_token.

        If access_token is not set, generate the login URL for the user.
        The access_token is typically obtained via the OAuth redirect
        callback at /api/broker/auth/callback.
        """
        if not self._api_key:
            logger.error("ZERODHA_API_KEY not set in .env")
            return False

        try:
            from kiteconnect import KiteConnect
        except ImportError:
            logger.error("kiteconnect package not installed. Run: pip install kiteconnect")
            return False

        self._kite = KiteConnect(api_key=self._api_key)

        if self._access_token:
            self._kite.set_access_token(self._access_token)
            # Verify the token is valid
            try:
                profile = self._kite.profile()
                self._user_id = profile.get("user_id", self._user_id)
                self._connected = True
                logger.info(f"Zerodha authenticated: {self._user_id}")
                return True
            except Exception as e:
                logger.error(f"Zerodha access_token invalid: {e}")
                self._connected = False
                return False
        else:
            login_url = self._kite.login_url()
            logger.warning(
                f"Zerodha: no access_token. Complete OAuth flow:\n"
                f"  1. Open: {login_url}\n"
                f"  2. Login and authorize\n"
                f"  3. Copy the request_token from the redirect URL\n"
                f"  4. POST it to /api/broker/auth/callback"
            )
            return False

    def generate_login_url(self) -> str:
        """Return the Kite Connect login URL for OAuth2 flow."""
        if self._kite is None:
            try:
                from kiteconnect import KiteConnect
                self._kite = KiteConnect(api_key=self._api_key)
            except ImportError:
                return ""
        return self._kite.login_url()

    def complete_auth(self, request_token: str) -> bool:
        """
        Exchange request_token for access_token (step 3 of OAuth flow).

        Called by /api/broker/auth/callback when user completes login.
        """
        if self._kite is None:
            logger.error("Kite not initialized — call authenticate() first")
            return False
        try:
            data = self._kite.generate_session(request_token, api_secret=self._api_secret)
            self._access_token = data["access_token"]
            self._kite.set_access_token(self._access_token)
            self._user_id = data.get("user_id", "")
            self._connected = True
            # Persist token to env so it survives restarts (until tomorrow 6am)
            os.environ["ZERODHA_ACCESS_TOKEN"] = self._access_token
            logger.info(f"Zerodha OAuth complete: user={self._user_id}, token set")
            return True
        except Exception as e:
            logger.error(f"Zerodha OAuth failed: {e}")
            return False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._kite is not None

    @property
    def broker_name(self) -> str:
        return "Zerodha"

    # ── Order Placement ───────────────────────────────────────────────

    def place_order(self, request: OrderRequest) -> OrderResponse:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    def modify_order(
        self,
        order_id: str,
        quantity: Optional[int] = None,
        price: Optional[float] = None,
        trigger_price: Optional[float] = None,
        order_type: Optional[OrderType] = None,
    ) -> OrderResponse:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    def cancel_order(self, order_id: str) -> OrderResponse:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Position & Order Queries ──────────────────────────────────────

    def get_positions(self) -> list[Position]:
        if not self.is_connected:
            return []

        try:
            data = self._kite.positions()
            positions = []
            for pos in data.get("net", []):
                if pos["quantity"] != 0:
                    positions.append(Position(
                        symbol=pos["tradingsymbol"],
                        exchange=pos["exchange"],
                        quantity=pos["quantity"],
                        average_price=pos["average_price"],
                        last_price=pos["last_price"],
                        pnl=pos["pnl"],
                        product=ProductType(pos.get("product", "MIS")),
                    ))
            return positions
        except Exception as e:
            logger.error(f"Zerodha get_positions failed: {e}")
            return []

    def get_order_status(self, order_id: str) -> OrderResponse:
        if not self.is_connected:
            return OrderResponse(status=OrderStatus.ERROR, message="Not connected")

        try:
            history = self._kite.order_history(order_id)
            if not history:
                return OrderResponse(order_id=order_id, status=OrderStatus.ERROR, message="No history")

            latest = history[-1]
            status_map = {
                "COMPLETE": OrderStatus.COMPLETE,
                "REJECTED": OrderStatus.REJECTED,
                "CANCELLED": OrderStatus.CANCELLED,
                "OPEN": OrderStatus.OPEN,
                "PENDING": OrderStatus.PENDING,
            }
            return OrderResponse(
                order_id=order_id,
                status=status_map.get(latest.get("status", ""), OrderStatus.PENDING),
                filled_quantity=latest.get("filled_quantity", 0),
                average_price=latest.get("average_price", 0),
                message=latest.get("status_message", ""),
                raw=latest,
            )
        except Exception as e:
            logger.error(f"Zerodha order_status failed: {order_id} — {e}")
            return OrderResponse(order_id=order_id, status=OrderStatus.ERROR, message=str(e))

    def get_orders_today(self) -> list[OrderResponse]:
        if not self.is_connected:
            return []

        try:
            orders = self._kite.orders()
            return [
                OrderResponse(
                    order_id=str(o["order_id"]),
                    status=OrderStatus.COMPLETE if o["status"] == "COMPLETE" else OrderStatus.OPEN,
                    filled_quantity=o.get("filled_quantity", 0),
                    average_price=o.get("average_price", 0),
                    message=o.get("status_message", ""),
                    raw=o,
                )
                for o in orders
            ]
        except Exception as e:
            logger.error(f"Zerodha get_orders failed: {e}")
            return []

    # ── Safety ────────────────────────────────────────────────────────

    def kill_switch(self) -> list[OrderResponse]:
        raise RuntimeError("Legacy Kite writes disabled. Use the isolated production worker.")

    # ── Helpers ────────────────────────────────────────────────────────

    def get_margins(self) -> dict:
        """Return available margin / funds."""
        if not self.is_connected:
            return {}
        try:
            return self._kite.margins()
        except Exception as e:
            logger.error(f"Margins fetch failed: {e}")
            return {}
