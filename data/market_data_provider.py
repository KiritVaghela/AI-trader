"""Read-only market data contract; execution adapters are deliberately separate."""
import os
from datetime import datetime
from typing import Protocol
import pandas as pd


class MarketDataProvider(Protocol):
    def authenticate(self) -> bool: ...
    def fetch_historical_bars(self, symbol: str, start: datetime,
                              end: datetime, interval: str = "1min") -> pd.DataFrame: ...


def create_market_data_provider(name: str | None = None) -> MarketDataProvider:
    if os.getenv("OFFLINE_SANDBOX") == "1":
        raise RuntimeError("External market data disabled in offline sandbox")
    provider = (name if name is not None else
                os.getenv("MARKET_DATA_PROVIDER", "truedata")).strip().lower()
    if provider == "truedata":
        from data.truedata_adapter import TrueDataAdapter
        return TrueDataAdapter()
    if provider == "kite":
        from data.kite_adapter import KiteMarketDataAdapter
        return KiteMarketDataAdapter()
    raise ValueError("Unsupported market data provider")
