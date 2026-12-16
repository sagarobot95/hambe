"""Phase 2 tests: scanner, /delulu grant, gate, guard hook, MCP protocol. No network, no cloud calls.

Run: python3 -m unittest discover -s tests -v   (from the hambe folder)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="hambe-test-")
os.environ.setdefault("HAMBE_STATE", TMP + "/state")
os.environ.setdefault("HAMBE_RUNS", TMP + "/runs")
os.environ.setdefault("HAMBE_SESSION", "test-session")
os.environ["HAMBE_DIR"] = str(HAMBE)
sys.path.insert(0, str(HAMBE / "delegate"))

import common  # noqa: E402
import server  # noqa: E402
from scanner import scan  # noqa: E402


def hook(script, payload, env=None):
    e = dict(os.environ, **(env or {}))
    p = subprocess.run([sys.executable, str(HAMBE / "hooks" / script)], input=json.dumps(payload),
                       capture_output=True, text=True, env=e)
    return p.returncode, p.stdout, p.stderr


class Scanner(unittest.TestCase):
    def types(self, text):
        return {f["type"] for f in scan(text)}

    def test_catches_secrets(self):
        cases = {
            "here is the code with the DB password hunter2": "password_phrase",
            "DB_PASSWORD=s3cr3tvalue": "secret_assignment",
            "key AKIAIOSFODNN7EXAMPLE": "aws_access_key",
            "token ghp_" + "a" * 36: "github_token",
            "use sk-ant-" + "b" * 30: "api_key_sk",
            "AIza" + "c" * 35: "google_api_key",
            "-----BEGIN OPENSSH PRIVATE KEY-----": "private_key",
            "postgres://admin:hunter2@db.internal:5432/x": "url_with_credentials",
            "mail me at someone@company.com": "email",
            f"see {os.path.expanduser('~')}/projects/x": "private_path",
            "server at 192.168.1.20": "ipv4_private",
        }
        for text, kind in cases.items():
            self.assertIn(kind, self.types(text), text)

    def test_clean_text_passes(self):
        for text in ["What is the latest stable PX4 release?",
                     "Explain how MAVLink mission upload works.",
                     "Write a ROS 2 Python node that subscribes to /odom and logs speed.",
                     "Compare RTAB-Map and ORB-SLAM3 for indoor drones."]:
            self.assertEqual(scan(text), [], text)

    def test_allowlist(self):
        self.assertEqual(scan("contact noreply@anthropic.com"), [])

    def test_never_leaks_secret(self):
        f = scan("password is hunter2-very-secret")[0]
        self.assertNotIn("hunter2", json.dumps(f))


class Grant(unittest.TestCase):
    def setUp(self):
        common.revoke_grant()

    def test_delulu_grants_and_next_message_revokes(self):
        rc, out, _ = hook("delulu_gate.py", {"prompt": "/delulu search the latest Gazebo", "session_id": "s"})
        self.assertEqual(rc, 0)
        self.assertIn("ALLOWED", out)
        self.assertIsNotNone(common.active_grant())
        hook("delulu_gate.py", {"prompt": "now fix my launcher", "session_id": "s"})
        self.assertIsNone(common.active_grant())

    def test_namespaced_delulu_also_grants(self):
        hook("delulu_gate.py", {"prompt": "/hambe:delulu search the latest Gazebo release"})
        self.assertIsNotNone(common.active_grant())

    def test_delulu_must_be_at_start(self):
        hook("delulu_gate.py", {"prompt": "please /delulu this", "session_id": "s"})
        self.assertIsNone(common.active_grant())

    def test_grant_bound_to_session(self):
        hook("delulu_gate.py", {"prompt": "/delulu x"}, env={"HAMBE_SESSION": "other-session"})
        self.assertIsNone(common.active_grant())  # this process is test-session


class Gate(unittest.TestCase):
    def setUp(self):
        common.revoke_grant()

    def call(self, name, args):
        r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args}})["result"]
        return r["isError"], r["content"][0]["text"]

    def test_refused_without_grant(self):
        err, text = self.call("delegate", {"provider": "claude", "prompt": "hello"})
        self.assertTrue(err)
        self.assertIn("OFF", text)
        err, text = self.call("web_search", {"query": "latest PX4"})
        self.assertTrue(err)
        self.assertIn("OFF", text)

    def test_scanner_blocks_even_with_grant(self):
        common.write_grant("/delulu x")
        err, text = self.call("delegate", {"provider": "agy", "prompt": "fix this: password is hunter22"})
        self.assertTrue(err)
        self.assertIn("scanner", text)
        self.assertNotIn("hunter22", text)

    def test_scanner_checks_attached_files(self):
        common.write_grant("/delulu x")
        f = Path(TMP) / "notes.md"
        f.write_text("API_KEY=abcd1234efgh")
        err, text = self.call("delegate", {"provider": "claude", "prompt": "summarise", "context_files": [str(f)]})
        self.assertTrue(err)
        self.assertIn("notes.md", text)

    def test_quota_exhausted_refuses(self):
        import usage
        common.write_grant("/delulu x")
        usage.mark_exhausted("agy-gemini", 60, "test")
        err, text = self.call("web_search", {"query": "latest PX4"})
        self.assertTrue(err)
        self.assertIn("quota", text)
        common.write_json(common.QUOTA_FILE, {})

    def test_status_and_task(self):
        err, text = self.call("hambe_status", {})
        self.assertFalse(err)
        self.assertEqual(json.loads(text)["cloud_delegation"], "OFF")
        err, text = self.call("task_start", {"goal": "Build a ROS 2 bridge"})
        tid = json.loads(text)["task_id"]
        self.assertTrue((Path(os.environ["HAMBE_RUNS"]) / tid / "task.json").exists())


class Guard(unittest.TestCase):
    def check(self, tool, tool_input):
        return hook("guard_tools.py", {"tool_name": tool, "tool_input": tool_input})[0]

    def test_blocks(self):
        state = os.environ["HAMBE_STATE"]
        self.assertEqual(self.check("Bash", {"command": "claude -p hi"}), 2)
        self.assertEqual(self.check("Bash", {"command": "cd x && agy -p=hi"}), 2)
        self.assertEqual(self.check("Bash", {"command": "env FOO=1 gemini -p hi"}), 2)
        self.assertEqual(self.check("Bash", {"command": f"echo {{}} > {state}/grant.json"}), 2)
        self.assertEqual(self.check("Bash", {"command": "export ANTHROPIC_API_KEY=x"}), 2)
        self.assertEqual(self.check("Write", {"file_path": f"{state}/grant.json"}), 2)
        self.assertEqual(self.check("Edit", {"file_path": str(HAMBE / "config" / "policy.json")}), 2)
        self.assertEqual(self.check("Write", {"file_path": "/tmp/proj/hambe.yaml"}), 2)

    def test_web_fetch_needs_delulu(self):
        common.revoke_grant()
        wiki = 'curl -s "https://en.wikipedia.org/w/api.php?page=Avengers" | python3 -c "import json"'
        self.assertEqual(self.check("Bash", {"command": wiki}), 2)
        self.assertEqual(self.check("Bash", {"command": "wget https://example.com/x"}), 2)
        self.assertEqual(self.check("Bash", {"command": "python3 -c 'import urllib.request as u; u.urlopen(\"https://x\")'"}), 2)
        self.assertEqual(self.check("Bash", {"command": "python3 -c 'import requests; requests.get(\"https://x\")'"}), 2)
        common.write_grant("/delulu x")
        self.assertEqual(self.check("Bash", {"command": wiki}), 0)
        common.revoke_grant()

    def test_builds_still_use_network(self):
        common.revoke_grant()
        for cmd in ["git clone https://github.com/gazebosim/ros_gz", "pip install numpy", "sudo apt install ros-jazzy-ros-gz",
                    "colcon build --symlink-install", "npm install", "docker pull ros:jazzy"]:
            self.assertEqual(self.check("Bash", {"command": cmd}), 0, cmd)

    def test_commit_messages_may_mention_cli_names(self):
        common.revoke_grant()
        for cmd in ['git commit -m "Parse agy usage for Gemini"', "git commit -m 'see curl docs'",
                    'git -C wt commit --message="claude notes"']:
            self.assertEqual(self.check("Bash", {"command": cmd}), 0, cmd)

    def test_cli_hidden_in_quotes_or_substitution_blocked(self):
        for cmd in ['bash -c "claude -p x"', "sh -c 'agy -p=x'", 'git commit -m "$(agy -p=hi)"',
                    'git commit -m "ok" && claude -p hi']:
            self.assertEqual(self.check("Bash", {"command": cmd}), 2, cmd)

    def test_allows_normal_work(self):
        self.assertEqual(self.check("Bash", {"command": "ls -la && git status"}), 0)
        self.assertEqual(self.check("Bash", {"command": "python3 claude_utils.py"}), 0)
        self.assertEqual(self.check("Write", {"file_path": "/tmp/proj/src/main.py"}), 0)


class Protocol(unittest.TestCase):
    def test_stdio_roundtrip(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hambe_status", "arguments": {}}},
        ]
        p = subprocess.run([sys.executable, str(HAMBE / "delegate" / "server.py")],
                           input="\n".join(json.dumps(m) for m in msgs) + "\n",
                           capture_output=True, text=True, env=os.environ, timeout=30)
        out = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3])
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "hambe-delegate")
        names = {t["name"] for t in out[1]["result"]["tools"]}
        self.assertTrue({"hambe_status", "task_start", "delegate", "web_search", "task_summary",
                         "implement_analyze", "project_assignments", "build_module", "plan_checks"} <= names)
        self.assertFalse(out[2]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
