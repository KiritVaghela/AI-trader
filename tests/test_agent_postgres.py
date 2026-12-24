"""Use only a disposable PostgreSQL database via AGENT_TEST_DATABASE_URL."""
import os
import uuid
import pytest
from sqlalchemy import create_engine,text
from database.agent_audit import AgentAudit
from database.spread_state import SpreadLedger

@pytest.fixture
def engine():
    url=os.getenv("AGENT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL URL required")
    root=create_engine(url)
    schema="agent_test_"+uuid.uuid4().hex
    with root.begin() as c:
        c.execute(text("CREATE SCHEMA "+schema))
    scoped=create_engine(url,connect_args={"options":"-csearch_path="+schema})
    try:
        yield scoped
    finally:
        scoped.dispose()
        with root.begin() as c:
            c.execute(text("DROP SCHEMA "+schema+" CASCADE"))
        root.dispose()

def test_audit_restart_multiple_underlyings(engine):
    audit=AgentAudit(engine)
    audit.initialize()
    ids=[audit.append({"event":"observation","report":{"underlying":name}}) for name in ("NIFTY","BANKNIFTY")]
    rows=AgentAudit(engine).recent()
    assert [r["id"] for r in rows]==ids[::-1]
    assert [r["payload"]["report"]["underlying"] for r in rows]==["BANKNIFTY","NIFTY"]

def test_empty_spread_recovery(engine):
    SpreadLedger(engine).initialize()
    assert SpreadLedger(engine).recover()==[]
