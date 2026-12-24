"""Replay recorded agent reports in chronological order, without simulated fills."""
from strategy.agent_pipeline import run_cycle

def replay(frames):
    previous=None
    for underlying,now,reports in frames:
        if now.tzinfo is None or (previous is not None and now<=previous):
            raise ValueError("Replay timestamps must be aware and strictly increasing")
        previous=now
        if any(r.timestamp.tzinfo is None or r.timestamp>now for r in reports):
            raise ValueError("Future or ambiguous evidence")
        yield run_cycle(underlying,reports,now)
