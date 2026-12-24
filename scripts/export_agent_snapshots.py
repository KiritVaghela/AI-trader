"""Run inside connected backend: python -m scripts.export_agent_snapshots > snapshots.jsonl."""
import json
from sqlalchemy import text
from database.db import get_engine

def main():
    with get_engine().connect() as conn:
        rows=conn.execution_options(stream_results=True).execute(text(
            "SELECT id, payload FROM agent_audit WHERE payload->>'event'='observation' ORDER BY id"))
        for row in rows:
            print(json.dumps({"id":row.id,"report":row.payload["report"]},allow_nan=False))

if __name__=="__main__":
    main()
