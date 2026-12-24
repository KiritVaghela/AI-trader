from datetime import datetime
from unittest.mock import Mock
from data.kite_adapter import KiteMarketDataAdapter,IST
from strategy.agent_stream import QuoteCache
import pytest

def test_adapter_reconnect(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    monkeypatch.setenv("KITE_API_KEY","synthetic")
    monkeypatch.setenv("KITE_ACCESS_TOKEN","synthetic")
    ticker=Mock()
    ticker.MODE_FULL="full"
    ticker.connect.side_effect=lambda **kw:ticker.on_connect(ticker,None)
    monkeypatch.setattr("kiteconnect.KiteTicker",lambda *args:ticker)
    adapter=KiteMarketDataAdapter(client=Mock())
    monkeypatch.setattr(adapter,"resolve_token",lambda symbol,now:123)
    cache=QuoteCache()
    generation=cache.reset()
    def reset():
        nonlocal generation
        generation=cache.reset()
    adapter.stream(["NFO:A"],lambda tick:cache.put(generation,tick),on_reset=reset)
    def tick():
        ticker.on_ticks(ticker,[dict(instrument_token=123,last_price=20,exchange_timestamp=datetime.now(IST),volume_traded=10)])
    tick()
    assert cache.read(["NFO:A"],datetime.now(IST))
    ticker.on_close(ticker,1006,"synthetic disconnect")
    assert not adapter.is_ws_connected
    with pytest.raises(LookupError):
        cache.read(["NFO:A"],datetime.now(IST))
    ticker.on_connect(ticker,None)
    assert adapter.is_ws_connected
    with pytest.raises(LookupError):
        cache.read(["NFO:A"],datetime.now(IST))
    tick()
    assert cache.read(["NFO:A"],datetime.now(IST))
    assert ticker.subscribe.call_count==2
    adapter.disconnect()
    assert not adapter.is_ws_connected
