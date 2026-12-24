"""Experimental offline spread ledger. Not connected to the trading manager.
Both legs are represented by one durable transaction; no broker calls.
"""
import json
import os
from sqlalchemy import text
from strategy.defined_risk_spread import credit_vertical
from broker.session_calendar import entry_open,market_open
from math import isfinite

class SpreadLedger:
    def __init__(self,engine):
        self.engine=engine

    def initialize(self):
        with self.engine.begin() as c:
            c.execute(text("""CREATE TABLE IF NOT EXISTS experimental_paper_spreads (
                request_id TEXT PRIMARY KEY, payload JSONB NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('OPEN','CLOSED')))"""))

    def enter(self,key,short,long,lots,now,max_loss):
        if os.getenv('OFFLINE_SANDBOX') != '1' or os.getenv('CONNECTED_PAPER_ONLY') == '1':
            raise RuntimeError('Experimental spreads require isolated offline sandbox')
        if not entry_open(now) or not isinstance(key,str) or not 1<=len(key)<=128 or not isfinite(max_loss) or max_loss<=0:
            raise ValueError("Invalid entry")
        preview=credit_vertical(short,long,lots,now)
        if preview["max_loss_before_costs"]>max_loss:
            raise ValueError("Spread risk exceeds budget")
        payload=dict(preview,entry_time=now.isoformat(),expiry=short.expiry.isoformat())
        with self.engine.begin() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(711011)"))
            c.execute(text("LOCK TABLE experimental_paper_spreads IN EXCLUSIVE MODE"))
            state=None
            if c.execute(text("SELECT to_regclass('connected_paper_state')")).scalar_one() is not None:
                state=c.execute(text("SELECT payload FROM connected_paper_state WHERE state_id = 'kite-paper'")).scalar_one_or_none()
            if state is not None:
                raise RuntimeError("Spread ledger cannot coexist with connected paper portfolio")
            existing=c.execute(text("SELECT payload FROM experimental_paper_spreads WHERE request_id=:key"),{"key":key}).scalar_one_or_none()
            if existing is not None:
                if existing!=payload:
                    raise ValueError("Request conflict")
                return existing
            if c.execute(text("SELECT count(*) FROM experimental_paper_spreads WHERE status='OPEN'")).scalar_one():
                raise ValueError("Existing spread exposure")
            c.execute(text("INSERT INTO experimental_paper_spreads VALUES(:key,CAST(:payload AS JSONB),'OPEN')"),{"key":key,"payload":json.dumps(payload,allow_nan=False)})
        return payload

    def recover(self):
        with self.engine.connect() as c:
            return [dict(request_id=r.request_id,payload=r.payload) for r in c.execute(text("SELECT request_id,payload FROM experimental_paper_spreads WHERE status='OPEN'"))]
