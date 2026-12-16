#!/usr/bin/env python3
"""Hambe usage collector (Phase 5).

Every 60 s writes ``~/.local/state/hambe/usage.json`` with how much of each AI
subscription's 5-hour and weekly limit is used, for Claude (estimate from local
logs), Gemini and agy (official, from ``agy usage``).

CLI:
    python3 usage/usaged.py             # loop forever (60 s), write usage.json
    python3 usage/usaged.py --once      # one pass, write, then exit
    python3 usage/usaged.py --stdout    # print the JSON instead of writing it
    python3 usage/usaged.py --once --stdout   # print one pass, then exit

Stdlib only. The only external command run is ``agy usage`` (it reads quota; it
uses no model tokens). Never prints, logs or stores tokens or credentials.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HAMBE_DIR = Path(__file__).resolve().parents[1]
STATE = Path(os.environ.get("HAMBE_STATE") or Path.home() / ".local" / "state" / "hambe")
USAGE_JSON = STATE / "usage.json"
USAGE_DB = STATE / "usage.db"
LIMITS_FILE = HAMBE_DIR / "usage" / "limits.json"
CLAUDE_PROJECTS = Path.home() / ".claude" / "projects"

AGY_TIMEOUT = 30
LOOP_SECONDS = 60

# Fallback Claude Pro limits (tokens) if limits.json is missing/unreadable.
_DEFAULT_LIMITS = {"5h_tokens": 4_000_000, "week_tokens": 40_000_000}


# --------------------------------------------------------------------------- #
# agy usage parsing (official: Gemini + agy pools)
# --------------------------------------------------------------------------- #
def _pool_provider(name: str) -> str | None:
    """Map an agy pool label to a provider key."""
    n = name.lower()
    if "gemini" in n:
        return "gemini"
    if "claude" in n or "gpt" in n:
        return "agy"
    return None


def _window_key(label: str) -> str | None:
    """Map an agy window label to a window key."""
    n = label.lower()
    if "five hour" in n or "5 hour" in n:
        return "5h"
    if "weekly" in n:
        return "week"
    return None


def _normalize_time(s: str) -> str | None:
    """Parse an ISO 8601 time and re-emit it in local time. None if empty."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return s  # keep raw if unparseable
    return dt.astimezone().isoformat()


def parse_agy_output(text: str) -> tuple[dict, list[str]]:
    """Parse ``agy usage`` tab-separated output.

    Each row: ``pool \\t window_label \\t remaining% \\t reset_time``.
    ``used = 1 - remaining/100``, clamped to 0..1. ``source = "official"``.

    Returns ``(providers, errors)`` where ``providers`` maps
    ``provider -> window -> {"used", "resets", "source"}`` for the rows found.
    Rows that fail to parse are recorded in ``errors``; missing rows are the
    caller's job to null out.
    """
    providers: dict[str, dict] = {}
    errors: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            errors.append(f"agy usage: malformed row: {line.strip()!r}")
            continue
        pool, window_label, remaining = parts[0].strip(), parts[1].strip(), parts[2].strip()
        reset = parts[3].strip() if len(parts) > 3 else ""
        provider = _pool_provider(pool)
        window = _window_key(window_label)
        if provider is None or window is None:
            errors.append(f"agy usage: unknown row: {line.strip()!r}")
            continue
        try:
            pct = float(remaining.rstrip("%").strip())
        except ValueError:
            errors.append(f"agy usage: bad remaining {remaining!r} for {pool}/{window_label}")
            continue
        used = 1.0 - pct / 100.0
        used = max(0.0, min(1.0, used))
        providers.setdefault(provider, {})[window] = {
            "used": used,
            "resets": _normalize_time(reset),
            "source": "official",
        }
    return providers, errors


def _run_agy_usage() -> str:
    """Run ``agy usage`` and return stdout. Raises on failure."""
    proc = subprocess.run(
        ["agy", "usage"],
        capture_output=True,
        text=True,
        timeout=AGY_TIMEOUT,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"agy usage exited {proc.returncode}: {proc.stderr.strip()[:200]}"
        )
    return proc.stdout


# --------------------------------------------------------------------------- #
# Claude Pro estimation (from local logs)
# --------------------------------------------------------------------------- #
def _load_limits(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(_DEFAULT_LIMITS)
    claude = data.get("claude") or {}
    return {
        "5h_tokens": int(claude.get("5h_tokens", _DEFAULT_LIMITS["5h_tokens"]) or 0),
        "week_tokens": int(claude.get("week_tokens", _DEFAULT_LIMITS["week_tokens"]) or 0),
    }


def _claude_token_sums(
    now: datetime, projects_dir: Path, db_path: Path
) -> tuple[int, int, datetime | None]:
    """Sum Claude tokens over the rolling last 5 h and last 7 days.

    Sources:
      1. Claude Code JSONL session logs ``projects_dir/*/*.jsonl`` — lines with
         ``type == "assistant"`` and ``message.model`` starting with ``claude-``
         (excludes Hambe's ``qwen4-...`` sessions). Tokens =
         ``input_tokens + output_tokens + cache_creation_input_tokens``.
      2. Hambe's ``usage.db`` (SQLite, table ``calls``) rows with
         ``provider = 'claude'``: ``tokens_in + tokens_out + tokens_cache_write``.

    Returns ``(tokens_5h, tokens_week, oldest_5h)`` where ``oldest_5h`` is the
    oldest entry counted in the 5-hour window (None if empty).
    """
    cutoff_5h = now - timedelta(hours=5)
    cutoff_week = now - timedelta(days=7)
    tokens_5h = 0
    tokens_week = 0
    oldest_5h: datetime | None = None

    # Source 1: JSONL session logs
    if projects_dir and projects_dir.is_dir():
        for f in projects_dir.glob("*/*.jsonl"):
            try:
                mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
            except OSError:
                continue
            if mtime < cutoff_week:  # skip files not modified in last 7 days
                continue
            try:
                fh = f.open("r", encoding="utf-8", errors="replace")
            except OSError:
                continue
            with fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue  # broken line
                    if obj.get("type") != "assistant":
                        continue
                    msg = obj.get("message") or {}
                    model = msg.get("model") or ""
                    if not model.startswith("claude-"):
                        continue  # excludes qwen / other models
                    ts_str = obj.get("timestamp")
                    if not ts_str:
                        continue
                    try:
                        ts = datetime.fromisoformat(ts_str)
                    except ValueError:
                        continue
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    usage = msg.get("usage") or {}
                    tokens = (
                        int(usage.get("input_tokens", 0) or 0)
                        + int(usage.get("output_tokens", 0) or 0)
                        + int(usage.get("cache_creation_input_tokens", 0) or 0)
                    )
                    if ts >= cutoff_week:
                        tokens_week += tokens
                    if ts >= cutoff_5h:
                        tokens_5h += tokens
                        if oldest_5h is None or ts < oldest_5h:
                            oldest_5h = ts

    # Source 2: Hambe's usage.db
    if db_path and db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path))
            try:
                cur = conn.execute(
                    "SELECT ts, tokens_in, tokens_out, tokens_cache_write "
                    "FROM calls WHERE provider = 'claude'"
                )
                for ts, ti, to, tcw in cur.fetchall():
                    if ts is None:
                        continue
                    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
                    tokens = int(ti or 0) + int(to or 0) + int(tcw or 0)
                    if dt >= cutoff_week:
                        tokens_week += tokens
                    if dt >= cutoff_5h:
                        tokens_5h += tokens
                        if oldest_5h is None or dt < oldest_5h:
                            oldest_5h = dt
            finally:
                conn.close()
        except sqlite3.Error:
            pass  # missing/corrupt db -> no contribution

    return tokens_5h, tokens_week, oldest_5h


def estimate_claude(
    now: datetime, projects_dir: Path, db_path: Path, limits: dict
) -> dict:
    """Estimate Claude Pro usage bars from local logs. ``source = "estimate"``."""
    tokens_5h, tokens_week, oldest_5h = _claude_token_sums(now, projects_dir, db_path)

    h5_lim = limits.get("5h_tokens", 0) or 0
    wk_lim = limits.get("week_tokens", 0) or 0
    used_5h = max(0.0, min(1.0, tokens_5h / h5_lim)) if h5_lim > 0 else 0.0
    used_week = max(0.0, min(1.0, tokens_week / wk_lim)) if wk_lim > 0 else 0.0

    resets_5h = None
    if oldest_5h is not None:
        resets_5h = (oldest_5h + timedelta(hours=5)).astimezone().isoformat()

    return {
        "5h": {"used": used_5h, "resets": resets_5h, "source": "estimate"},
        "week": {"used": used_week, "resets": None, "source": "estimate"},
    }


# --------------------------------------------------------------------------- #
# collect + write
# --------------------------------------------------------------------------- #
def collect(
    now: datetime | None = None,
    *,
    agy_runner=_run_agy_usage,
    projects_dir: Path | None = None,
    db_path: Path | None = None,
    limits_path: Path | None = None,
) -> dict:
    """Build the full usage dict. ``agy_runner`` is injectable for tests."""
    if now is None:
        now = datetime.now().astimezone()
    if projects_dir is None:
        projects_dir = CLAUDE_PROJECTS
    if db_path is None:
        db_path = USAGE_DB
    if limits_path is None:
        limits_path = LIMITS_FILE

    errors: list[str] = []
    providers: dict[str, dict] = {}

    # --- Claude (estimate) ---
    limits = _load_limits(limits_path)
    try:
        providers["claude"] = estimate_claude(now, projects_dir, db_path, limits)
    except Exception as e:  # noqa: BLE001
        errors.append(f"claude estimate: {e}")
        providers["claude"] = {"5h": None, "week": None}

    # --- Gemini + agy (official, from `agy usage`) ---
    agy_providers: dict[str, dict] = {}
    try:
        text = agy_runner()
        agy_providers, agy_errors = parse_agy_output(text)
        errors.extend(agy_errors)
    except FileNotFoundError:
        errors.append("agy usage: command not found")
    except subprocess.TimeoutExpired:
        errors.append("agy usage: timed out")
    except Exception as e:  # noqa: BLE001
        errors.append(f"agy usage: {e}")

    for provider in ("gemini", "agy"):
        providers[provider] = {}
        for window in ("5h", "week"):
            bar = agy_providers.get(provider, {}).get(window)
            if bar is None:
                errors.append(f"agy usage: missing {provider}/{window} row")
                providers[provider][window] = None
            else:
                providers[provider][window] = bar

    return {
        "updated": now.isoformat(),
        "providers": providers,
        "errors": errors,
    }


def write_usage(data: dict, path: Path = USAGE_JSON) -> None:
    """Atomically write usage.json (temp file + os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Hambe usage collector")
    p.add_argument("--once", action="store_true", help="one pass, then exit")
    p.add_argument("--stdout", action="store_true", help="print JSON instead of writing it")
    p.add_argument("--interval", type=int, default=LOOP_SECONDS, help="loop interval seconds")
    args = p.parse_args(argv)

    def do_pass() -> None:
        data = collect()
        if args.stdout:
            print(json.dumps(data, indent=2))
        else:
            write_usage(data)

    if args.once:
        do_pass()
        return 0
    while True:
        try:
            do_pass()
        except KeyboardInterrupt:
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"usaged: {e}", file=sys.stderr)
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())