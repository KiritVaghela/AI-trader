from datetime import datetime, date
from unittest.mock import Mock

import pytest

from data.kite_adapter import KiteMarketDataAdapter
from data.market_data_provider import create_market_data_provider


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX", "0")
    client = Mock()
    client.instruments.return_value = [
        {"name": "NIFTY", "expiry": date(2026, 12, 29),
         "strike": 25250, "instrument_type": "CE",
         "tradingsymbol": "NIFTY26DEC25250CE", "instrument_token": 123},
    ]
    return KiteMarketDataAdapter(client), client


def test_option_alias_uses_metadata(adapter):
    provider, client = adapter
    assert provider.resolve_token("NIFTY26122925250CE", datetime(2026, 12, 24)) == 123
    with pytest.raises(LookupError):
        provider.resolve_token("NIFTY26122925250PE", datetime(2026, 12, 24))
    client.instruments.assert_called_once_with("NFO")


def test_candles_normalized(adapter):
    provider, client = adapter
    candle = {"date": datetime.fromisoformat("2026-12-24T03:45:00+00:00"),
              "open": 100, "high": 102, "low": 99, "close": 101,
              "volume": 65, "oi": 130}
    client.historical_data.return_value = [candle, candle]
    frame = provider.fetch_historical_bars(
        "NFO:NIFTY26DEC25250CE", datetime(2026, 12, 24, 9, 15),
        datetime(2026, 12, 24, 9, 16))
    assert len(frame) == 1
    assert frame.iloc[0]["timestamp"] == datetime(2026, 12, 24, 9, 15)
    assert frame.iloc[0]["oi"] == 130


def test_offline_blocks_external_provider(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX", "1")
    with pytest.raises(RuntimeError):
        create_market_data_provider("kite")
    with pytest.raises(RuntimeError):
        KiteMarketDataAdapter(Mock())


def test_unknown_provider_fails_closed(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX", "0")
    with pytest.raises(ValueError):
        create_market_data_provider("unknown")


def test_continuous_history_not_fabricated(adapter):
    provider, client = adapter
    with pytest.raises(ValueError):
        provider.fetch_historical_bars(
            "NIFTY-I", datetime(2026, 12, 21), datetime(2026, 12, 24))
    client.historical_data.assert_not_called()
