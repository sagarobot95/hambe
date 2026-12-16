"""Usage log (SQLite) and provider quota state. Stdlib only."""
import sqlite3
import time

from common import QUOTA_FILE, STATE, load_json, write_json

DB = STATE / "usage.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY, ts REAL, task_id TEXT, step TEXT, provider TEXT, model TEXT, kind TEXT,
  ok INTEGER, error TEXT, tokens_in INTEGER, tokens_out INTEGER, tokens_cache_read INTEGER,
  tokens_cache_write INTEGER, tokens_thinking INTEGER, notional_cost REAL, latency_s REAL
);
"""


def _db():
    STATE.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    return con


def log_call(**f):
    cols = ["ts", "task_id", "step", "provider", "model", "kind", "ok", "error", "tokens_in", "tokens_out",
            "tokens_cache_read", "tokens_cache_write", "tokens_thinking", "notional_cost", "latency_s"]
    f.setdefault("ts", time.time())
    with _db() as con:
        con.execute(f"INSERT INTO calls ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [f.get(c) for c in cols])


def recent(n=10):
    with _db() as con:
        rows = con.execute("SELECT ts, provider, model, kind, ok, tokens_in, tokens_out, latency_s "
                           "FROM calls ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [dict(zip(["ts", "provider", "model", "kind", "ok", "tokens_in", "tokens_out", "latency_s"], r))
            for r in rows]


# ---------- quota: a provider that hit its limit is skipped until its reset ----------

def mark_exhausted(pool, seconds=3600, reason=""):
    q = load_json(QUOTA_FILE, {})
    q[pool] = {"until": time.time() + seconds, "reason": reason[:200]}
    write_json(QUOTA_FILE, q)


def exhausted(pool):
    q = load_json(QUOTA_FILE, {}).get(pool)
    return bool(q and q.get("until", 0) > time.time())


def quota_state():
    now = time.time()
    return {k: {"exhausted_for_min": round((v["until"] - now) / 60), "reason": v.get("reason", "")}
            for k, v in load_json(QUOTA_FILE, {}).items() if v.get("until", 0) > now}
