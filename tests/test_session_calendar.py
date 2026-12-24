import json
from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from broker.session_calendar import entry_open, market_open, exit_due

@pytest.mark.parametrize("day,hour,minute,entry,market,due", [
    (23,9,14,False,False,False),
    (23,9,15,True,True,False),
    (23,15,15,False,True,True),
    (23,15,30,False,False,True),
    (24,11,0,False,False,False),
    (26,11,0,True,True,False),
])
def test_session_boundaries(tmp_path, monkeypatch, day,hour,minute,entry,market,due):
    row = {"open":"09:15","entry_cutoff":"15:15","close":"15:30"}
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"sessions":{"2026-12-23":row,"2026-12-26":row}}))
    monkeypatch.setenv("NSE_SESSION_FILE", str(path))
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    now = datetime(2026,12,day,hour,minute,tzinfo=ZoneInfo("Asia/Kolkata"))
    assert entry_open(now) == entry
    assert market_open(now) == market
    assert exit_due(now) == due

def test_missing_calendar(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    monkeypatch.setenv("NSE_SESSION_FILE",str(tmp_path / "missing.json"))
    assert not entry_open(datetime(2026,12,23,11,tzinfo=ZoneInfo("Asia/Kolkata")))
