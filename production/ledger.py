"""Single-host append-only journal. Each commit precedes its external side effect."""
import fcntl
import json
import sqlite3
from threading import RLock


class Journal:
    def __init__(self, path, account):
        if not account or not account.strip():
            raise ValueError("Account required")
        self.lock = RLock()
        self.owner = open(str(path) + ".lock", "a")
        try:
            fcntl.flock(self.owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.owner.close()
            raise
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS events(
            seq INTEGER PRIMARY KEY, stamp TEXT DEFAULT CURRENT_TIMESTAMP,
            kind TEXT NOT NULL, payload TEXT NOT NULL)""")
        row = self.db.execute("SELECT payload FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        self.state = json.loads(row[0]) if row else dict(
            account=account, halt="", groups=[], proposal=None, checked=None)
        if self.state["account"] != account:
            self.close()
            raise ValueError("Ledger account mismatch")
        self.save("restart")

    def save(self, kind):
        with self.lock, self.db:
            payload = json.dumps(self.state, allow_nan=False)
            self.db.execute("INSERT INTO events(kind,payload) VALUES(?,?)", (kind, payload))

    def read(self):
        with self.lock:
            row = self.db.execute("SELECT stamp,kind,payload FROM events ORDER BY seq DESC LIMIT 1").fetchone()
            return dict(json.loads(row[2]), event=row[1], event_utc=row[0])

    def close(self):
        self.db.close()
        self.owner.close()
