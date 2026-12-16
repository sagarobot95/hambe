"""Project memory and lessons: only the user approves lessons; approved ones reach build briefs."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-mem-")
for k, v in (("HAMBE_STATE", f"{TMP}/state"), ("HAMBE_RUNS", f"{TMP}/runs"), ("HAMBE_SESSION", "mem-session")):
    os.environ.setdefault(k, v)
os.environ["HAMBE_LAYA"] = "off"
sys.path.insert(0, str(HAMBE / "delegate"))

import memory  # noqa: E402
import server  # noqa: E402


def gate(prompt, cwd):
    p = subprocess.run([sys.executable, str(HAMBE / "hooks" / "memory_gate.py")],
                       input=json.dumps({"prompt": prompt, "cwd": str(cwd)}), capture_output=True, text=True,
                       env=os.environ)
    return p.stdout


class TestLessons(unittest.TestCase):
    def test_seeded_lessons_match_topics(self):
        ids = [l["id"] for l in memory.relevant("systemd user unit hambe-usaged.service install.sh")]
        texts = " ".join(l["text"] for l in memory.relevant("systemd user unit install.sh"))
        self.assertIn("Environment=PATH", texts)
        self.assertTrue(ids)
        self.assertEqual(memory.relevant("pure math library"), [])

    def test_model_proposal_is_inactive_until_user_approves(self):
        text, err = server.tool_lesson_propose({"text": "ROS 2 launch files must declare every parameter used",
                                                "topics": ["ros2"]})
        self.assertFalse(err)
        lid = int(text.split("#")[1].split()[0])
        self.assertNotIn(lid, [l["id"] for l in memory.relevant("ros2 launch file")])
        out = gate(f"/lessons approve {lid}", TMP)
        self.assertIn(f"#{lid}", out)
        self.assertIn(lid, [l["id"] for l in memory.relevant("ros2 launch file")])
        gate(f"/lessons remove {lid}", TMP)
        self.assertNotIn(lid, [l["id"] for l in memory.relevant("ros2 launch file")])

    def test_proposal_with_private_details_refused(self):
        with self.assertRaises(server.Refused):
            server.tool_lesson_propose({"text": f"Read the key at {Path.home()}/secret/key.pem first"})

    def test_user_adds_lesson_directly(self):
        out = gate("/lesson Docker images must pin the base image digest", TMP)
        self.assertIn("approved", out)
        self.assertTrue(any("pin the base image" in l["text"] for l in memory.relevant("docker compose")))

    def test_brief_text(self):
        b = memory.brief("GNOME Shell extension.js")
        self.assertIn("Lessons from earlier builds", b)
        self.assertIn("addMenuItem", b)


class TestProjectMemory(unittest.TestCase):
    def test_notes_and_history(self):
        proj = Path(tempfile.mkdtemp(dir=TMP))
        gate("/note the drone uses a 6S battery", proj)
        memory.record(proj, "build", module="x", builder="local", ok=True)
        text, _ = server.tool_project_memory({"project_dir": str(proj)})
        d = json.loads(text)
        self.assertIn("6S battery", d["notes"])
        self.assertEqual(d["history"][-1]["module"], "x")

    def test_memory_is_protected_from_model_edits(self):
        s = (HAMBE / "bin" / "hambe").read_text()
        self.assertIn('"Edit(~/.local/state/hambe/**)"', s)
        self.assertIn("memory_gate.py", s)


if __name__ == "__main__":
    unittest.main()
