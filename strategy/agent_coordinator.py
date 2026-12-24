"""Phase 11 observation-only coordinator. No broker or order-manager dependency."""
from dataclasses import dataclass, asdict
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo
from broker.session_calendar import entry_open

IST = ZoneInfo("Asia/Kolkata")
REQUIRED = ("sentiment", "levels", "option_chain", "regime")

@dataclass(frozen=True)
class AgentReport:
    agent: str
    underlying: str
    timestamp: datetime
    direction: str
    confidence: float
    evidence: tuple[str, ...]

def evaluate(underlying, reports, now):
    """Consensus is an observation, never an executable signal."""
    def decision(reason, bias="UNKNOWN"):
        return {"underlying": underlying, "action": "NO_TRADE",
                "observed_bias": bias, "reason": reason, "execution_enabled": False}
    if now.tzinfo is None or not entry_open(now):
        return decision("Outside verified entry session")
    local = now.astimezone(IST)
    if (local.hour, local.minute) < (9, 45):
        return decision("Opening observation window")
    if len(reports) != len(REQUIRED) or {r.agent for r in reports} != set(REQUIRED):
        return decision("Missing or duplicate agent reports")
    for r in reports:
        if (r.underlying != underlying or r.timestamp.tzinfo is None
                or not 0 <= (now-r.timestamp).total_seconds() <= 60
                or not isfinite(r.confidence) or not 0 <= r.confidence <= 1
                or r.confidence < 0.7 or not r.evidence
                or r.direction not in ("BULLISH","BEARISH","SIDEWAYS")):
            return decision("Invalid, stale or low-confidence evidence")
    directions = {r.direction for r in reports}
    if len(directions) != 1:
        return decision("Agent disagreement")
    bias = directions.pop()
    return decision("Observation only; strategy and risk validation required", bias)
