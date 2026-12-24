"""
Order Manager
─────────────
Bridges the signal pipeline (scan_market) to the broker adapter.

Responsibilities:
  - Receives trade suggestions from the scanner
  - Applies safety checks (max daily loss, concurrent position limit, cooldowns)
  - Delegates order placement to the active BrokerAdapter
  - Tracks open orders, manages SL orders, handles exits
  - Provides a unified interface for the dashboard

The OrderManager does NOT decide WHEN to trade — that's the scanner's job.
It decides WHETHER to execute (safety), HOW to execute (broker API), and
tracks WHAT happened (position state).
"""

from __future__ import annotations

import os
import math
import copy
import uuid
import threading
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, date
from typing import Optional
from zoneinfo import ZoneInfo
from broker.session_calendar import entry_open, exit_due, market_open
from broker.paper_costs import estimate_cost

from broker.base_adapter import (
    BrokerAdapter,
    OrderResponse,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
)
from broker.paper_adapter import PaperAdapter
from broker.zerodha_adapter import ZerodhaAdapter
from utils.logger import get_logger

logger = get_logger("order_manager")


@dataclass
class ManagedPosition:
    """Internal position tracking with our signal metadata."""
    order_id: str
    symbol: str
    direction: str                     # "CALL" or "PUT"
    strategy: str
    entry_time: datetime
    entry_price: float
    quantity: int
    sl_price: float
    target_price: float
    sl_order_id: Optional[str] = None  # broker's SL order ID
    current_price: float = 0.0
    peak_price: float = 0.0
    quote_time: Optional[datetime] = None
    pnl: float = 0.0
    status: str = "OPEN"               # OPEN, CLOSED
    exit_time: Optional[datetime] = None
    exit_price: float = 0.0
    exit_reason: str = ""
    final_score: float = 0.0
    ml_prob: float = 0.0
    journey: list = field(default_factory=list)


class OrderManager:
    """
    Central execution coordinator.

    Config via env vars:
      TRADE_MODE           — "paper" (default) or "zerodha"
      MAX_DAILY_LOSS       — max cumulative loss before auto-stop (default: -5000)
      MAX_CONCURRENT_POSITIONS — max open positions at once (default: 1)
      ORDER_CONFIRMATION   — "auto" (default) or "manual" (requires dashboard click)
    """

    def __init__(self):
        self._mode = os.getenv("TRADE_MODE", "paper").lower()
        if os.getenv("OFFLINE_SANDBOX") == "1" and self._mode != "paper":
            raise RuntimeError("Offline sandbox requires paper execution")
        if os.getenv("CONNECTED_PAPER_ONLY") == "1" and self._mode != "paper":
            raise RuntimeError("Connected paper runtime forbids live execution")
        self._max_daily_loss = float(os.getenv("MAX_DAILY_LOSS", "-5000"))
        if not float("-inf") < self._max_daily_loss < 0:
            raise ValueError("MAX_DAILY_LOSS must be a finite negative INR amount")
        self._max_concurrent = int(os.getenv("MAX_CONCURRENT_POSITIONS", "1"))
        self._max_trades = int(os.getenv("MAX_TRADES_PER_DAY", "5"))
        if self._max_concurrent < 1 or self._max_trades < 1:
            raise ValueError("Position and trade limits must be positive")
        self._confirmation_mode = os.getenv("ORDER_CONFIRMATION", "auto").lower()
        if self._confirmation_mode not in ("manual", "auto"):
            raise ValueError("Invalid confirmation mode")
        if self._mode not in ("paper", "zerodha"):
            raise ValueError("Invalid trade mode")

        # Initialize the appropriate adapter
        if self._mode == "zerodha":
            raise RuntimeError("Live execution blocked pending order lifecycle validation")
        else:
            self._adapter: BrokerAdapter = PaperAdapter()

        # State
        self._positions: list[ManagedPosition] = []
        self._daily_pnl: float = 0.0
        self._trade_count: int = 0
        self._halted: bool = False      # set by kill switch or max loss
        self._halt_reason: str = ""
        self._pending_signals: list[dict] = []  # for manual confirmation mode
        self._lock = threading.RLock()
        self._trading_day = datetime.now(ZoneInfo('Asia/Kolkata')).date().isoformat()
        self._store = None
        self._revision = 0
        self._persistence_failed = False
        self._emergency = False
        self._entry_requests = {}
        self._spreads = []

        logger.info(f"OrderManager initialized: mode={self._mode}, "
                    f"max_loss=₹{self._max_daily_loss}, max_concurrent={self._max_concurrent}, "
                    f"confirmation={self._confirmation_mode}")

    def initialize_persistence(self, store=None):
        with self._lock:
            if self._store is not None or self._positions:
                raise RuntimeError("Persistence must initialize once before trading")
            if store is None:
                from database.paper_state import PaperStateStore
                store = PaperStateStore()
            store.initialize()
            revision, payload = store.load()
            if payload is not None:
                self.restore_snapshot(payload)
            self._store = store
            self._revision = revision
            if not self._persist():
                raise RuntimeError("Initial paper state save failed")

    def _persist(self):
        if self._persistence_failed:
            return False
        if self._store is None:
            return os.getenv("CONNECTED_PAPER_ONLY") != "1"
        try:
            self._revision = self._store.save(self._revision, self.snapshot())
            return True
        except Exception as exc:
            self._persistence_failed = True
            self._halted = True
            self._halt_reason = "Persistent state failure; restart and reconcile"
            logger.error("Paper state save failed: %s", type(exc).__name__)
            return False

    def snapshot(self):
        with self._lock:
            positions = []
            for pos in self._positions:
                row = asdict(pos)
                for key in ("entry_time", "exit_time", "quote_time"):
                    if row[key] is not None:
                        row[key] = row[key].isoformat()
                positions.append(row)
            return {"version": 1, "trading_day": self._trading_day,
                    "positions": positions, "spreads": __import__("copy").deepcopy(self._spreads), "daily_pnl": self._daily_pnl,
                    "trade_count": self._trade_count, "halted": self._halted,
                    "halt_reason": self._halt_reason, "emergency": self._emergency, "entry_requests": self._entry_requests.copy()}

    def restore_snapshot(self, payload):
        """Restore only into a fresh paper manager; pending signals expire."""
        with self._lock:
            if self._positions or self._mode != "paper" or payload["version"] != 1:
                raise RuntimeError("Invalid paper recovery context")
            positions = []
            for row in payload["positions"]:
                row = dict(row)
                for key in ("entry_time", "exit_time", "quote_time"):
                    if row.get(key) is not None:
                        row[key] = datetime.fromisoformat(row[key])
                pos = ManagedPosition(**row)
                if pos.status not in ("OPEN", "CLOSED") or pos.quantity <= 0:
                    raise ValueError("Invalid recovered position")
                pos.quote_time = None
                positions.append(pos)
            if len({p.order_id for p in positions}) != len(positions):
                raise ValueError("Duplicate recovered order IDs")
            pnl = float(payload["daily_pnl"])
            count = payload["trade_count"]
            if not math.isfinite(pnl) or type(count) is not int or count < 0:
                raise ValueError("Invalid recovered risk counters")
            self._adapter.restore_positions([
                Position(symbol=p.symbol, quantity=p.quantity, average_price=p.entry_price,
                         last_price=p.current_price, order_id=p.order_id)
                for p in positions if p.status == "OPEN"])
            from strategy.spread_lifecycle import validate_groups
            self._spreads = validate_groups(payload.get("spreads", []))
            self._positions = positions
            self._daily_pnl = pnl
            self._trade_count = count
            self._trading_day = date.fromisoformat(payload["trading_day"]).isoformat()
            self._halted = True
            self._halt_reason = payload["halt_reason"] if payload["halted"] else "Recovery requires review"
            self._entry_requests = dict(payload.get("entry_requests", {}))
            self._emergency = bool(payload.get("emergency", payload["halt_reason"] == "KILL SWITCH activated"))
            self._pending_signals.clear()

    # ── Properties ────────────────────────────────────────────────────

    @property
    def adapter(self) -> BrokerAdapter:
        return self._adapter

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def halt_reason(self) -> str:
        return self._halt_reason

    @property
    def daily_pnl(self) -> float:
        return self._daily_pnl

    @property
    def trade_count(self) -> int:
        return self._trade_count

    @property
    def open_positions(self) -> list[ManagedPosition]:
        return [p for p in self._positions if p.status == "OPEN"]

    @property
    def closed_positions(self) -> list[ManagedPosition]:
        return [p for p in self._positions if p.status == "CLOSED"]

    @property
    def pending_signals(self) -> list[dict]:
        return list(self._pending_signals)

    # ── Lifecycle ─────────────────────────────────────────────────────

    def connect(self) -> bool:
        """Authenticate with the broker."""
        ok = self._adapter.authenticate()
        if ok:
            logger.info(f"Connected to {self._adapter.broker_name}")
        else:
            logger.error(f"Failed to connect to {self._adapter.broker_name}")
        return ok

    def reset_daily(self):
        """Call at start of each trading day to reset counters."""
        with self._lock:
            today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
            if today <= self._trading_day or self.open_positions or self.open_spreads or self._persistence_failed:
                return False
            self._trading_day = today
            self._daily_pnl = 0.0
            self._trade_count = 0
            self._pending_signals.clear()
            # A manual or recovery halt must not silently disappear.
            return self._persist()

    # ── Entry ─────────────────────────────────────────────────────────

    def submit_signal(self, signal: dict) -> dict:
        """
        Receive a trade signal from scan_market and decide what to do.

        signal dict must contain:
          symbol, direction, strategy, entry_premium, sl_price, target_price,
          lots, final_score, ml_prob, expiry, index_price

        Returns dict with:
          action: "executed" | "queued" | "rejected"
          reason: human-readable explanation
          order_id: (if executed)
        """
        with self._lock:
            if os.getenv("CONNECTED_PAPER_ONLY") == "1":
                return {"action": "rejected", "reason": "Use validated connected entry"}
            if self.open_spreads:
                return {"action":"rejected","reason":"Open spread exposure"}
            if not self._valid_signal(signal):
                return {"action": "rejected", "reason": "Invalid signal quantity or price"}
            # ── Safety checks ─────────────────────────────────────────

            # 1. Halted?
            if self._halted:
                return {"action": "rejected", "reason": f"Trading halted: {self._halt_reason}"}

            # 2. Max daily loss?
            if self._daily_pnl <= self._max_daily_loss:
                self._halted = True
                self._halt_reason = f"Max daily loss breached (₹{self._daily_pnl:,.0f})"
                logger.warning(f"HALT: {self._halt_reason}")
                return {"action": "rejected", "reason": self._halt_reason}

            if self._trade_count >= self._max_trades:
                return {"action": "rejected", "reason": "Daily trade limit reached"}

            # 3. Concurrent position limit?
            open_count = len(self.open_positions)
            if open_count >= self._max_concurrent:
                return {
                    "action": "rejected",
                    "reason": f"Max concurrent positions ({self._max_concurrent}) reached"
                }

            # 4. Same-direction duplicate?
            for pos in self.open_positions:
                if pos.direction == signal.get("direction"):
                    return {
                        "action": "rejected",
                        "reason": f"Already have an open {pos.direction} position ({pos.symbol})"
                    }

            # 5. Manual confirmation mode?
            if self._confirmation_mode == "manual":
                self._pending_signals.append({
                    **signal,
                    "received_at": datetime.now().isoformat(),
                })
                logger.info(f"Signal QUEUED for manual confirmation: {signal.get('symbol')} "
                           f"{signal.get('direction')} {signal.get('strategy')}")
                return {"action": "queued", "reason": "Waiting for manual confirmation on dashboard"}

            # ── Execute ───────────────────────────────────────────────
            return self._execute_entry(signal)

    def replay_connected_entry(self, request_id, symbol, lots):
        """Read committed request intent without requiring a new market quote."""
        with self._lock:
            if self._persistence_failed or self._store is None:
                return {"action": "uncertain", "reason": "Persistent state unavailable"}
            prior = self._entry_requests.get(request_id)
            if prior is None:
                return None
            if not isinstance(prior, dict) or prior.get("api_intent") != {"symbol": symbol, "lots": lots}:
                return {"action": "rejected", "reason": "Request ID payload conflict"}
            return {"action": "duplicate", "order_id": prior["order_id"]}

    def enter_connected_paper(self, signal, request_id=None):
        """Explicit manual entry; caller must prepare a fresh server-side quote."""
        with self._lock:
            if self._mode != "paper" or os.getenv("CONNECTED_PAPER_ONLY") != "1":
                return {"action": "rejected", "reason": "Connected paper required"}
            if request_id is None:
                return {"action": "rejected", "reason": "Request ID required"}
            if request_id is not None:
                if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                    return {"action": "rejected", "reason": "Invalid request ID"}
                if self._persistence_failed:
                    return {"action": "uncertain", "reason": "Persistent state requires reconciliation"}
                if request_id in self._entry_requests:
                    prior = self._entry_requests[request_id]
                    if not isinstance(prior, dict) or prior["intent"] != self._entry_intent(signal) or prior.get("api_intent") != signal.get("api_intent"):
                        return {"action": "rejected", "reason": "Request ID payload conflict"}
                    return {"action": "duplicate", "order_id": prior["order_id"]}
            if self._store is None or self._persistence_failed:
                return {"action": "rejected", "reason": "Persistent state unavailable"}
            now = datetime.now(ZoneInfo("Asia/Kolkata"))
            if not entry_open(now):
                return {"action": "rejected", "reason": "Outside entry window"}
            self.reset_daily()
            if self._persistence_failed or self._trading_day != datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat():
                return {"action": "rejected", "reason": "Prior-day positions require resolution"}
            if not self._valid_signal(signal):
                return {"action": "rejected", "reason": "Invalid signal"}
            if self._halted or self._daily_pnl <= self._max_daily_loss:
                return {"action": "rejected", "reason": "Risk halt"}
            if self._trade_count >= self._max_trades or len(self.open_positions) >= self._max_concurrent:
                return {"action": "rejected", "reason": "Trade or position limit reached"}
            if any(p.symbol == signal["symbol"] or p.direction == signal["direction"] for p in self.open_positions):
                return {"action": "rejected", "reason": "Duplicate position"}
            capital = float(os.getenv("INITIAL_CAPITAL", "50000"))
            risk = float(os.getenv("RISK_PER_TRADE", "0.01"))
            exposure = sum(p.entry_price * p.quantity for p in self.open_positions)
            planned_loss = sum(max(0, p.entry_price - p.sl_price) * p.quantity for p in self.open_positions)
            quantity = signal["quantity"]
            cost = signal["entry_premium"] * quantity
            loss = (signal["entry_premium"] - signal["sl_price"]) * quantity
            available = capital + min(0, self._daily_pnl)
            if not math.isfinite(capital) or not 0 < risk <= 1 or exposure + cost > available:
                return {"action": "rejected", "reason": "Capital exposure limit"}
            if loss > available * risk or planned_loss + loss > self._daily_pnl - self._max_daily_loss:
                return {"action": "rejected", "reason": "Planned loss budget exceeded"}
            if signal.get("strategy") == "AGENT":
                if os.getenv("ENABLE_AGENT_PAPER_ENTRY") != "1" or os.getenv("ENABLE_CONNECTED_PAPER_ENTRY") != "1" or os.getenv("OFFLINE_SANDBOX") == "1":
                    return {"action":"rejected","reason":"Autonomous paper entry disabled"}
                from strategy.agent_pipeline import risk_preflight
                reason = risk_preflight(signal, self.to_dict(), capital, risk)
                if reason:
                    return {"action":"rejected","reason":reason}
            # Offline synthetic lifecycle tests have no exchange quote.
            if os.getenv("OFFLINE_SANDBOX") != "1":
                try:
                    stamp = datetime.fromisoformat(signal["quote_timestamp"])
                    current = datetime.now(ZoneInfo("Asia/Kolkata"))
                    if stamp.tzinfo is None or not 0 <= (current - stamp).total_seconds() <= 30:
                        raise ValueError("Stale quote")
                    if not entry_open(current):
                        return {"action": "rejected", "reason": "Outside entry window"}
                except (KeyError, ValueError, TypeError, OverflowError):
                    return {"action": "rejected", "reason": "Missing or stale execution quote"}
            return self._commit_paper_entry(signal, request_id)

    @staticmethod
    def _entry_intent(signal):
        return {key: signal.get(key) for key in ("symbol", "direction", "quantity", "strategy")}

    def _commit_candidate(self, candidate):
        """Commit first; on ambiguous failure freeze until durable state is reloaded."""
        try:
            revision = self._store.save(self._revision, candidate)
        except Exception as exc:
            self._persistence_failed = True
            self._halted = True
            self._halt_reason = "Persistent state failure; restart and reconcile"
            logger.error("Paper commit failed: %s", type(exc).__name__)
            return False
        self._revision = revision
        try:
            positions = []
            for raw in candidate["positions"]:
                row = dict(raw)
                for key in ("entry_time", "exit_time", "quote_time"):
                    if row[key] is not None:
                        row[key] = datetime.fromisoformat(row[key])
                positions.append(ManagedPosition(**row))
            adapter = PaperAdapter()
            adapter.authenticate()
            adapter.restore_positions([
                Position(symbol=p.symbol, quantity=p.quantity, average_price=p.entry_price,
                         last_price=p.current_price, order_id=p.order_id, pnl=p.pnl)
                for p in positions if p.status == "OPEN"])
            self._adapter = adapter
            from strategy.spread_lifecycle import validate_groups
            self._spreads = validate_groups(candidate.get("spreads", []))
            self._positions = positions
            self._daily_pnl = candidate["daily_pnl"]
            self._trade_count = candidate["trade_count"]
            self._entry_requests = candidate["entry_requests"]
            self._halted = candidate["halted"]
            self._halt_reason = candidate["halt_reason"]
            return True
        except Exception:
            self._persistence_failed = True
            self._halted = True
            self._halt_reason = "Committed state requires reload"
            return False

    @property
    def open_spreads(self):
        return [s for s in self._spreads if s["status"]=="OPEN"]

    def enter_spread(self, short, long, lots, request_id):
        from strategy.spread_lifecycle import enter
        with self._lock:
            return enter(self,short,long,lots,request_id)

    def exit_spread(self, order_id, short, long, reason="MANUAL"):
        from strategy.spread_lifecycle import close
        with self._lock:
            return close(self,order_id,short,long,reason)

    def _commit_paper_entry(self, signal, request_id):
        if not self._adapter.is_connected:
            return {"action": "rejected", "reason": "Paper adapter disconnected"}
        price = signal["entry_premium"]
        order_id = "PAPER-" + uuid.uuid4().hex
        candidate = self.snapshot()
        pos = ManagedPosition(order_id=order_id, symbol=signal["symbol"],
                              direction=signal["direction"], strategy=signal.get("strategy", ""),
                              entry_time=datetime.now(), entry_price=price, quantity=signal["quantity"],
                              sl_price=signal["sl_price"], target_price=signal["target_price"],
                              current_price=price, peak_price=price)
        row = asdict(pos)
        row["entry_time"] = pos.entry_time.isoformat()
        candidate["positions"].append(row)
        candidate["trade_count"] += 1
        candidate["entry_requests"][request_id] = {"order_id": order_id, "intent": self._entry_intent(signal), "api_intent": signal.get("api_intent")}
        if not self._commit_candidate(candidate):
            return {"action": "uncertain", "reason": "Reload durable state before retry"}
        return {"action": "executed", "order_id": order_id, "fill_price": price}

    def _commit_paper_exit(self, pos, price, reason):
        if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            return {"action": "rejected", "reason": "Valid exit price required"}
        candidate = self.snapshot()
        row = next(r for r in candidate["positions"] if r["order_id"] == pos.order_id)
        pnl = (price - pos.entry_price) * pos.quantity
        row.update(status="CLOSED", exit_time=datetime.now().isoformat(),
                   exit_price=price, exit_reason=reason, pnl=pnl)
        candidate["daily_pnl"] += pnl
        if candidate["daily_pnl"] <= self._max_daily_loss:
            candidate["halted"] = True
            candidate["halt_reason"] = "Daily loss limit reached"
        if not self._commit_candidate(candidate):
            return {"action": "uncertain", "reason": "Reload durable state before retry"}
        return {"action": "executed", "pnl": pnl, "order_id": pos.order_id}

    def confirm_signal(self, index: int) -> dict:
        """
        Confirm a pending signal (manual mode). Called from dashboard.
        """
        with self._lock:
            if index < 0 or index >= len(self._pending_signals):
                return {"action": "rejected", "reason": "Invalid signal index"}
            signal = self._pending_signals.pop(index)
            try:
                age = (datetime.now() - datetime.fromisoformat(signal["received_at"])).total_seconds()
            except (ValueError, KeyError, TypeError):
                age = float("inf")
            if not 0 <= age <= 60 or not self._valid_signal(signal):
                return {"action": "rejected", "reason": "Expired or invalid signal"}
            if self._halted or self._daily_pnl <= self._max_daily_loss:
                return {"action": "rejected", "reason": "Trading halted or loss limit reached"}
            if self._trade_count >= self._max_trades or len(self.open_positions) >= self._max_concurrent:
                return {"action": "rejected", "reason": "Trade or position limit reached"}
            if any(p.direction == signal.get("direction") for p in self.open_positions):
                return {"action": "rejected", "reason": "Duplicate direction"}
            return self._execute_entry(signal)

    def reject_signal(self, index: int) -> dict:
        """Reject a pending signal (manual mode)."""
        with self._lock:
            if index < 0 or index >= len(self._pending_signals):
                return {"action": "rejected", "reason": "Invalid signal index"}
            signal = self._pending_signals.pop(index)
            logger.info(f"Signal REJECTED by user: {signal.get('symbol')}")
            return {"action": "rejected", "reason": "Rejected by user"}

    @staticmethod
    def _valid_signal(signal):
        try:
            quantity = signal.get("quantity", signal.get("lots"))
            entry = signal["entry_premium"]
            sl = signal.get("sl_price", entry * 0.85)
            target = signal.get("target_price", entry * 1.50)
            return (type(quantity) is int and quantity > 0
                    and bool(signal["symbol"]) and signal.get("direction") in ("CALL", "PUT")
                    and all(math.isfinite(x) for x in (entry, sl, target))
                    and 0 < sl < entry < target)
        except (KeyError, TypeError, ValueError, OverflowError):
            return False

    def _execute_entry(self, signal: dict, request_id=None) -> dict:
        """Place the actual entry order via the adapter."""
        symbol = signal["symbol"]
        quantity = signal.get("quantity", signal.get("lots"))
        entry_premium = signal.get("entry_premium", 0)

        resp = self._adapter.buy(
            symbol=symbol,
            quantity=quantity,
            price=entry_premium,
            tag=signal.get("strategy", "")[:20],
        )

        if (resp.status == OrderStatus.COMPLETE and resp.filled_quantity == quantity
                and math.isfinite(resp.average_price) and resp.average_price > 0):
            fill_price = resp.average_price if resp.average_price > 0 else entry_premium
            pos = ManagedPosition(
                order_id=resp.order_id,
                symbol=symbol,
                direction=signal.get("direction", ""),
                strategy=signal.get("strategy", ""),
                entry_time=datetime.now(),
                entry_price=fill_price,
                current_price=fill_price,
                peak_price=fill_price,
                quantity=quantity,
                sl_price=signal.get("sl_price", fill_price * 0.85),
                target_price=signal.get("target_price", fill_price * 1.50),
                final_score=signal.get("final_score", 0),
                ml_prob=signal.get("ml_prob", 0),
            )
            self._positions.append(pos)
            self._trade_count += 1
            if request_id is not None:
                self._entry_requests[request_id] = resp.order_id
            if not self._persist():
                return {"action": "uncertain", "reason": "Simulated fill not durably recorded; do not retry until reconciled", "order_id": resp.order_id}

            logger.info(
                f"ENTRY: {signal.get('direction')} {symbol} ×{quantity} @ ₹{fill_price:.2f} "
                f"[{signal.get('strategy')}] score={signal.get('final_score', 0):.2f} "
                f"→ {resp.order_id}"
            )

            return {
                "action": "executed",
                "reason": f"Order placed: {resp.order_id}",
                "order_id": resp.order_id,
                "fill_price": fill_price,
            }
        else:
            logger.warning(f"ENTRY FAILED: {symbol} — {resp.message}")
            return {"action": "rejected", "reason": f"Order failed: {resp.message}"}

    # ── Exit ──────────────────────────────────────────────────────────

    @staticmethod
    def _connected_quote_valid(stamp):
        if os.getenv("CONNECTED_PAPER_ONLY") != "1" or os.getenv("OFFLINE_SANDBOX") == "1":
            return True
        try:
            now = datetime.now(ZoneInfo("Asia/Kolkata"))
            ts = datetime.fromisoformat(stamp)
            return ts.tzinfo is not None and market_open(now) and 0 <= (now-ts).total_seconds() <= 30
        except (ValueError, TypeError, OverflowError):
            return False

    def exit_position(self, order_id: str, price: float = 0, reason: str = "MANUAL", quote_timestamp=None) -> dict:
        """Exit a specific position by its order_id."""
        with self._lock:
            if self._persistence_failed:
                return {"action": "uncertain", "reason": "Persistent state requires reconciliation"}
            pos = next((p for p in self._positions if p.order_id == order_id and p.status == "OPEN"), None)
            if not pos:
                return {"action": "rejected", "reason": f"No open position with ID {order_id}"}

            if os.getenv("CONNECTED_PAPER_ONLY") == "1":
                if self._store is None:
                    return {"action": "rejected", "reason": "Persistent state unavailable"}
                if not self._connected_quote_valid(quote_timestamp):
                    return {"action": "rejected", "reason": "Fresh in-session exit bid required"}
                return self._commit_paper_exit(pos, price, reason)

            resp = self._adapter.sell(
                symbol=pos.symbol,
                quantity=pos.quantity,
                price=price,
                tag=reason[:20],
            )

            if (resp.status == OrderStatus.COMPLETE and resp.filled_quantity == pos.quantity
                    and math.isfinite(resp.average_price) and resp.average_price > 0):
                fill = resp.average_price if resp.average_price > 0 else price
                pnl = (fill - pos.entry_price) * pos.quantity
                pos.status = "CLOSED"
                pos.exit_time = datetime.now()
                pos.exit_price = fill
                pos.exit_reason = reason
                pos.pnl = pnl
                self._daily_pnl += pnl

                logger.info(
                    f"EXIT: {pos.symbol} ×{pos.quantity} @ ₹{fill:.2f} "
                    f"P&L=₹{pnl:+,.0f} [{reason}]"
                )

                # Check max daily loss after exit
                if self._daily_pnl <= self._max_daily_loss:
                    self._halted = True
                    self._halt_reason = f"Max daily loss breached (₹{self._daily_pnl:,.0f})"
                    logger.warning(f"HALT: {self._halt_reason}")

                if not self._persist():
                    return {"action": "uncertain", "reason": "Simulated exit not durably recorded", "order_id": resp.order_id}
                return {"action": "executed", "pnl": pnl, "order_id": resp.order_id}
            else:
                logger.error(f"EXIT FAILED: {pos.symbol} — {resp.message}")
                return {"action": "rejected", "reason": resp.message}

    # ── SL Management ─────────────────────────────────────────────────

    def update_sl(self, order_id: str, new_sl: float):
        """Update the SL price for a managed position."""
        for pos in self._positions:
            if pos.order_id == order_id and pos.status == "OPEN":
                old_sl = pos.sl_price
                if new_sl > old_sl:
                    pos.sl_price = new_sl
                    # If there's a live SL order on the broker, modify it
                    if pos.sl_order_id and self._mode != "paper":
                        self._adapter.modify_order(
                            pos.sl_order_id,
                            trigger_price=new_sl,
                        )
                    logger.debug(f"SL updated: {pos.symbol} ₹{old_sl:.2f} → ₹{new_sl:.2f}")
                break

    def check_sl_target(self, symbol: str, current_price: float, quote_timestamp=None):
        """Check if any open position has hit SL or target. Called by tick monitor."""
        if not math.isfinite(current_price) or current_price <= 0:
            return
        with self._lock:
            if not self._connected_quote_valid(quote_timestamp):
                return
            for pos in self._positions:
                if pos.symbol != symbol or pos.status != "OPEN":
                    continue
                pos.current_price = current_price
                pos.quote_time = datetime.fromisoformat(quote_timestamp) if quote_timestamp else datetime.now()
                pos.peak_price = max(pos.peak_price, current_price)
                pos.pnl = (current_price - pos.entry_price) * pos.quantity

                if self._emergency:
                    self.exit_position(pos.order_id, price=current_price, reason="KILL_SWITCH", quote_timestamp=quote_timestamp)
                elif os.getenv("CONNECTED_PAPER_ONLY") == "1" and (exit_due(datetime.now(ZoneInfo("Asia/Kolkata"))) or self._trading_day != datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()):
                    self.exit_position(pos.order_id, price=current_price, reason="SESSION_EXIT", quote_timestamp=quote_timestamp)
                elif current_price <= pos.sl_price:
                    self.exit_position(pos.order_id, price=current_price, reason="SL_HIT", quote_timestamp=quote_timestamp)
                elif current_price >= pos.target_price:
                    self.exit_position(pos.order_id, price=current_price, reason="TARGET_HIT", quote_timestamp=quote_timestamp)
                elif pos.peak_price >= pos.entry_price * 1.10:
                    pos.sl_price = max(pos.sl_price, round(pos.peak_price * 0.95, 2))
                if pos in self._positions and pos.status == "OPEN":
                    self._persist()

    # ── Safety ────────────────────────────────────────────────────────

    def kill_switch(self) -> dict:
        """
        EMERGENCY: Close all positions, cancel all orders, halt trading.
        """
        with self._lock:
            self._halted = True
            self._halt_reason = "KILL SWITCH activated"
            self._emergency = True
            self._persist()
            self._pending_signals.clear()
            logger.warning("=" * 50)
            logger.warning("  KILL SWITCH ACTIVATED")
            logger.warning("=" * 50)

            # Close managed positions
            results = []
            for pos in self._positions:
                if pos.status == "OPEN":
                    if os.getenv("CONNECTED_PAPER_ONLY") == "1":
                        results.append({"action": "rejected", "reason": "Awaiting fresh bid", "order_id": pos.order_id})
                        continue
                    result = self.exit_position(pos.order_id, price=pos.current_price, reason="KILL_SWITCH")
                    results.append(result)

            # Never issue account-wide exits or retry uncertain fills blindly.
            adapter_results = []

            return {
                "halted": True,
                "positions_closed": sum(r.get("action") == "executed" for r in results),
                "positions_remaining": len(self.open_positions),
                "results": results,
                "adapter_exits": len(adapter_results),
                "daily_pnl": self._daily_pnl,
            }

    def resume(self) -> dict:
        """Resume trading after a halt (manual action)."""
        with self._lock:
            if self._persistence_failed:
                return {"halted": True, "reason": "Persistent state failure"}
            self.reset_daily()
            if self._persistence_failed:
                return {"halted": True, "reason": "Persistent state failure"}
            if self._emergency and (self.open_positions or self.open_spreads):
                return {"halted": True, "reason": "Emergency exits pending"}
            if self._daily_pnl <= self._max_daily_loss:
                return {"halted": True, "reason": "Daily loss limit reached"}
            self._halted = False
            self._halt_reason = ""
            self._emergency = False
            if not self._persist():
                return {"halted": True, "reason": "Persistent state failure"}
            logger.info("Trading RESUMED")
            return {"halted": False}

    # ── Reconciliation ────────────────────────────────────────────────

    def reconcile(self) -> dict:
        """
        Compare our internal state vs the broker's actual positions.
        Returns discrepancies for manual review.
        """
        broker_positions = self._adapter.get_positions()
        our_open = {p.symbol: p for p in self.open_positions}
        broker_open = {p.symbol: p for p in broker_positions}

        discrepancies = []
        # Positions we think are open but broker doesn't have
        for sym, pos in our_open.items():
            if sym not in broker_open:
                discrepancies.append({
                    "type": "PHANTOM",
                    "symbol": sym,
                    "our_qty": pos.quantity,
                    "broker_qty": 0,
                    "message": f"We think {sym} is open but broker has no position",
                })

        # Positions broker has but we don't track
        for sym, bpos in broker_open.items():
            if sym not in our_open:
                discrepancies.append({
                    "type": "ORPHAN",
                    "symbol": sym,
                    "our_qty": 0,
                    "broker_qty": bpos.quantity,
                    "message": f"Broker has {sym} ×{bpos.quantity} but we don't track it",
                })

        # Quantity mismatches
        for sym in set(our_open) & set(broker_open):
            if our_open[sym].quantity != broker_open[sym].quantity:
                discrepancies.append({
                    "type": "QTY_MISMATCH",
                    "symbol": sym,
                    "our_qty": our_open[sym].quantity,
                    "broker_qty": broker_open[sym].quantity,
                    "message": f"{sym}: we have ×{our_open[sym].quantity}, broker has ×{broker_open[sym].quantity}",
                })

        if discrepancies:
            logger.warning(f"RECONCILIATION: {len(discrepancies)} discrepancy(ies)")
            for d in discrepancies:
                logger.warning(f"  {d['type']}: {d['message']}")
        else:
            logger.debug("Reconciliation: all positions match")

        return {"discrepancies": discrepancies, "our_open": len(our_open), "broker_open": len(broker_open)}

    # ── State for dashboard ───────────────────────────────────────────

    def to_dict(self) -> dict:
        """Return full state for the dashboard API."""
        return {
            "mode": self._mode,
            "broker": self._adapter.broker_name,
            "connected": self._adapter.is_connected,
            "halted": self._halted,
            "halt_reason": self._halt_reason,
            "persistence_ready": self._store is not None and not self._persistence_failed,
            "trading_day": self._trading_day,
            "daily_pnl": round(self._daily_pnl, 2),
            "daily_estimated_costs": round((sum(estimate_cost(p.entry_price,p.exit_price,p.quantity) for p in self.closed_positions if p.exit_time and p.exit_time.date().isoformat()==self._trading_day)+sum(g["cost"] for g in self._spreads if g["status"]=="CLOSED" and g["exit_time"][:10]==self._trading_day)),2),
            "daily_estimated_net_pnl": round(self._daily_pnl-sum(estimate_cost(p.entry_price,p.exit_price,p.quantity) for p in self.closed_positions if p.exit_time and p.exit_time.date().isoformat()==self._trading_day)-sum(g["cost"] for g in self._spreads if g["status"]=="CLOSED" and g["exit_time"][:10]==self._trading_day),2),
            "trade_count": self._trade_count,
            "max_daily_loss": self._max_daily_loss,
            "max_concurrent": self._max_concurrent,
            "confirmation_mode": self._confirmation_mode,
            "open_positions": [
                {
                    "order_id": p.order_id,
                    "symbol": p.symbol,
                    "direction": p.direction,
                    "strategy": p.strategy,
                    "entry_time": p.entry_time.isoformat(),
                    "entry_price": p.entry_price,
                    "quantity": p.quantity,
                    "sl_price": p.sl_price,
                    "target_price": p.target_price,
                    "current_price": p.current_price,
                    "quote_time": p.quote_time.isoformat() if p.quote_time else None,
                    "peak_price": p.peak_price,
                    "pnl": round(p.pnl, 2),
                    "final_score": p.final_score,
                }
                for p in self.open_positions
            ],
            "closed_positions": [
                {
                    "order_id": p.order_id,
                    "symbol": p.symbol,
                    "direction": p.direction,
                    "strategy": p.strategy,
                    "entry_price": p.entry_price,
                    "exit_price": p.exit_price,
                    "estimated_cost": estimate_cost(p.entry_price,p.exit_price,p.quantity),
                    "estimated_net_pnl": round(p.pnl-estimate_cost(p.entry_price,p.exit_price,p.quantity),2),
                    "pnl": round(p.pnl, 2),
                    "exit_reason": p.exit_reason,
                }
                for p in self.closed_positions
            ],
            "open_spreads": __import__("copy").deepcopy(self.open_spreads),
            "closed_spreads": __import__("copy").deepcopy([s for s in self._spreads if s["status"]=="CLOSED"]),
            "pending_signals": self._pending_signals,
        }
