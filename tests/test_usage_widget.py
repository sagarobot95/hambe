"""Tests for the Phase 5 usage widget (usage/usaged.py).

These tests never run ``agy``. The agy parser is fed a fixture; the collector
gets an injected fake ``agy_runner``. Claude estimation runs against temp
folders with fake JSONL logs and a temp SQLite db.
"""
from __future__ import annotations

import ast
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HAMBE / "usage"))

import usaged  # noqa: E402

# The real `agy usage` output from the spec (tab-separated).
AGY_FIXTURE = (
    "Gemini Models\tWeekly Limit Remaining\t100%\t2026-12-21T02:34:39Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-12-16T07:39:28Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t100%\t\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n"
)


def _fake_agy_runner(text: str):
    """Return a callable that behaves like _run_agy_usage but returns `text`."""
    def runner() -> str:
        return text
    return runner


def _fake_agy_runner_raises(exc: Exception):
    def runner() -> str:
        raise exc
    return runner


class TestParseAgyOutput(unittest.TestCase):
    """1a: parse `agy usage` tab-separated output."""

    def test_all_four_rows(self):
        providers, errors = usaged.parse_agy_output(AGY_FIXTURE)
        self.assertEqual(errors, [])
        self.assertIn("gemini", providers)
        self.assertIn("agy", providers)
        # gemini has both windows
        self.assertIn("5h", providers["gemini"])
        self.assertIn("week", providers["gemini"])
        # agy has both windows
        self.assertIn("5h", providers["agy"])
        self.assertIn("week", providers["agy"])
        # 100% remaining -> used = 0
        self.assertEqual(providers["gemini"]["5h"]["used"], 0.0)
        self.assertEqual(providers["gemini"]["week"]["used"], 0.0)
        self.assertEqual(providers["agy"]["5h"]["used"], 0.0)
        self.assertEqual(providers["agy"]["week"]["used"], 0.0)
        # source is official
        self.assertEqual(providers["gemini"]["5h"]["source"], "official")
        self.assertEqual(providers["agy"]["week"]["source"], "official")

    def test_used_clamped_and_computed(self):
        # 50% remaining -> used = 0.5
        fixture = "Gemini Models\tFive Hour Limit Remaining\t50%\t\n"
        providers, errors = usaged.parse_agy_output(fixture)
        self.assertEqual(errors, [])
        self.assertAlmostEqual(providers["gemini"]["5h"]["used"], 0.5)
        # 0% remaining -> used = 1.0
        fixture2 = "Gemini Models\tWeekly Limit Remaining\t0%\t\n"
        providers2, _ = usaged.parse_agy_output(fixture2)
        self.assertEqual(providers2["gemini"]["week"]["used"], 1.0)
        # 120% remaining -> used clamped to 0
        fixture3 = "Gemini Models\tFive Hour Limit Remaining\t120%\t\n"
        providers3, _ = usaged.parse_agy_output(fixture3)
        self.assertEqual(providers3["gemini"]["5h"]["used"], 0.0)

    def test_malformed_row_recorded(self):
        fixture = "Gemini Models\tFive Hour Limit Remaining\t100%\n"  # only 3 parts, no reset
        providers, errors = usaged.parse_agy_output(fixture)
        # 3 parts is enough (pool, window, remaining) -> should parse
        self.assertIn("gemini", providers)
        # A row with too few parts is an error
        fixture2 = "bad row\n"
        _, errors2 = usaged.parse_agy_output(fixture2)
        self.assertTrue(len(errors2) > 0)

    def test_unknown_pool_recorded(self):
        fixture = "Unknown Pool\tFive Hour Limit Remaining\t100%\t\n"
        _, errors = usaged.parse_agy_output(fixture)
        self.assertTrue(any("unknown row" in e for e in errors))


class TestClaudeEstimator(unittest.TestCase):
    """1b: estimate Claude Pro usage from local logs."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.projects = Path(self.tmp) / "projects"
        self.projects.mkdir()
        self.db_path = Path(self.tmp) / "usage.db"
        self.limits_path = Path(self.tmp) / "limits.json"
        self.limits_path.write_text(json.dumps({
            "claude": {"5h_tokens": 4000000, "week_tokens": 40000000}
        }))
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_jsonl(self, subdir: str, lines: list[dict], mtime_days_ago: float = 0):
        d = self.projects / subdir
        d.mkdir(parents=True, exist_ok=True)
        f = d / "session.jsonl"
        with f.open("w") as fh:
            for obj in lines:
                fh.write(json.dumps(obj) + "\n")
        # set mtime
        if mtime_days_ago > 0:
            ts = self.now.timestamp() - mtime_days_ago * 86400
            os.utime(f, (ts, ts))
        return f

    def _claude_line(self, ts: datetime, tokens_in: int, tokens_out: int,
                     cache_creation: int = 0, model: str = "claude-sonnet-4-5"):
        return {
            "type": "assistant",
            "timestamp": ts.isoformat(),
            "message": {
                "model": model,
                "usage": {
                    "input_tokens": tokens_in,
                    "output_tokens": tokens_out,
                    "cache_creation_input_tokens": cache_creation,
                    "cache_read_input_tokens": 99999,  # should be ignored
                },
            },
        }

    def test_sums_and_exclusions(self):
        """Check 5h/week sums; qwen, old lines, and broken lines excluded."""
        # File A: recent mtime
        lines_a = [
            # claude line 1h ago -> counts in 5h + week
            self._claude_line(self.now - timedelta(hours=1), 500, 500),
            # claude line 6h ago -> week only (outside 5h window)
            self._claude_line(self.now - timedelta(hours=6), 1000, 1000),
            # qwen line 1h ago -> excluded (model doesn't start with claude-)
            self._claude_line(self.now - timedelta(hours=1), 5000, 5000, model="qwen4-35b-a3b-colibri"),
            # claude line 8 days ago -> excluded from week (outside 7-day window)
            self._claude_line(self.now - timedelta(days=8), 9999, 9999),
        ]
        self._write_jsonl("proj-a", lines_a, mtime_days_ago=0)

        # File B: old mtime (8 days ago) -> entire file skipped
        lines_b = [
            self._claude_line(self.now - timedelta(days=1), 7777, 7777),
        ]
        self._write_jsonl("proj-b", lines_b, mtime_days_ago=8)

        tokens_5h, tokens_week, oldest_5h = usaged._claude_token_sums(
            self.now, self.projects, self.db_path
        )
        # 5h window: only the 1h-ago claude line (500+500=1000)
        self.assertEqual(tokens_5h, 1000)
        # week window: 1h-ago (1000) + 6h-ago (2000) = 3000
        self.assertEqual(tokens_week, 3000)
        # oldest in 5h window is the 1h-ago line
        self.assertIsNotNone(oldest_5h)
        self.assertAlmostEqual(
            (self.now - oldest_5h).total_seconds(), 3600, delta=5
        )

    def test_broken_lines_skipped(self):
        d = self.projects / "proj-broken"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "session.jsonl"
        f.write_text(
            "not json at all\n"
            + json.dumps(self._claude_line(self.now - timedelta(hours=1), 100, 100)) + "\n"
        )
        tokens_5h, tokens_week, _ = usaged._claude_token_sums(
            self.now, self.projects, self.db_path
        )
        self.assertEqual(tokens_5h, 200)
        self.assertEqual(tokens_week, 200)

    def test_usage_db_contribution(self):
        """Hambe's usage.db rows with provider='claude' contribute tokens."""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            "CREATE TABLE calls (id INTEGER PRIMARY KEY, ts REAL, task_id TEXT, step TEXT, "
            "provider TEXT, model TEXT, kind TEXT, ok INTEGER, error TEXT, "
            "tokens_in INTEGER, tokens_out INTEGER, tokens_cache_read INTEGER, "
            "tokens_cache_write INTEGER, tokens_thinking INTEGER, notional_cost REAL, latency_s REAL)"
        )
        # claude row 2h ago -> counts in 5h + week
        ts_2h = (self.now - timedelta(hours=2)).timestamp()
        conn.execute(
            "INSERT INTO calls (ts, provider, tokens_in, tokens_out, tokens_cache_write) "
            "VALUES (?, 'claude', 300, 200, 100)",
            (ts_2h,),
        )
        # claude row 8 days ago -> excluded from week
        ts_8d = (self.now - timedelta(days=8)).timestamp()
        conn.execute(
            "INSERT INTO calls (ts, provider, tokens_in, tokens_out, tokens_cache_write) "
            "VALUES (?, 'claude', 5000, 5000, 0)",
            (ts_8d,),
        )
        # non-claude row -> excluded
        conn.execute(
            "INSERT INTO calls (ts, provider, tokens_in, tokens_out, tokens_cache_write) "
            "VALUES (?, 'gemini', 9999, 9999, 0)",
            (ts_2h,),
        )
        conn.commit()
        conn.close()

        tokens_5h, tokens_week, _ = usaged._claude_token_sums(
            self.now, self.projects, self.db_path
        )
        # 5h: db row 2h ago = 300+200+100 = 600
        self.assertEqual(tokens_5h, 600)
        # week: same (8d row excluded, gemini excluded)
        self.assertEqual(tokens_week, 600)

    def test_estimate_claude_output(self):
        """estimate_claude returns the right structure with source='estimate'."""
        self._write_jsonl("proj", [
            self._claude_line(self.now - timedelta(hours=1), 1000, 1000),
        ])
        limits = usaged._load_limits(self.limits_path)
        result = usaged.estimate_claude(self.now, self.projects, self.db_path, limits)
        self.assertIn("5h", result)
        self.assertIn("week", result)
        self.assertEqual(result["5h"]["source"], "estimate")
        self.assertEqual(result["week"]["source"], "estimate")
        self.assertGreaterEqual(result["5h"]["used"], 0.0)
        self.assertLessEqual(result["5h"]["used"], 1.0)
        # 5h reset should be set (oldest entry exists)
        self.assertIsNotNone(result["5h"]["resets"])
        # week reset is null
        self.assertIsNone(result["week"]["resets"])

    def test_limits_fallback(self):
        """Missing limits file -> default limits used."""
        limits = usaged._load_limits(Path(self.tmp) / "nonexistent.json")
        self.assertEqual(limits["5h_tokens"], 4_000_000)
        self.assertEqual(limits["week_tokens"], 40_000_000)


class TestCollectSchema(unittest.TestCase):
    """1c: collect() output validates against the schema."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.projects = Path(self.tmp) / "projects"
        self.projects.mkdir()
        self.db_path = Path(self.tmp) / "usage.db"
        self.limits_path = Path(self.tmp) / "limits.json"
        self.limits_path.write_text(json.dumps({
            "claude": {"5h_tokens": 4000000, "week_tokens": 40000000}
        }))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_schema_with_agy_fixture(self):
        now = datetime.now().astimezone()
        data = usaged.collect(claude_runner=None, 
            now=now,
            agy_runner=_fake_agy_runner(AGY_FIXTURE),
            projects_dir=self.projects,
            db_path=self.db_path,
            limits_path=self.limits_path,
        )
        # Top-level keys
        self.assertIn("updated", data)
        self.assertIn("providers", data)
        self.assertIn("errors", data)
        self.assertIsInstance(data["errors"], list)
        # updated is an ISO string
        self.assertIsInstance(data["updated"], str)
        # providers has claude, gemini, agy
        self.assertIn("claude", data["providers"])
        self.assertIn("gemini", data["providers"])
        self.assertIn("agy", data["providers"])
        # Each provider has 5h and week
        for prov in ("claude", "gemini", "agy"):
            self.assertIn("5h", data["providers"][prov])
            self.assertIn("week", data["providers"][prov])
        # claude bars have source=estimate
        self.assertEqual(data["providers"]["claude"]["5h"]["source"], "estimate")
        self.assertEqual(data["providers"]["claude"]["week"]["source"], "estimate")
        # gemini/agy bars have source=official
        self.assertEqual(data["providers"]["gemini"]["5h"]["source"], "official")
        self.assertEqual(data["providers"]["gemini"]["week"]["source"], "official")
        self.assertEqual(data["providers"]["agy"]["5h"]["source"], "official")
        self.assertEqual(data["providers"]["agy"]["week"]["source"], "official")
        # used is 0-1
        for prov in ("claude", "gemini", "agy"):
            for win in ("5h", "week"):
                bar = data["providers"][prov][win]
                self.assertGreaterEqual(bar["used"], 0.0)
                self.assertLessEqual(bar["used"], 1.0)

    def test_schema_when_agy_fails(self):
        """When agy fails, gemini/agy bars are null and errors recorded."""
        now = datetime.now().astimezone()
        data = usaged.collect(claude_runner=None, 
            now=now,
            agy_runner=_fake_agy_runner_raises(RuntimeError("command failed")),
            projects_dir=self.projects,
            db_path=self.db_path,
            limits_path=self.limits_path,
        )
        # gemini and agy bars are null
        for prov in ("gemini", "agy"):
            for win in ("5h", "week"):
                self.assertIsNone(data["providers"][prov][win])
        # errors recorded
        self.assertTrue(len(data["errors"]) > 0)
        # claude still present (estimate)
        self.assertIsNotNone(data["providers"]["claude"]["5h"])

    def test_schema_when_agy_not_found(self):
        now = datetime.now().astimezone()
        data = usaged.collect(claude_runner=None, 
            now=now,
            agy_runner=_fake_agy_runner_raises(FileNotFoundError()),
            projects_dir=self.projects,
            db_path=self.db_path,
            limits_path=self.limits_path,
        )
        self.assertIsNone(data["providers"]["gemini"]["5h"])
        self.assertTrue(any("not found" in e for e in data["errors"]))


class TestWriteUsage(unittest.TestCase):
    """Atomic write of usage.json."""

    def test_atomic_write(self):
        tmp = tempfile.mkdtemp()
        path = Path(tmp) / "usage.json"
        data = {"updated": "2026-12-16T12:00:00+08:00", "providers": {}, "errors": []}
        usaged.write_usage(data, path)
        self.assertTrue(path.exists())
        loaded = json.loads(path.read_text())
        self.assertEqual(loaded["updated"], data["updated"])
        # No leftover .tmp file
        self.assertFalse(path.with_suffix(".json.tmp").exists())
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


class TestNormalizeTime(unittest.TestCase):
    """_normalize_time parses ISO 8601 and re-emits in local time."""

    def test_z_suffix(self):
        result = usaged._normalize_time("2026-12-21T02:34:39Z")
        self.assertIsNotNone(result)
        # Should be parseable
        datetime.fromisoformat(result)

    def test_empty_string(self):
        self.assertIsNone(usaged._normalize_time(""))

    def test_none_input(self):
        self.assertIsNone(usaged._normalize_time(None))

    def test_unparseable_kept_raw(self):
        self.assertEqual(usaged._normalize_time("not a date"), "not a date")


class TestExtension(unittest.TestCase):
    """Module 3: GNOME Shell extension files."""

    def setUp(self):
        self.ext_dir = HAMBE / "extensions" / "hambe-usage@local"

    def test_metadata_parses(self):
        meta_path = self.ext_dir / "metadata.json"
        self.assertTrue(meta_path.exists(), "metadata.json missing")
        data = json.loads(meta_path.read_text())
        self.assertEqual(data["uuid"], "hambe-usage@local")
        self.assertIn("46", data["shell-version"])
        self.assertIn("name", data)

    def test_metadata_has_no_url_or_settings_schema(self):
        """Fix 6: metadata.json must not carry 'url' or empty 'settings-schema'."""
        meta_path = self.ext_dir / "metadata.json"
        data = json.loads(meta_path.read_text())
        self.assertNotIn("url", data)
        self.assertNotIn("settings-schema", data)

    def test_extension_js_has_enable_disable(self):
        js_path = self.ext_dir / "extension.js"
        self.assertTrue(js_path.exists(), "extension.js missing")
        content = js_path.read_text()
        self.assertIn("enable", content)
        self.assertIn("disable", content)
        # ESM style import
        self.assertIn("import { Extension }", content)
        # PanelMenu.Button usage
        self.assertIn("PanelMenu.Button", content)
        # GLib timeout
        self.assertIn("GLib.timeout_add_seconds", content)
        # Gio async read
        self.assertIn("load_contents_async", content)

    def test_extension_js_has_bar_widgets(self):
        """Fix 3: dropdown rows use real horizontal St.Widget bars."""
        js_path = self.ext_dir / "extension.js"
        content = js_path.read_text()
        self.assertIn("St.Widget", content)
        self.assertIn("hambe-bar-track", content)
        self.assertIn("hambe-bar-fill-green", content)
        self.assertIn("hambe-bar-fill-amber", content)
        self.assertIn("hambe-bar-fill-red", content)

    def test_extension_js_footer_shows_error_messages(self):
        """Fix 4: footer shows actual error messages, not just the count."""
        js_path = self.ext_dir / "extension.js"
        content = js_path.read_text()
        self.assertIn("data.errors.slice(0, 3)", content)

    def test_extension_js_disable_guards_async(self):
        """Fix 5: disable() guards against in-flight reads touching destroyed actors."""
        js_path = self.ext_dir / "extension.js"
        content = js_path.read_text()
        self.assertIn("this._enabled = false", content)
        self.assertIn("if (!this._enabled)", content)

    def test_stylesheet_exists(self):
        css_path = self.ext_dir / "stylesheet.css"
        self.assertTrue(css_path.exists(), "stylesheet.css missing")
        content = css_path.read_text()
        self.assertIn("hambe-green", content)
        self.assertIn("hambe-red", content)

    def test_stylesheet_has_bar_classes(self):
        """Fix 3: stylesheet.css defines the bar track/fill classes."""
        css_path = self.ext_dir / "stylesheet.css"
        content = css_path.read_text()
        self.assertIn("hambe-bar-track", content)
        self.assertIn("hambe-bar-fill-green", content)
        self.assertIn("hambe-bar-fill-amber", content)
        self.assertIn("hambe-bar-fill-red", content)


class TestInstallScripts(unittest.TestCase):
    """Fix 1: install.sh/uninstall.sh manage the gsettings enabled-extensions key."""

    def setUp(self):
        self.install = (HAMBE / "usage" / "install.sh").read_text()
        self.uninstall = (HAMBE / "usage" / "uninstall.sh").read_text()

    def test_install_uses_gsettings_not_gnome_extensions(self):
        self.assertIn("gsettings get org.gnome.shell enabled-extensions", self.install)
        self.assertIn("gsettings set org.gnome.shell enabled-extensions", self.install)
        # The old silent-enable line must be gone.
        self.assertNotIn("gnome-extensions enable", self.install)
        self.assertNotIn("|| true", self.install)

    # Behaviour tests: run the real list logic (usage/gsettings_list.py) that both scripts call.
    # (The earlier string-only checks passed while install.sh produced an invalid list.)
    def _gs(self, op, current, uuid="hambe-usage@local"):
        p = subprocess.run([sys.executable, str(HAMBE / "usage" / "gsettings_list.py"), op, current, uuid],
                           capture_output=True, text=True, check=True)
        return p.stdout.strip()

    def test_add_keeps_existing_entries(self):
        cur = "['ding@rastersoft.com', 'ubuntu-dock@ubuntu.com', 'tiling-assistant@ubuntu.com']"
        out = self._gs("add", cur)
        self.assertEqual(ast.literal_eval(out), ["ding@rastersoft.com", "ubuntu-dock@ubuntu.com",
                                                 "tiling-assistant@ubuntu.com", "hambe-usage@local"])

    def test_add_no_duplicate_and_empty_list(self):
        self.assertEqual(self._gs("add", "['a@b', 'hambe-usage@local']"), "['a@b', 'hambe-usage@local']")
        self.assertEqual(self._gs("add", "@as []"), "['hambe-usage@local']")

    def test_remove_keeps_others(self):
        self.assertEqual(self._gs("remove", "['a@b', 'hambe-usage@local', 'c@d']"), "['a@b', 'c@d']")
        self.assertEqual(self._gs("remove", "['a@b']"), "['a@b']")

    def test_scripts_use_helper(self):
        self.assertIn("gsettings_list.py\" add", self.install)
        self.assertIn("gsettings_list.py\" remove", self.uninstall)

    def test_uninstall_removes_uuid_from_gsettings(self):
        self.assertIn("gsettings get org.gnome.shell enabled-extensions", self.uninstall)
        self.assertIn("gsettings set org.gnome.shell enabled-extensions", self.uninstall)
        # The old silent-disable line must be gone.
        self.assertNotIn("gnome-extensions disable", self.uninstall)
        # No `|| true` hiding the extension enable/disable (the systemctl
        # line legitimately keeps one).
        for line in self.uninstall.splitlines():
            if "|| true" in line:
                self.assertNotIn("extension", line.lower())


class TestServiceUnit(unittest.TestCase):
    """Fix 2: the service unit sets PATH so it finds `agy` early."""

    def test_service_has_path_environment(self):
        unit = (HAMBE / "usage" / "hambe-usaged.service").read_text()
        self.assertIn("Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin", unit)


if __name__ == "__main__":
    unittest.main()

class TestClaudeOfficial(unittest.TestCase):
    TEXT = ("You are currently using your subscription to power your Claude Code usage\n\n"
            "Current session: 34% used · 2h 27m of 5h · resets Dec 16, 7:20pm (Asia/Singapore)\n"
            "Current week (all models): 16% used · day 2 of 7 · resets Dec 22, 3am (Asia/Singapore)\n")

    def test_parse(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 16, 16, 50, tzinfo=ZoneInfo("Asia/Singapore"))
        bars = usaged.parse_claude_usage(self.TEXT, now)
        self.assertAlmostEqual(bars["5h"]["used"], 0.34)
        self.assertAlmostEqual(bars["week"]["used"], 0.16)
        self.assertEqual(datetime.fromisoformat(bars["5h"]["resets"]), datetime(2026, 12, 16, 19, 20, tzinfo=ZoneInfo("Asia/Singapore")))
        self.assertEqual(datetime.fromisoformat(bars["week"]["resets"]), datetime(2026, 12, 22, 3, 0, tzinfo=ZoneInfo("Asia/Singapore")))
        self.assertTrue(all(b["source"] == "official" for b in bars.values()))

    def test_year_rollover(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 30, 12, 0, tzinfo=ZoneInfo("Asia/Singapore"))
        bars = usaged.parse_claude_usage("Current week (all models): 5% used · resets Jan 2, 3am (Asia/Singapore)", now)
        self.assertTrue(bars["week"]["resets"].startswith("2027-01-02"))

    def test_collect_prefers_official_and_falls_back(self):
        usaged._claude_cache.update(at=0.0, bars=None)
        data = usaged.collect(agy_runner=lambda: "", claude_runner=lambda: self.TEXT)
        self.assertEqual(data["providers"]["claude"]["5h"]["source"], "official")
        usaged._claude_cache.update(at=0.0, bars=None)
        def boom():
            raise RuntimeError("offline")
        data = usaged.collect(agy_runner=lambda: "", claude_runner=boom)
        self.assertEqual(data["providers"]["claude"]["5h"]["source"], "estimate")
        self.assertTrue(any("claude /usage" in e for e in data["errors"]))
