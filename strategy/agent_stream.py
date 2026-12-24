"""Coalesce market ticks into bounded observation triggers.
Callbacks never execute orders or perform network/database work.
"""
from threading import Lock
from time import monotonic

class TickTrigger:
    def __init__(self,interval=60,clock=monotonic):
        self.interval=interval
        self.clock=clock
        self.lock=Lock()
        self.pending=False
        self.last=float("-inf")

    def on_tick(self,tick):
        if tick.get("symbol") and tick.get("timestamp") is not None:
            with self.lock:
                self.pending=True

    def consume(self):
        with self.lock:
            now=self.clock()
            if not self.pending or now-self.last<self.interval:
                return False
            self.pending=False
            self.last=now
            return True

class QuoteCache:
    def __init__(self):
        self.lock=Lock()
        self.generation=0
        self.rows={}

    def reset(self):
        with self.lock:
            self.generation+=1
            self.rows.clear()
            return self.generation

    def put(self,generation,tick):
        from datetime import datetime
        from strategy.agent_coordinator import IST
        from strategy.market_agents import fresh
        ts=tick.get("timestamp")
        if not isinstance(ts,datetime) or not tick.get("symbol"):
            return
        ts=ts.replace(tzinfo=IST) if ts.tzinfo is None else ts
        if not fresh(ts,datetime.now(IST),30):
            return
        with self.lock:
            if generation!=self.generation:
                return
            old=self.rows.get(tick["symbol"])
            if old is None or ts>=old["timestamp"]:
                self.rows[tick["symbol"]]=dict(tick,timestamp=ts)

    def read(self,symbols,now):
        from strategy.market_agents import fresh
        with self.lock:
            if any(s not in self.rows or not fresh(self.rows[s]["timestamp"],now,30) for s in symbols):
                raise LookupError("Incomplete or stale streaming evidence")
            return {s:dict(self.rows[s]) for s in symbols}
