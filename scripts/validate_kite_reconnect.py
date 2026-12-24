"""Run inside connected backend during market hours; never submits orders."""
import os
import time
from datetime import datetime
from broker.session_calendar import market_open
from data.kite_adapter import KiteMarketDataAdapter,IST
from strategy.agent_stream import QuoteCache

def main():
    if os.getenv("TRADE_MODE")!="paper" or os.getenv("CONNECTED_PAPER_ONLY")!="1" or os.getenv("OFFLINE_SANDBOX")=="1":
        raise SystemExit("Connected paper deployment required")
    if any(os.getenv(k)!="0" for k in ("ENABLE_CONNECTED_PAPER_ENTRY","ENABLE_AGENT_PAPER_ENTRY","ENABLE_AGENT_SPREAD_ENTRY")):
        raise SystemExit("Disable all entry flags before probe")
    if not market_open(datetime.now(IST)):
        raise SystemExit("Run during configured market session")
    cache=QuoteCache()
    symbol="NSE:NIFTY 50"
    generation=cache.reset()
    def reset():
        nonlocal generation
        generation=cache.reset()
    def wait():
        for _ in range(30):
            try:
                cache.read([symbol],datetime.now(IST))
                return
            except LookupError:
                time.sleep(1)
        raise RuntimeError("No fresh tick within 30 seconds")
    adapter=KiteMarketDataAdapter()
    try:
        adapter.stream([symbol],lambda tick:cache.put(generation,tick),on_reset=reset)
        wait()
        print("PASS: initial fresh Kite tick")
        adapter.disconnect()
        reset()
        assert not adapter.is_ws_connected
        try:
            cache.read([symbol],datetime.now(IST))
        except LookupError:
            print("PASS: disconnected cache empty")
        else:
            raise AssertionError("Stale cache survived")
        adapter.stream([symbol],lambda tick:cache.put(generation,tick),on_reset=reset)
        wait()
        print("PASS: new subscription receives fresh Kite tick")
    finally:
        adapter.disconnect()

if __name__=="__main__":
    main()
