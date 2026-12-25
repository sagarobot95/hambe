"""Model choice: tiers, catalog, quota, dialog options, typed answers (no model calls)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-mp-")
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "mp-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"
sys.path.insert(0, str(HAMBE / "delegate"))

import modelpick  # noqa: E402
import policy  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402


class TestPick(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(modelpick.tier_for({"tier": {"choice": "deep"}})[0], "deep")
        self.assertEqual(modelpick.tier_for(None, ["hard"])[0], "deep")
        self.assertEqual(modelpick.tier_for(None, ["small"])[0], "light")
        self.assertEqual(modelpick.tier_for({"complexity": {"score": 1.0}})[0], "balanced")

    def test_deep_claude_is_opus(self):
        self.assertEqual(modelpick.pick("claude", "deep")[0]["model"], "opus")

    def test_quota_skips_full_pool(self):
        usage = {"gemini": {"5h": {"used": 0.95}}}
        e, why = modelpick.pick("agy", "deep", usage)
        self.assertEqual(e["pool"], "agy-claude")
        self.assertIn("quota", why)

    def test_hard_module_suggests_opus(self):
        m = {"name": "EKF state estimation", "summary": "sensor fusion filter", "path": "ekf/"}
        s = policy.suggest(m)
        self.assertEqual((s["builder"], s["model"], s["tier"]), ("claude", "opus", "deep"))
        labels = [o["label"] for o in project.options_for(s)]
        self.assertEqual(labels[0], "Claude Opus (Recommended)")
        self.assertTrue(any(l.startswith("agy") for l in labels) and "Local (Qwen)" in labels)


class TestRoute(unittest.TestCase):
    """route_task: rules first, Laya only chooses among what they leave."""

    def route(self, task, laya_says, grant=True, bars=None, exhausted=(), **more):
        with mock.patch.object(server, "active_grant", return_value=grant or None), \
             mock.patch.object(server.laya, "decide", return_value=laya_says) as asked, \
             mock.patch.object(server, "_usage_bars", return_value=bars or {}), \
             mock.patch.object(server.usage, "exhausted", side_effect=lambda p: p in exhausted):
            text, err = server.tool_route_task({"task": task, **more})
        self.assertFalse(err)
        return json.loads(text), asked.called

    def test_rules_come_before_laya(self):
        deep = {"tier": {"choice": "deep"}}
        for r, asked in (self.route("prove this", deep, grant=False), self.route("the password is hunter22", deep)):
            self.assertEqual((r["who"], asked), ("local", False))
            self.assertNotIn("hunter22", json.dumps(r))

    def test_laya_chooses(self):
        self.assertEqual(self.route("rename a variable", {"tier": {"choice": "light"}})[0]["who"], "local")
        r = self.route("design a lock-free queue", {"tier": {"choice": "deep"}})[0]
        self.assertIn(r["who"], ("claude", "agy"))
        self.assertTrue(any(e["model"] == r["model"] and e["tier"] == "deep" for e in modelpick.catalog()))
        self.assertEqual(self.route("latest PX4?", None, needs_web=True)[0]["use"], "web_search")

    def test_no_laya_or_no_quota_is_local(self):
        deep = {"tier": {"choice": "deep"}}
        self.assertEqual(self.route("x", None)[0]["who"], "local")
        self.assertEqual(self.route("x", deep, exhausted=("claude", "agy-gemini", "agy-claude"))[0]["who"], "local")
        self.assertEqual(self.route("x", deep, exhausted=("agy-gemini", "agy-claude"))[0]["model"], "opus")


class TestAnswers(unittest.TestCase):
    def test_parse(self):
        for a, want in [("Claude Opus", ("claude", "opus")), ("agy · claude-opus-5-5-medium", ("agy", "claude-opus-5-5-medium")),
                        ("agy carbon", ("agy", "gemini-4-carbon-high")), ("agy hydrogen low", ("agy", "gemini-4-hydrogen-low")),
                        ("agy opus", ("agy", "claude-opus-5-5-medium")), ("Local (Qwen) (Recommended)", ("local", None))]:
            self.assertEqual(project.parse_choice(a), want, a)


if __name__ == "__main__":
    unittest.main()
