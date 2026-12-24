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
