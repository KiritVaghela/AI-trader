"""One NIFTY group, one lot, one outstanding IOC. No paper execution fallback."""
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, time

from broker.live_readiness import snapshot
from broker.session_calendar import IST, entry_open, market_open, exit_due
from strategy.defined_risk_spread import credit_vertical
from strategy.kite_agents import observe, stamp
from strategy.market_agents import fresh
from strategy.spread_monitor import fetch_legs
from strategy.spread_selection import select
from .reconcile import Blocked, positive, reconcile, require, TERMINAL


@dataclass(frozen=True)
class Limits:
    capital: float
    trade_loss: float
    day_loss: float
    cost_reserve: float
    max_width_pct: float

    def __post_init__(self):
        require(all(positive(x) for x in vars(self).values())
                and self.cost_reserve < self.trade_loss <= self.day_loss <= self.capital
                and self.max_width_pct < 100, "Invalid limits")


def balances(g):
    result = dict.fromkeys(g["symbols"], 0)
    for o in g["orders"]:
        result["NFO:" + o["tradingsymbol"]] += o.get("filled", 0) * (
            1 if o["transaction_type"] == "BUY" else -1)
    return result


def cash(g):
    return sum(o.get("value", 0) * (1 if o["transaction_type"] == "SELL" else -1)
               for o in g["orders"])


def request(leg, side, qty):
    return dict(exchange="NFO", tradingsymbol=leg.symbol[4:], transaction_type=side,
                quantity=qty, product="MIS", variety="regular", order_type="LIMIT",
                price=leg.ask if side == "BUY" else leg.bid)


class Engine:
    def __init__(self, journal, kite, data, limits, authorized_day=None, auto=False,
                 clock=lambda: datetime.now(IST)):
        self.j, self.kite, self.data, self.limits = journal, kite, data, limits
        self.s, self.clock = journal.state, clock
        self.day, self.auto = authorized_day, auto
        self.last_scan = None
        self.recovering = True

    def active(self):
        return next((g for g in self.s["groups"] if not g.get("closed")), None)

    def control(self, action, group_id=None):
        with self.j.lock:
            g = self.active()
            if action == "kill":
                self.s["halt"] = "Operator kill"
            else:
                require(action == "exit" and g and g["id"] == group_id, "Group changed")
            if g:
                g["exit"] = action
            self.j.save(action)

    def tick(self):
        try:
            self.cycle()
        except Exception as exc:
            # SDK timeouts and token exceptions must never cause another submission.
            self.fail(exc)

    def fail(self, exc):
        self.s["halt"] = self.s["halt"] or (str(exc) if isinstance(exc, Blocked) else type(exc).__name__)
        g = self.active()
        if g:
            g["exit"] = g.get("exit") or "Safety halt"
        self.s["last_error"] = str(exc) if isinstance(exc, Blocked) else type(exc).__name__
        self.j.save("blocked")

    def cycle(self):
        now = self.clock()
        day = now.date().isoformat()
        require(os.getenv("OFFLINE_SANDBOX") != "1", "Offline environment")
        g = self.active()
        require(not g or g["day"] == day, "Prior-day exposure requires review")
        book = snapshot(self.kite, self.s["account"])
        waiting = reconcile(self.s["groups"], book, day)
        self.s["checked"] = self.clock().isoformat()
        # Archive prior sessions in the journal without copying them into every new event.
        self.s["groups"] = [x for x in self.s["groups"] if x["day"] == day]
        if self.recovering and g:
            self.s["halt"] = self.s["halt"] or "Restart with exposure"
            g["exit"] = g.get("exit") or "Recovery"
        if self.recovering and not g:
            self.j.save("reconciled flat")
        self.recovering = False
        if waiting:
            pending = g["orders"][-1]
            require(fresh(datetime.fromisoformat(pending["sent"]), self.clock(), 15),
                    "IOC still pending")
            self.j.save("pending")
            return
        today = [x for x in self.s["groups"] if x["day"] == day]
        self.s["daily_reserved_net"] = sum(x["reserved_net"] for x in today if x.get("closed"))
        self.s["attempts"] = len(today)
        if g:
            self.manage(g, book)
            return
        if self.s["daily_reserved_net"] <= -self.limits.day_loss and not self.s["halt"]:
            self.s["halt"] = "Daily stop"
            self.j.save("daily stop")
        if self.s["halt"] or not entry_open(now) or now.time() < time(9,45):
            return
        if self.last_scan and (now-self.last_scan).total_seconds() < 60:
            return
        self.last_scan = now
        if self.day is None:
            spot = self.data.quotes(["NSE:NIFTY 50"])["NSE:NIFTY 50"]
            equity = book["margins"]["equity"]
            require(positive(spot["last_price"]) and fresh(stamp(spot["timestamp"]), self.clock(), 10)
                    and equity["enabled"] is True and positive(equity["available"]["cash"]),
                    "Read-only preflight failed")
        d = observe(self.data, self.clock, "NIFTY")
        self.s["proposal"] = {k:v for k,v in d.items() if k != "snapshot"}
        if self.day is None and d.get("snapshot", {}).get("quotes") and not self.s["halt"]:
            self.s["preflight"] = self.clock().isoformat()
        self.j.save("observed")
        key = str(int(now.timestamp()) // 300)
        if (d["candidate"] == "NO_TRADE" or self.day != day or not self.auto or len(today) >= 3
                or any(x["bucket"] == key for x in today)):
            return
        if d["candidate"] == "CREDIT_SPREAD":
            require(os.getenv("ENABLE_AGENT_SPREAD_ENTRY") == "1", "Spreads disabled")
            pair = select(self.data, d)
            if not pair:
                return
            symbols = [pair[1].symbol, pair[0].symbol]
        else:
            symbols = [d["contract"]]
        g = dict(id=secrets.token_hex(8), day=day, bucket=key, symbols=symbols, orders=[],
                 candidate=d["candidate"], signal=d["timestamp"], expiry=d["expiry"],
                 reserve=self.limits.cost_reserve)
        self.enter(g, book)

    def quotes(self, symbols, entry=True):
        legs = fetch_legs(self.data, symbols)
        for l in legs:
            require(l.symbol.startswith("NFO:") and l.underlying == "NIFTY"
                    and l.side in ("CE","PE") and l.lot_size > 0 and positive(l.strike)
                    and positive(l.bid) and positive(l.ask) and l.ask >= l.bid
                    and fresh(l.timestamp, self.clock(), 5), "Invalid or stale quote")
            if entry:
                require(min(l.bid_qty, l.ask_qty) >= l.lot_size
                        and (l.ask/l.bid-1)*100 <= self.limits.max_width_pct,
                        "Insufficient liquidity")
        return legs

    def enter(self, g, book):
        legs = self.quotes(g["symbols"])
        long = legs[0]
        q = long.lot_size
        require(long.expiry.isoformat() == g["expiry"] and long.expiry >= self.clock().date()
                and g.get("qty", q) == q, "Contract mismatch")
        g["qty"] = q
        reqs = [request(long, "BUY", q)]
        risk = long.ask * q
        if len(legs) == 2:
            short = legs[1]
            preview = credit_vertical(short, long, 1, self.clock())
            risk = max(risk, preview["max_loss_before_costs"])
            reqs.append(request(short, "SELL", q))
            if g["orders"]:
                require(g["orders"][0]["value"] < short.bid*q, "Credit lost")
                risk = max(risk, abs(short.strike-long.strike)*q - short.bid*q
                           + g["orders"][0]["value"])
        else:
            require({"BUY_CALL":"CE","BUY_PUT":"PE"}.get(g["candidate"]) == long.side,
                    "Direction mismatch")
        loss = risk + g["reserve"]
        require(loss <= self.limits.trade_loss and
                loss <= self.limits.day_loss + min(0, self.s["daily_reserved_net"]), "Loss budget")
        basket = self.kite.basket_order_margins(reqs, consider_positions=False)
        margin = max(basket["initial"]["total"], basket["final"]["total"], long.ask*q)
        funds = book["margins"]["equity"]
        require(funds["enabled"] is True and all(positive(x) for x in
                (basket["initial"]["total"], basket["final"]["total"], funds["available"]["cash"]))
                and margin + g["reserve"] <= min(self.limits.capital, funds["available"]["cash"]),
                "Margin unavailable")
        g.update(risk=loss, margin=margin)
        self.submit(g, reqs[len(g["orders"])], legs, True)

    def submit(self, g, req, legs, entry):
        with self.j.lock:
            now = self.clock()
            require(self.day == g["day"] == now.date().isoformat() and market_open(now)
                    and os.getenv("OFFLINE_SANDBOX") != "1", "Writes locked")
            require(all(fresh(l.timestamp, now, 5) for l in legs), "Quote expired")
            if entry:
                require(self.auto and not self.s["halt"] and not g.get("exit") and entry_open(now)
                        and now.time() >= time(9,45) and fresh(datetime.fromisoformat(g["signal"]), now, 30)
                        and (len(legs) == 1 or os.getenv("ENABLE_AGENT_SPREAD_ENTRY") == "1"),
                        "Entry no longer authorized")
                require(fresh(datetime.fromisoformat(self.s["checked"]), now, 15),
                        "Broker snapshot expired")
                if not g["orders"]:
                    self.s["groups"].append(g)
            params = dict(req, tag="P12"+secrets.token_hex(8), validity="IOC")
            o = dict(params, status="UNKNOWN", sent=now.isoformat(), entry=entry)
            g["orders"].append(o)
            self.s["attempts"] = len(self.s["groups"])
            self.j.save("intent")
            oid = self.kite.place_order(**params)
            require(isinstance(oid, str) and oid, "Missing acknowledgement")
            o.update(id=oid, status="ACK")
            self.j.save("acknowledged")

    def manage(self, g, book):
        net = balances(g)
        last = g["orders"][-1]
        require(last["status"] in TERMINAL, "Pending order")
        if not any(net.values()):
            g.update(closed=self.clock().isoformat(), gross=cash(g),
                     reserved_net=cash(g) - (g["reserve"] if any(o["filled"] for o in g["orders"]) else 0))
            if last["status"] != "COMPLETE":
                self.s["halt"] = self.s["halt"] or "Unfilled entry"
            self.s["daily_reserved_net"] += g["reserved_net"]
            self.j.save("closed")
            return
        if last["status"] != "COMPLETE":
            self.s["halt"] = self.s["halt"] or "Incomplete IOC"
            g["exit"] = "Incomplete IOC"
            require(last["entry"], "Incomplete exit requires broker review")
        if self.s["halt"] or exit_due(self.clock()):
            g["exit"] = g.get("exit") or "Session or risk stop"
        if not g.get("exit") and len(g["orders"]) < len(g["symbols"]):
            require(net[g["symbols"][0]] == g["qty"], "Hedge not filled")
            return self.enter(g, book)
        if not g.get("exit"):
            legs = self.quotes(g["symbols"], False)
            basis = cash(g)
            pnl = basis + sum(net[l.symbol]*(l.bid if net[l.symbol] > 0 else l.ask) for l in legs)
            g["marked_gross"] = pnl
            if (pnl - g["reserve"] <= -self.limits.trade_loss
                    or self.s["daily_reserved_net"] + pnl - g["reserve"] <= -self.limits.day_loss
                    or pnl <= -abs(basis)*(1 if basis > 0 else .25)):
                g["exit"] = "Stop loss"
            elif pnl >= abs(basis)*.5:
                g["exit"] = "Target"
            g["marked_at"] = self.clock().isoformat()
            self.j.save("marked")
        if g.get("exit"):
            self.j.save("exit requested")
            symbol = min((k for k,v in net.items() if v), key=net.get)
            leg, = self.quotes([symbol], False)
            qty = abs(net[symbol])
            buying = net[symbol] < 0
            require((leg.ask_qty if buying else leg.bid_qty) >= qty, "Insufficient exit depth")
            self.submit(g, request(leg, "BUY" if buying else "SELL", qty), [leg], False)
