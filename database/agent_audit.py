import json
from sqlalchemy import text

class AgentAudit:
    def __init__(self,engine=None):
        if engine is None:
            from database.db import get_engine
            engine=get_engine()
        self.engine=engine

    def initialize(self):
        with self.engine.begin() as c:
            c.execute(text("""CREATE TABLE IF NOT EXISTS agent_audit (
                id BIGSERIAL PRIMARY KEY, recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                payload JSONB NOT NULL)"""))

    def append(self,payload):
        encoded=json.dumps(payload,allow_nan=False)
        with self.engine.begin() as c:
            return c.execute(text("INSERT INTO agent_audit(payload) VALUES(CAST(:payload AS JSONB)) RETURNING id"),{"payload":encoded}).scalar_one()

    def recent(self,limit=20):
        with self.engine.connect() as c:
            return [dict(id=r.id,recorded_at=r.recorded_at.isoformat(),payload=r.payload) for r in c.execute(text("SELECT id,recorded_at,payload FROM agent_audit ORDER BY id DESC LIMIT :limit"),{"limit":max(1,min(100,int(limit)))})]
