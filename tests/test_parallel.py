"""Parallel cloud builds: scheduler, plan dependencies, build_start/build_status end to end (mocked models)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-par-")
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "par-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"
sys.path.insert(0, str(HAMBE / "delegate"))

import parallel  # noqa: E402
import plan  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402


def job(mods, deps=None, fail=(), check_fail=(), quota_no=(), delay=0.2, **kw):
    live, peak, lock = [0], [0], threading.Lock()

    def build(m):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(delay)
        with lock:
            live[0] -= 1
        return m not in fail, f"built {m}"

    j = parallel.Job(mods, deps or {}, build, lambda m: (m not in check_fail, f"checked {m}"),
                     lambda m: (m not in quota_no, "quota"), **kw)
    parallel.submit(j)
    for _ in range(200):
        if j.done():
            break
        time.sleep(0.05)
    return j, peak[0]


class TestScheduler(unittest.TestCase):
    def test_parallel_cap(self):
        j, peak = job(list("abcdef"), max_parallel=3)
        self.assertEqual(peak, 3)
        self.assertTrue(all(s == "passed" for s in j.state.values()))

    def test_dependency_waits(self):
        j, _ = job(["a", "b"], {"b": {"a"}}, max_parallel=3)
        self.assertGreaterEqual(j.started["b"], j.finished["a"])

    def test_failed_dependency_skips(self):
        j, _ = job(["a", "b", "c"], {"b": {"a"}}, fail={"a"})
        self.assertEqual((j.state["a"], j.state["b"], j.state["c"]), ("failed", "skipped", "passed"))

    def test_check_failure_counts_and_stop_after_two(self):
        j, _ = job(list("abcdef"), fail={"a"}, check_fail={"b"}, max_parallel=2, delay=0.3)
        self.assertEqual(j.failures, 2)
        self.assertIn("stopped", j.stopped)
        self.assertTrue(any(s == "skipped" for s in j.state.values()))

    def test_quota_skip(self):
        j, _ = job(["a", "b"], quota_no={"b"})
        self.assertEqual(j.state["b"], "skipped")

    def test_cycle_ignored(self):
        j, _ = job(["a", "b"], {"a": {"b"}, "b": {"a"}})
        self.assertIn("cycle", j.cycle_note)
        self.assertTrue(j.done())

    def test_status_reports_each_result_once(self):
        j, _ = job(["a"])
        self.assertIn("built a", j.status())
        self.assertNotIn("built a", j.status())
        self.assertIn("built a", j.status(full=True))


PLAN = """# Plan: par

## Module 1: core (`core/`)
Parses input.

## Module 2: api (`api/`)
Depends on: core (uses its parse() function).

## Module 3: docs (`docs/`)
Writes the readme.

## Module 4: glue (`glue/`)
Small glue code.
"""


class TestDependencies(unittest.TestCase):
    def test_from_plan(self):
        d = plan.dependencies(plan.parse_modules(PLAN))
        self.assertEqual(d["api"], {"core"})
        self.assertEqual(d["core"] | d["docs"] | d["glue"], set())


class TestEndToEnd(unittest.TestCase):
    def test_build_start_status(self):
        d = Path(tempfile.mkdtemp(prefix="par-", dir=TMP))
        (d / "plan.md").write_text(PLAN)
        for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "i"]):
            subprocess.run(["git", "-C", str(d), *c], check=True)
        server.tool_implement_analyze({"plan_path": "plan.md", "project_dir": str(d)})
        project.save_assignments({"core": ("claude", "sonnet"), "api": ("agy", "gemini-4-hydrogen-medium"),
                                  "docs": ("claude", "haiku"), "glue": ("local", None)}, "test")
        calls, lock = [], threading.Lock()

        def fake(prompt, **kw):
            mid = next(m for m in ("core", "api", "docs") if f"# Build module «{m}»" in prompt)
            with lock:
                calls.append((mid, time.time()))
            time.sleep(0.3)
            out = {"files": [{"path": f"{mid}/x.py", "content": "x = 1\n"}], "notes": "ok"}
            return {"ok": True, "text": json.dumps(out), "error": "", "quota_hit": False, "usage": {}, "latency_s": 0.3}

        orig = server.runners.run_claude, server.runners.run_agy
        server.runners.run_claude = server.runners.run_agy = fake
        try:
            text, err = server.tool_build_start({"project_dir": str(d)})
            self.assertFalse(err, text)
            self.assertIn("glue", text.split("Local modules")[1])
            jid = text.split("job ")[1].split(":")[0]
            out = ""
            for _ in range(20):
                t, _e = server.tool_build_status({"job": jid, "wait": 5})
                out += t
                if "DONE" in t.splitlines()[0]:
                    break
        finally:
            server.runners.run_claude, server.runners.run_agy = orig
        self.assertIn("3 passed", out)
        starts = dict((m, t) for m, t in calls)
        self.assertLess(abs(starts["core"] - starts["docs"]), 0.25)       # ran together
        self.assertGreater(starts["api"], starts["core"] + 0.25)          # waited for core
        for m in ("core", "api", "docs"):
            self.assertTrue((d.parent / ".hambe-worktrees" / f"{d.name}-{m}" / m / "x.py").exists())
        self.assertFalse((d / "core").exists())


if __name__ == "__main__":
    unittest.main()
