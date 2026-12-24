from datetime import datetime
import pytest
from strategy.agent_coordinator import IST
from strategy.agent_stream import QuoteCache

def test_reconnect_invalidates_previous_generation():
    cache=QuoteCache()
    first=cache.reset()
    tick={"symbol":"NFO:A","timestamp":datetime.now(IST)}
    cache.put(first,tick)
    assert "NFO:A" in cache.read(["NFO:A"],datetime.now(IST))
    second=cache.reset()
    cache.put(first,tick)
    with pytest.raises(LookupError):
        cache.read(["NFO:A"],datetime.now(IST))
    cache.put(second,tick)
    with pytest.raises(LookupError):
        cache.read(["NFO:A","NFO:B"],datetime.now(IST))
    assert "NFO:A" in cache.read(["NFO:A"],datetime.now(IST))
