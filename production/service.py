"""Gunicorn application factory. Use a single worker without preload."""
import hmac
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from broker.session_calendar import IST, market_open
from .engine import Engine, Limits, fresh
from .ledger import Journal
from .reconcile import Blocked, require, reconcile
from broker.live_readiness import snapshot


def authorization(env, account, day):
    mode = env.get("LIVE_MODE", "observe")
    require(mode in ("observe", "exit", "agent") and env.get("TRADE_MODE") == "zerodha"
            and env.get("OFFLINE_SANDBOX") != "1" and env.get("CONNECTED_PAPER_ONLY") != "1",
            "Invalid production mode")
    if mode == "observe":
        return None, False
    require(env.get("LIVE_APPROVAL") == f"REAL-{mode}-{account}-{day}", "Daily approval missing")
    return day, mode == "agent"


def preflight(journal, now):
    checked = journal.state.get("preflight")
    require(checked and checked[:10] == now.date().isoformat()
            and fresh(datetime.fromisoformat(checked), now, 600)
            and not journal.state["halt"], "Recent read-only preflight required")


def reset_flat(journal, kite, day, confirmation):
    """Explicit offline-worker reset. Preserve history, attempts and all daily limits."""
    s = journal.state
    require(confirmation == f"RESET-{s['account']}-{day}" and s["halt"], "Invalid reset")
    require(all(g.get("closed") for g in s["groups"]), "Unresolved group")
    book = snapshot(kite, s["account"])
    require(not reconcile(s["groups"], book, day), "Pending order")
    s.update(halt="", last_error="", preflight=None)
    journal.save("operator reset")


def dashboard(engine, token):
    require(len(token) >= 32 and token.isascii() and not any(c.isspace() for c in token),
            "Invalid operator secret")
    html = Path(__file__).with_name("operator.html").read_bytes()

    def application(environ, start_response):
        path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]

        def reply(status, obj, mime="application/json"):
            start_response(status, [("Content-Type", mime), ("Cache-Control", "no-store"),
                                    ("X-Frame-Options", "DENY"), ("X-Content-Type-Options","nosniff"),
                                    ("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                                     "script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")])
            return [obj if isinstance(obj, bytes) else json.dumps(obj).encode()]

        if path == "/" and method == "GET":
            return reply("200 OK", html, "text/html; charset=utf-8")
        if path == "/health" and method == "GET":
            ok = time.monotonic() - engine.heartbeat < 45
            return reply("200 OK" if ok else "503 Unavailable", {"worker":ok})
        if not hmac.compare_digest(environ.get("HTTP_AUTHORIZATION","").encode(),
                                   ("Bearer "+token).encode()):
            return reply("401 Unauthorized", {})
        if path == "/state" and method == "GET":
            state = engine.j.read()
            with engine.j.lock:
                state["checked"] = engine.s["checked"]
            return reply("200 OK", dict(state, limits=vars(engine.limits),
                         authorized_day=engine.day, agent=engine.auto,
                         worker_age=round(time.monotonic()-engine.heartbeat, 1)))
        if method == "POST" and path in ("/kill","/exit"):
            try:
                engine.control(path[1:], environ.get("HTTP_GROUP"))
            except Blocked:
                return reply("409 Conflict", {})
            return reply("202 Accepted", {"requested":True})
        return reply("404 Not Found", {})
    return application


def create_app():
    from kiteconnect import KiteConnect
    from data.kite_adapter import KiteMarketDataAdapter

    class PacedData(KiteMarketDataAdapter):
        next_quote = 0

        def quotes(self, symbols):
            time.sleep(max(0, self.next_quote-time.monotonic()))
            self.next_quote = time.monotonic()+1.1
            return super().quotes(symbols)

    def secret(name):
        return Path("/run/secrets",name).read_text().strip()

    os.umask(0o077)
    account = os.environ["KITE_USER_ID"]
    day = datetime.now(IST).date().isoformat()
    authorized, auto = authorization(os.environ, account, day)
    limits = Limits(**{k:float(os.environ["LIVE_"+k.upper()]) for k in Limits.__annotations__})
    kite = KiteConnect(api_key=secret("kite_key"), timeout=5)
    kite.set_access_token(secret("kite_token"))
    journal = Journal("/state/live.db", account)
    if auto and not any(not g.get("closed") for g in journal.state["groups"]):
        preflight(journal, datetime.now(IST))
    engine = Engine(journal, kite, PacedData(kite), limits, authorized, auto)
    engine.heartbeat = time.monotonic()
    app = dashboard(engine, secret("operator"))

    def worker():
        while True:
            now = engine.clock()
            if now.date().isoformat() != day:
                if engine.active():
                    engine.fail(Blocked("New day with exposure"))
                else:
                    engine.j.save("session ended")
                return
            if market_open(now) or engine.active() or engine.recovering:
                engine.tick()
            engine.heartbeat = time.monotonic()
            time.sleep(2 if engine.active() else 10)

    threading.Thread(target=worker, name="kite", daemon=True).start()
    return app
