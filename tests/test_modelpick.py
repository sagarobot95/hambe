"""Model choice: tiers, catalog, quota, dialog options, typed answers (no model calls)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-mp-")
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "mp-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"
sys.path.insert(0, str(HAMBE / "delegate"))

import modelpick  # noqa: E402
import policy  # noqa: E402
import project  # noqa: E402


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


class TestAnswers(unittest.TestCase):
    def test_parse(self):
        for a, want in [("Claude Opus", ("claude", "opus")), ("agy · claude-opus-5-5-medium", ("agy", "claude-opus-5-5-medium")),
                        ("agy carbon", ("agy", "gemini-4-carbon-high")), ("agy hydrogen low", ("agy", "gemini-4-hydrogen-low")),
                        ("agy opus", ("agy", "claude-opus-5-5-medium")), ("Local (Qwen) (Recommended)", ("local", None))]:
            self.assertEqual(project.parse_choice(a), want, a)


if __name__ == "__main__":
    unittest.main()
