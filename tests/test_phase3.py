"""Phase 3: plan reading, builder suggestions, user-only hambe.yaml, module builds. No cloud calls."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-p3-")
# setdefault: when run together with test_phase2, share its temp state (modules read these at import).
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "p3-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"  # Laya off: rules only, deterministic  # Laya off: rules only, deterministic
sys.path.insert(0, str(HAMBE / "delegate"))

import builder  # noqa: E402
import plan  # noqa: E402
import policy  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
from common import write_grant, revoke_grant  # noqa: E402

PLAN = """# Plan: toy
## Ground rules
Stdlib only.
## Module 1: slugify (`textkit/slug/`)
A function slugify(text) in textkit/slug/slug.py.
## Module 2: GNOME tray indicator (`tray/`)
A GNOME Shell 46 extension.
## Module 3: Credential store (`vault/`)
Keeps the API key and passwords.
## Done when
- `python3 -m unittest discover -s textkit/slug` passes.
```
python3 -c "import textkit"
```
"""


def hook(mode, payload):
    p = subprocess.run([sys.executable, str(HAMBE / "hooks" / "assign_capture.py"), mode],
                       input=json.dumps(payload), capture_output=True, text=True, env=os.environ)
    return p.returncode, p.stdout, p.stderr


def make_repo():
    d = Path(tempfile.mkdtemp(prefix="toy-", dir=TMP))
    (d / "plan.md").write_text(PLAN)
    for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(d), *c], check=True)
    return d


def analyze(d):
    text, err = server.tool_implement_analyze({"plan_path": "plan.md", "project_dir": str(d)})
    assert not err
    return json.loads(text)


class TestPlan(unittest.TestCase):
    def test_modules_and_paths(self):
        mods = plan.parse_modules(PLAN)
        self.assertEqual([m["id"] for m in mods], ["slugify", "gnome_tray", "credential"])
        self.assertEqual([m["path"] for m in mods], ["textkit/slug/", "tray/", "vault/"])

    def test_phase5_plan(self):
        mods = plan.parse_modules((HAMBE / "docs" / "phase5-usage-widget.md").read_text())
        self.assertEqual(len(mods), 4)
        self.assertEqual(mods[0]["path"], "usage/usaged.py")

    def test_interfaces_shared_internals_hidden(self):
        t = (HAMBE / "docs" / "phase5-usage-widget.md").read_text()
        x = builder._shared_plan_text(t, "gnome_shell")
        self.assertIn("Output schema", x)          # the collector's usage.json schema is an interface
        self.assertNotIn("1b. Claude Pro", x)      # the collector's internals stay hidden

    def test_checks(self):
        c = plan.parse_checks(PLAN)
        self.assertIn("python3 -m unittest discover -s textkit/slug", c["commands"])
        self.assertIn('python3 -c "import textkit"', c["commands"])


class TestPolicy(unittest.TestCase):
    def test_rules(self):
        mods = {m["id"]: m for m in plan.parse_modules(PLAN)}
        self.assertEqual(policy.suggest(mods["credential"])["builder"], "local")   # confidential
        self.assertEqual(policy.suggest(mods["gnome_tray"])["builder"], "claude")  # platform
        self.assertEqual(policy.suggest(mods["slugify"])["builder"], "local")

    def test_quota_aware(self):
        m = {"name": "GNOME extension", "summary": "", "path": "x/"}
        s = policy.suggest(m, usage={"claude": {"5h": {"used": 0.95}}})
        self.assertNotEqual(s["builder"], "claude")
        self.assertIn("near its usage limit", s["reason"])


class TestAssign(unittest.TestCase):
    def setUp(self):
        self.d = make_repo()
        self.res = analyze(self.d)
        self.qs = [q for b in self.res["ask_user_question_batches"] for q in b]

    def test_questions_ready(self):
        self.assertEqual(len(self.qs), 3)
        self.assertTrue(self.qs[0]["options"][0]["label"].endswith("(Recommended)"))

    def test_post_hook_writes_user_choices(self):
        answers = {self.qs[0]["question"]: "Claude", self.qs[1]["question"]: "agy gemini-4-carbon-high",
                   self.qs[2]["question"]: "Local (Qwen) (Recommended)"}
        rc, out, _ = hook("post", {"tool_name": "AskUserQuestion", "tool_input": {"questions": self.qs},
                                   "tool_response": {"questions": self.qs, "answers": answers}})
        self.assertEqual(rc, 0)
        self.assertIn("Saved your builder choices", out)
        y = project.load(self.d)
        self.assertEqual(y["approved_by"], "user")
        self.assertEqual(y["modules"]["slugify"]["builder"], "claude")
        self.assertEqual(y["modules"]["gnome_tray"]["model"], "gemini-4-carbon-high")
        self.assertEqual(y["modules"]["credential"]["builder"], "local")

    def test_prefilled_answers_blocked(self):
        rc, _, err = hook("pre", {"tool_input": {"questions": self.qs, "answers": {self.qs[0]["question"]: "Claude"}}})
        self.assertEqual(rc, 2)
        self.assertIn("pre-fill", err)

    def test_assign_command(self):
        hook("prompt", {"prompt": "/assign slugify=agy rest=local"})
        y = project.load(self.d)
        self.assertEqual(y["modules"]["slugify"]["builder"], "agy")
        self.assertEqual(y["modules"]["credential"]["builder"], "local")

    def test_assign_accept_and_unknown_module(self):
        _, out, _ = hook("prompt", {"prompt": "/assign accept"})
        self.assertEqual(project.load(self.d)["modules"]["credential"]["builder"], "local")
        _, out, _ = hook("prompt", {"prompt": "/assign bogus=claude"})
        self.assertIn("bogus", out)

    def test_model_tools_cannot_write_yaml(self):
        settings = (HAMBE / "bin" / "hambe").read_text()
        self.assertIn('"Edit(**/hambe.yaml)"', settings)


class TestBuild(unittest.TestCase):
    def setUp(self):
        revoke_grant()
        self.d = make_repo()
        self.qs = [q for b in analyze(self.d)["ask_user_question_batches"] for q in b]
        hook("prompt", {"prompt": "/assign slugify=claude haiku rest=local"})

    def test_local_to_cloud_needs_delulu(self):
        with self.assertRaises(builder.BuildError):
            builder.resolve(self.d, "gnome_tray", "claude")
        write_grant("/delulu test")
        try:
            self.assertEqual(builder.resolve(self.d, "gnome_tray", "claude")[0], "claude")
        finally:
            revoke_grant()

    def test_cloud_to_local_always_allowed(self):
        self.assertEqual(builder.resolve(self.d, "slugify", "local")[0], "local")

    def test_assigned_cloud_is_standing_grant(self):
        b, model, _e, reason = builder.resolve(self.d, "slugify")
        self.assertEqual((b, model), ("claude", "haiku"))
        self.assertIn("standing grant", reason)

    def test_scope(self):
        self.assertTrue(builder.in_scope("textkit/slug/slug.py", "textkit/slug/"))
        for bad in ("textkit/other.py", "../x", "/etc/passwd", "textkit/slug/../../x"):
            self.assertFalse(builder.in_scope(bad, "textkit/slug/"), bad)

    def test_cloud_build_mocked(self):
        sent = {}

        def fake(prompt, **kw):
            sent["prompt"], sent["kw"] = prompt, kw
            out = {"files": [{"path": "textkit/slug/slug.py", "content": "def slugify(t):\n    return t\n"},
                             {"path": "other/evil.py", "content": "x"}], "notes": "done"}
            return {"ok": True, "text": json.dumps(out), "error": "", "quota_hit": False, "usage": {}, "latency_s": 1}

        orig = server.runners.run_claude
        server.runners.run_claude = fake
        try:
            text, err = server.tool_build_module({"module": "slugify", "project_dir": str(self.d)})
        finally:
            server.runners.run_claude = orig
        self.assertFalse(err, text)
        self.assertEqual(sent["kw"]["model"], "haiku")
        self.assertNotIn("GNOME Shell 46 extension", sent["prompt"])   # other modules hidden
        self.assertIn("REJECTED", text)
        wt = self.d.parent / ".hambe-worktrees" / f"{self.d.name}-slugify"
        self.assertTrue((wt / "textkit/slug/slug.py").exists())
        self.assertFalse((wt / "other/evil.py").exists())
        self.assertFalse((self.d / "textkit").exists())               # main checkout untouched
        self.assertEqual(sent["kw"]["json_schema"], builder.FILES_SCHEMA)
        self.assertEqual(os.listdir(sent["kw"]["cwd"]), [])            # empty dir, no files to read

    def test_scanner_blocks_build(self):
        (self.d / "textkit/slug").mkdir(parents=True)
        (self.d / "textkit/slug/conf.py").write_text("DB_PASSWORD='hunter2hunter2'\n")
        subprocess.run(["git", "-C", str(self.d), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.d), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "c"], check=True)
        with self.assertRaises(server.Refused) as cm:
            server.tool_build_module({"module": "slugify", "project_dir": str(self.d)})
        self.assertIn("scanner", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
