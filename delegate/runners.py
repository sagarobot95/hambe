"""Headless runners for the cloud CLIs. Subscription logins only: each runs with an allowlisted
environment (common.clean_env), so no API key can reach it. Stdlib only.

Each returns: {ok, text, error, quota_hit, usage: {...}, latency_s, raw}
"""
import json
import re
import subprocess
import time
from pathlib import Path

from common import clean_env

QUOTA_RX = re.compile(r"(?i)(usage limit|rate.?limit|quota|limit (reached|exceeded)|too many requests|resource.?exhausted|429)")

LEAN_SYSTEM = ("You are a precise expert assistant working for a local orchestrator. Answer only what is asked, "
               "in the requested format. No preamble.")


def _run(cmd, cwd, timeout):
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=clean_env(), capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr, time.time() - t
    except subprocess.TimeoutExpired:
        return -1, "", f"timed out after {timeout}s", time.time() - t
    except FileNotFoundError as e:
        return -2, "", f"CLI not found: {e}", time.time() - t


def run_claude(prompt, model="sonnet", cwd=".", system=None, json_schema=None, allow_edits=False, timeout=900):
    """claude -p in lean mode: no user settings, no MCP, no session persistence, minimal system prompt.
    allow_edits=True gives it Read/Edit/Write/Glob/Grep inside cwd only (for module builds)."""
    cmd = ["claude", "-p", "--model", model, "--output-format", "json",
           "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--system-prompt", system or LEAN_SYSTEM]
    if allow_edits:
        cmd += ["--tools", "Read,Edit,Write,Glob,Grep", "--permission-mode", "acceptEdits"]
    else:
        cmd += ["--tools", ""]
    if json_schema:
        cmd += ["--json-schema", json.dumps(json_schema)]
    cmd += ["--", prompt]
    rc, out, err, dt = _run(cmd, cwd, timeout)
    try:
        d = json.loads(out)
    except Exception:  # noqa: BLE001
        msg = (err or out or f"exit {rc}").strip()[:1000]
        return {"ok": False, "text": "", "error": msg, "quota_hit": bool(QUOTA_RX.search(msg)),
                "usage": {}, "latency_s": dt, "raw": None}
    u = d.get("usage") or {}
    text = d.get("result") or ""
    if json_schema and d.get("structured_output") is not None:
        text = json.dumps(d["structured_output"])
    ok = not d.get("is_error") and d.get("subtype") == "success"
    error = "" if ok else (text or d.get("subtype") or "error")[:1000]
    return {
        "ok": ok, "text": text, "error": error, "quota_hit": (not ok) and bool(QUOTA_RX.search(error)),
        "usage": {"tokens_in": u.get("input_tokens", 0), "tokens_out": u.get("output_tokens", 0),
                  "tokens_cache_read": u.get("cache_read_input_tokens", 0),
                  "tokens_cache_write": u.get("cache_creation_input_tokens", 0),
                  "tokens_thinking": (u.get("output_tokens_details") or {}).get("thinking_tokens", 0),
                  "notional_cost": d.get("total_cost_usd", 0.0)},
        "latency_s": dt, "raw": {k: d.get(k) for k in ("subtype", "num_turns", "duration_ms", "ttft_ms")},
    }


NO_TOOLS = ("Answer directly from your own knowledge and the text below. Do not use any tools, do not run "
            "commands, do not create or edit files.\n\n")


def run_agy(prompt, model="gemini-4-neon-low", cwd=".", mode="plan", json_schema=None, timeout=900, no_tools=True):
    """agy print mode. mode=plan is read-only; accept-edits lets it change files inside cwd (module builds)."""
    # No --disable-slash-commands: agy ignores --mode plan when it is set ("--mode plan has no effect while slash
    # command expansion is disabled"), so plan mode would silently not be read-only. Instead, never let a prompt
    # start with "/" (that is what would be expanded as a slash command).
    if prompt.lstrip().startswith("/"):
        prompt = "Task: " + prompt.lstrip()
    if no_tools:   # in plan mode a denied tool call can end the turn with no output
        prompt = NO_TOOLS + prompt
    cmd = ["agy", "--model", model, "--mode", mode, "--output-format", "json"]
    if json_schema:
        cmd += ["--json-schema", json.dumps(json_schema)]
    cmd += [f"-p={prompt}"]
    rc, out, err, dt = _run(cmd, cwd, timeout)
    try:
        d = json.loads(out)
    except Exception:  # noqa: BLE001
        msg = (err or out or f"exit {rc}").strip()[:1000]
        return {"ok": False, "text": "", "error": msg, "quota_hit": bool(QUOTA_RX.search(msg)),
                "usage": {}, "latency_s": dt, "raw": None}
    u = d.get("usage") or {}
    ok = d.get("status") == "SUCCESS"
    text = d.get("response") or ""
    if json_schema and d.get("structured_output") is not None:   # the clean, schema-checked answer
        text = json.dumps(d["structured_output"])
    error = "" if ok else (d.get("error") or text or d.get("status") or "error")
    if not isinstance(error, str):
        error = json.dumps(error)
    return {
        "ok": ok, "text": text.strip(), "error": error[:1000], "quota_hit": (not ok) and bool(QUOTA_RX.search(error)),
        "usage": {"tokens_in": u.get("input_tokens", 0), "tokens_out": u.get("output_tokens", 0),
                  "tokens_cache_read": u.get("cache_read_tokens", 0), "tokens_cache_write": 0,
                  "tokens_thinking": u.get("thinking_tokens", 0), "notional_cost": 0.0},
        "warnings": err.strip()[:300],
        "latency_s": dt, "raw": {"status": d.get("status"), "num_turns": d.get("num_turns"),
                                 "conversation_id": d.get("conversation_id")},
    }


def scratch_dir(base):
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)
