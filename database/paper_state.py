"""Durable connected-paper snapshot; optimistic revision prevents lost updates."""
import json
from sqlalchemy import text


class PaperStateStore:
    def __init__(self, engine=None):
        if engine is None:
            from database.db import get_engine
            engine = get_engine()
        self.engine = engine

    def initialize(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS connected_paper_state (
                    state_id TEXT PRIMARY KEY,
                    revision BIGINT NOT NULL,
                    payload JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
            """))

    def load(self):
        with self.engine.connect() as conn:
            row = conn.execute(text("""
                SELECT revision, payload FROM connected_paper_state
                WHERE state_id = 'kite-paper'
            """)).mappings().first()
        return (row["revision"], row["payload"]) if row else (0, None)

    def save(self, revision, payload):
        encoded = json.dumps(payload, allow_nan=False)
        with self.engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(711011)"))
            exists = conn.execute(text("SELECT to_regclass('experimental_paper_spreads')")).scalar_one()
            if exists is not None:
                count = conn.execute(text("SELECT count(*) FROM experimental_paper_spreads WHERE status='OPEN'")).scalar_one()
                if count:
                    raise RuntimeError("Experimental spread exposure blocks connected portfolio writes")
            if revision == 0:
                result = conn.execute(text("""
                    INSERT INTO connected_paper_state(state_id, revision, payload)
                    VALUES ('kite-paper', 1, CAST(:payload AS JSONB))
                    ON CONFLICT (state_id) DO NOTHING
                """), {"payload": encoded})
            else:
                result = conn.execute(text("""
                    UPDATE connected_paper_state
                    SET revision = revision + 1, payload = CAST(:payload AS JSONB),
                        updated_at = now()
                    WHERE state_id = 'kite-paper' AND revision = :revision
                """), {"payload": encoded, "revision": revision})
            if result.rowcount != 1:
                raise RuntimeError("Paper state revision conflict")
        return revision + 1
