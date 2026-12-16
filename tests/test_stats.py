"""Phase 6: learning from history (synthetic histories; no models)."""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-stats-")
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "stats-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"
sys.path.insert(0, str(HAMBE / "delegate"))

import policy  # noqa: E402
import stats  # noqa: E402


def row(builder, ok, topics=("gnome",)):
    return {"project": "p", "module": "m", "builder": builder, "model": None, "topics": list(topics), "ok": ok,
            "source": "test"}


GNOME = {"name": "GNOME tray indicator", "summary": "", "path": "tray/"}
LOGIC = {"name": "slugify", "summary": "string helper", "path": "textkit/"}


class TestLearnedChoice(unittest.TestCase):
    def test_few_samples_only_shown(self):
        b, note = stats.learned_choice(["gnome"], "claude", rows=[row("local", True), row("claude", False)])
        self.assertIsNone(b)
        self.assertIn("rules decide", note)

    def test_clear_history_overrides_rule(self):
        rows = [row("local", True)] * 4 + [row("claude", False)] * 3
        s = policy.suggest(GNOME, history_rows=rows)          # rule says claude for GNOME
        self.assertEqual(s["builder"], "local")
        self.assertIn("learned from history", s["reason"])

    def test_close_results_keep_rule(self):
        rows = [row("local", True)] * 3 + [row("local", False)] + [row("claude", True)] * 2 + [row("claude", False)]
        self.assertEqual(policy.suggest(GNOME, history_rows=rows)["builder"], "claude")

    def test_each_build_counts_once(self):
        rows = [row("local", False, ("gnome", "shell", "systemd"))]
        _b, note = stats.learned_choice(["gnome", "shell", "systemd"], "claude", rows=rows)
        self.assertIn("local 0/1", note)

    def test_confidential_never_overridden(self):
        rows = [row("claude", True, ("python",))] * 5 + [row("local", False, ("python",))] * 5
        m = {"name": "Credential store", "summary": "keeps the API key", "path": "vault.py"}
        self.assertEqual(policy.suggest(m, history_rows=rows)["builder"], "local")


class TestOutcomesFromHistory(unittest.TestCase):
    def test_check_and_verdict_scoring(self):
        import memory
        proj = Path(tempfile.mkdtemp(dir=TMP)) / "toy"
        proj.mkdir()
        memory.record(proj, "build", module="ext", builder="local", ok=None, topics=["gnome"])
        memory.record(proj, "check", module="ext", kind="gnome_extension", ok=False)
        memory.record(proj, "build", module="ext", builder="claude", ok=None, topics=["gnome"])
        memory.record(proj, "check", module="ext", kind="gnome_extension", ok=True)
        memory.record(proj, "verdict", module="ext", ok=False, why="looks wrong on screen")  # user overrides
        rows = [r for r in stats.build_outcomes() if r["project"].startswith("toy-")]
        self.assertEqual([(r["builder"], r["ok"], r["source"]) for r in rows],
                         [("local", False, "gnome_extension check"), ("claude", False, "your verdict")])


class TestModels(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp(dir=TMP)) / "u.db"
        stats.USAGE_DB = self.db
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE calls (provider, model, kind, ok, latency_s, tokens_in, tokens_cache_read, "
                    "tokens_cache_write, tokens_out, ts)")
        data = [("agy", "slow-bad", "web_search", 0, 30)] * 3 + [("agy", "slow-bad", "web_search", 1, 30)] + \
               [("agy", "fast-good", "web_search", 1, 10)] * 3 + [("agy", "ok-default", "delegate", 1, 5)] * 3
        con.executemany("INSERT INTO calls VALUES (?,?,?,?,?,100,0,0,10,?)", [d + (time.time(),) for d in data])
        con.commit()
        con.close()

    def test_unreliable_default_switches(self):
        m, note = stats.best_model("agy", "web_search", "slow-bad")
        self.assertEqual(m, "fast-good")
        self.assertIn("switched", note)

    def test_reliable_default_kept(self):
        self.assertEqual(stats.best_model("agy", "delegate", "ok-default")[0], "ok-default")

    def test_report_text(self):
        self.assertIn("fast-good", stats.report())


if __name__ == "__main__":
    unittest.main()
