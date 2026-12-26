"""Run without Kite credentials, Docker, network or third-party test packages."""
import json
import os
import tempfile
import time
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from production.engine import Engine, Limits, IST
from production.ledger import Journal
from production.service import authorization, dashboard, Blocked

NOW = datetime(2026,12,24,10,0,tzinfo=IST)
DAY = NOW.date().isoformat()
LIMITS = Limits(50000, 2000, 3000, 100, 5)


class Market:
    depth = 25
    age = 0
    prices = None

    def instruments(self, exchange):
        return [dict(name="NIFTY", expiry=NOW.date(), strike=k, instrument_type=side,
                     lot_size=25, tradingsymbol=side+str(k))
                for side in ("CE","PE") for k in (900,950,1000,1050,1100)]

    def fetch_historical_bars(self, *args):
        return Mock(to_dict=lambda _: [dict(timestamp=NOW-timedelta(minutes=i), open=1000,
                         high=1001, low=999, close=1000) for i in range(45,0,-1)])

    def quotes(self, symbols):
        def quote(s):
            if s.startswith("NSE"):
                return dict(timestamp=NOW, last_price=1000, ohlc=dict(close=1000))
            price = (self.prices or {}).get(s, 10 if s.endswith(("1100","900")) else 20)
            return dict(timestamp=NOW-timedelta(seconds=self.age), oi=100, volume=50,
                        depth=dict(buy=[dict(price=price,quantity=self.depth)],
                                   sell=[dict(price=price+.1,quantity=self.depth)]))
        return {s:quote(s) for s in symbols}


class Kite:
    timeout = False
    funds = 50000
    account = "ABC"

    def __init__(self):
        self.rows, self.fills, self.net = [], [], Counter()

    def profile(self):
        return dict(user_id=self.account)

    def margins(self):
        return dict(equity=dict(enabled=True,available=dict(cash=self.funds)))

    def basket_order_margins(self, params, consider_positions):
        return {"initial":{"total":15000},"final":{"total":12000}}

    def orders(self):
        return self.rows

    def trades(self):
        return self.fills

    def positions(self):
        return dict(net=[dict(tradingsymbol=k, quantity=v, exchange="NFO", product="MIS")
                         for k,v in self.net.items()])

    def place_order(self, **kw):
        oid = str(len(self.rows)+1)
        self.rows.append(dict(kw,order_id=oid,status="OPEN",filled_quantity=0))
        if self.timeout:
            raise TimeoutError
        return oid

    def fill(self, qty=25, status="COMPLETE"):
        row = self.rows[-1]
        row.update(status=status, filled_quantity=qty)
        if qty:
            self.fills.append(dict(row,trade_id="T"+row["order_id"],quantity=qty,
                                   average_price=row["price"]))
            self.net[row["tradingsymbol"]] += qty if row["transaction_type"]=="BUY" else -qty


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"ledger"
        env = patch.dict(os.environ, dict(OFFLINE_SANDBOX="0", ENABLE_AGENT_SPREAD_ENTRY="1",
                                          NSE_SESSION_FILE="config/nse_sessions.json"))
        env.start()
        self.addCleanup(env.stop)
        # Selection currently takes its own wall clock.
        clock = patch("strategy.spread_selection.datetime", now=lambda _:NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.k, self.m = Kite(), Market()
        self.start()
        self.addCleanup(lambda:self.j.close())

    def start(self):
        self.j = Journal(self.path,"ABC")
        self.e = Engine(self.j, self.k, self.m, LIMITS, DAY, True, lambda:NOW)
        self.e.heartbeat = time.monotonic()

    def spread(self):
        self.e.tick()
        self.assertEqual(self.e.s["proposal"]["candidate"], "CREDIT_SPREAD")
        self.assertEqual(len(self.k.rows),1,self.e.s)
        self.e.tick()
        self.assertEqual(len(self.k.rows),1)
        self.k.fill()
        self.e.tick()
        self.assertEqual(len(self.k.rows),2,self.e.s)
        self.k.fill()
        self.e.tick()
        self.assertFalse(self.e.s["halt"],self.e.s)

    def close_group(self):
        self.e.tick()
        self.assertEqual(len(self.k.rows),3,self.e.s)
        self.k.fill()
        self.e.tick()
        self.k.fill()
        self.e.tick()
        self.assertIsNone(self.e.active())
        self.assertEqual([r["transaction_type"] for r in self.k.rows],["BUY","SELL","BUY","SELL"])
        self.assertEqual([r["tradingsymbol"] for r in self.k.rows],
                         ["CE1100","CE1050","CE1050","CE1100"])
        self.assertFalse(any(self.k.net.values()))
        self.assertEqual(len({r["tag"] for r in self.k.rows}),4)

    def test_target(self):
        self.spread()
        self.m.prices={"NFO:CE1050":13}
        self.close_group()
        g=self.j.read()["groups"][0]
        self.assertEqual(g["exit"],"Target")
        self.assertAlmostEqual(g["gross"],170)
        self.assertAlmostEqual(g["reserved_net"],70)

    def test_stop(self):
        self.spread()
        self.m.prices={"NFO:CE1050":31}
        self.close_group()
        self.assertEqual(self.j.read()["groups"][0]["exit"],"Stop loss")

    def test_kill(self):
        self.spread()
        self.e.control("kill")
        self.close_group()
        self.assertEqual(self.j.read()["halt"],"Operator kill")

    def test_dashboard(self):
        self.spread()
        app=dashboard(self.e,"a"*32)
        def call(path,method="GET",token="a"*32,group=""):
            status=[]
            response=app(dict(PATH_INFO=path,REQUEST_METHOD=method,HTTP_GROUP=group,
                              HTTP_AUTHORIZATION="Bearer "+token),lambda s,h:status.append(s))
            return int(status[0][:3]),json.loads(response[0])
        self.assertEqual(call("/kill","POST","wrong")[0],401)
        self.assertEqual(call("/exit","POST")[0],409)
        g=call("/state")[1]["groups"][0]
        self.assertEqual(call("/exit","POST",group=g["id"])[0],202)
        self.close_group()
        self.assertTrue(call("/state")[1]["groups"][0]["closed"])

    def test_partial_hedge(self):
        self.e.tick()
        self.k.fill(10,"CANCELLED")
        self.e.tick()
        self.assertEqual(self.k.rows[-1]["quantity"],10)
        self.assertEqual(self.k.rows[-1]["tradingsymbol"],"CE1100")
        self.assertTrue(self.e.s["halt"])

    def test_partial_exit_never_drops_hedge(self):
        self.spread()
        self.e.control("kill")
        self.e.tick()
        self.k.fill(10,"CANCELLED")
        self.e.tick()
        self.e.tick()
        self.assertEqual(len(self.k.rows),3)
        self.assertEqual(self.k.net["CE1100"],25)

    def test_timeout_restart(self):
        self.k.timeout=True
        self.e.tick()
        self.assertEqual(self.j.read()["groups"][0]["orders"][0]["status"],"UNKNOWN")
        self.k.timeout=False
        self.j.close()
        self.start()
        self.e.tick()
        self.assertEqual(len(self.k.rows),1)
        self.k.fill()
        self.e.tick()
        self.assertEqual(self.k.rows[-1]["tradingsymbol"],"CE1100")
        self.assertEqual(self.k.rows[-1]["transaction_type"],"SELL")

    def test_missing_order(self):
        self.e.tick()
        self.k.rows.clear()
        self.e.tick()
        self.e.tick()
        self.assertTrue(self.e.s["halt"])
        self.assertFalse(self.k.rows)

    def test_position_discrepancy(self):
        self.e.tick()
        self.k.fill()
        self.k.net.clear()
        self.e.tick()
        self.assertTrue(self.e.s["halt"])
        self.assertEqual(len(self.k.rows),1)

    def test_rejection(self):
        self.e.tick()
        self.k.fill(0,"REJECTED")
        self.e.tick()
        self.assertIsNone(self.e.active())
        self.assertTrue(self.e.s["halt"])

    def test_gates(self):
        for obj,key,value in [(self.k,"account","BAD"),(self.k,"funds",100),
                              (self.m,"depth",1),(self.m,"age",10),(self.e,"day",None),
                              (self.e,"limits",Limits(50000,500,1000,100,5))]:
            with self.subTest(key=key),patch.object(obj,key,value):
                self.e.s["halt"]=""
                self.e.last_scan=None
                self.e.tick()
                self.assertFalse(self.k.rows)

    def test_exclusive(self):
        with self.assertRaises(BlockingIOError):
            Journal(self.path,"ABC")

    def test_approval(self):
        env=dict(TRADE_MODE="zerodha")
        self.assertEqual(authorization(env,"ABC",DAY),(None,False))
        env.update(LIVE_MODE="agent",LIVE_APPROVAL="REAL-agent-ABC-"+DAY)
        self.assertEqual(authorization(env,"ABC",DAY),(DAY,True))
        with self.assertRaises(Blocked):
            authorization(env,"OTHER",DAY)
        with self.assertRaises(Blocked):
            authorization(env,"ABC","2026-12-25")

    def test_preflight(self):
        from production.service import preflight
        with self.assertRaises(Blocked):
            preflight(self.j, NOW)
        self.e.day = None
        self.e.auto = False
        self.e.tick()
        preflight(self.j, NOW)
        self.assertFalse(self.k.rows)
        with self.assertRaises(Blocked):
            preflight(self.j, NOW+timedelta(minutes=11))

    def test_directional(self):
        d = dict(candidate="BUY_CALL", timestamp=NOW.isoformat(), expiry=DAY,
                 contract="NFO:CE1050")
        with patch("production.engine.observe",return_value=d):
            self.e.tick()
            self.k.fill()
            self.m.prices={"NFO:CE1050":12}
            self.e.tick()
            self.assertEqual(self.e.active()["exit"],"Stop loss")
            self.k.fill()
            self.e.tick()
            self.e.last_scan=None
            self.e.tick()
            self.assertEqual(len(self.k.rows),2)
            self.assertIsNone(self.e.active())

    def test_partial_short(self):
        self.e.tick()
        self.k.fill()
        self.e.tick()
        self.k.fill(10,"CANCELLED")
        self.e.tick()
        self.assertEqual(self.k.rows[-1]["quantity"],10)
        self.assertEqual(self.k.rows[-1]["transaction_type"],"BUY")
        self.k.fill(10)
        self.e.tick()
        self.assertEqual(self.k.rows[-1]["quantity"],25)
        self.assertEqual(self.k.rows[-1]["tradingsymbol"],"CE1100")

    def test_kill_during_margin_check(self):
        original=self.k.basket_order_margins
        def kill(*args,**kwargs):
            self.e.control("kill")
            return original(*args,**kwargs)
        self.k.basket_order_margins=kill
        self.e.tick()
        self.assertFalse(self.k.rows)
        self.assertEqual(self.j.read()["halt"],"Operator kill")

    def test_foreign_order(self):
        self.k.rows.append(dict(order_id="external",tag="foreign"))
        self.e.tick()
        self.assertTrue(self.e.s["halt"])
        self.assertEqual(len(self.k.rows),1)

    def test_no_spread_without_opt_in(self):
        with patch.dict(os.environ,ENABLE_AGENT_SPREAD_ENTRY="0"):
            self.e.tick()
            self.assertEqual(self.e.s["proposal"]["candidate"],"NO_TRADE")
            self.assertFalse(self.k.rows)

    def test_day_stop_and_attempts(self):
        for n,loss in [(1,-3000),(3,0)]:
            self.e.s.update(groups=[dict(closed="closed",day=DAY,bucket=str(i),orders=[],
                                       reserved_net=loss) for i in range(n)],halt="")
            self.e.last_scan=None
            self.e.tick()
            self.assertFalse(self.k.rows)
            self.assertEqual(self.e.s["attempts"],n)

    def test_end_of_session(self):
        self.spread()
        end=NOW.replace(hour=15,minute=15)
        self.e.clock=lambda:end
        self.m.age=-(end-NOW).total_seconds()
        self.close_group()
        self.assertEqual(self.j.read()["groups"][0]["exit"],"Session or risk stop")

    def test_malformed_fills(self):
        self.e.tick()
        self.k.fill()
        self.k.fills *= 2
        self.e.tick()
        self.assertTrue(self.e.s["halt"])
        self.assertEqual(len(self.k.rows),1)

    def test_reset(self):
        from production.service import reset_flat
        self.e.control("kill")
        self.k.net["OTHER"]=1
        with self.assertRaises(Blocked):
            reset_flat(self.j,self.k,DAY,"RESET-ABC-"+DAY)
        self.k.net.clear()
        reset_flat(self.j,self.k,DAY,"RESET-ABC-"+DAY)
        self.assertFalse(self.j.read()["halt"])
        self.assertIsNone(self.j.read()["preflight"])
