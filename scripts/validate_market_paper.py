"""Observe connected paper status; never enable entry or send commands."""
import json
import os
import time
import urllib.request
from datetime import datetime
from broker.session_calendar import market_open
from strategy.agent_coordinator import IST

def main():
    if os.getenv("TRADE_MODE")!="paper" or os.getenv("CONNECTED_PAPER_ONLY")!="1":
        raise SystemExit("Connected paper deployment required")
    if not market_open(datetime.now(IST)):
        raise SystemExit("Configured market session required")
    seen=set()
    for _ in range(60):
        with urllib.request.urlopen("http://127.0.0.1:5050/api/broker/paper/status",timeout=10) as response:
            s=json.load(response)
        assert s["connected_paper"] and s["connected"] and s["persistence_ready"],"Paper deployment unavailable"
        assert s["live_execution_enabled"] is False,"Live execution must remain disabled"
        for report in s.get("agent_reports",[]):
            ts=datetime.fromisoformat(report["timestamp"])
            age=(datetime.now(IST)-ts).total_seconds()
            if not 0<=age<=90:
                continue
            key=(report["underlying"],report["timestamp"])
            if key in seen:
                continue
            seen.add(key)
            print(json.dumps({"underlying":key[0],"timestamp":key[1],"candidate":report.get("candidate"),"execution":report.get("paper_execution",{}).get("action"),"open_spreads":len(s["open_spreads"]),"open_positions":len(s["open_positions"]),"halted":s["halted"]}),flush=True)
        if not market_open(datetime.now(IST)):
            break
        time.sleep(5)
    if not seen:
        raise SystemExit("FAIL: no fresh agent reports observed")
    print("PASS: fresh agent reports and paper-only status observed; actual fill/exit acceptance requires separate evidence")

if __name__=="__main__":
    main()
