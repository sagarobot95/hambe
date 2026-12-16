#!/usr/bin/env python3
"""PreToolUse hook: stop Hambe's own tools from bypassing hambe-delegate or forging a grant.

Blocks (exit 2, reason on stderr, which Claude Code shows to the model):
  - Bash commands that run a cloud CLI (claude, agy, gemini) or touch Hambe's state, hooks or
    config, or set API-key variables;
  - Edit/Write to Hambe's state dir, hooks, delegate code, config, plugin, or any hambe.yaml.
This stops mistakes by the model; it isn't a sandbox against a hostile local process.
"""
import json
import os
import re
import sys
from pathlib import Path

HAMBE_DIR = Path(os.environ.get("HAMBE_DIR") or Path(__file__).resolve().parents[1]).resolve()
STATE = Path(os.environ.get("HAMBE_STATE") or Path.home() / ".local" / "state" / "hambe").resolve()
PROTECTED_DIRS = [STATE, HAMBE_DIR / "hooks", HAMBE_DIR / "delegate", HAMBE_DIR / "config",
                  HAMBE_DIR / "cc", HAMBE_DIR / "bin"]

sys.path.insert(0, str(HAMBE_DIR / "delegate"))
from common import active_grant  # noqa: E402

# Fetching web content to answer a question is web search by another name: it needs /delulu.
# Package managers and git (git, pip, apt, npm, colcon, docker pull) aren't matched, so builds still work.
WEB_FETCH = re.compile(
    r"(^|[;&|`(\s])(curl|wget|aria2c|lynx|w3m|links|elinks|http|https|xh|ncat|nc|telnet)(\s|$)"
    r"|\b(urllib\.request|urlopen|requests\.(get|post|request|Session)|httpx|aiohttp|http\.client|"
    r"socket\.create_connection|fetch\(|axios|got\(|node-fetch|Invoke-WebRequest)")

CLOUD_CLI = re.compile(r"""(^|[;&|`(\s"'])(env\s+[^;&|]*\s)?(claude|agy|gemini|antigravity)(\s|$)""")
# Commit/tag messages may mention "agy usage" or "curl": drop them before matching, unless the message runs
# something itself ($(...) or backticks), which stays visible to the checks.
MESSAGE_ARG = re.compile(r"""(?:^|\s)(?:-m|--message)(?:=|\s*)("(?:\\.|[^"\\])*"|'[^']*')""")


def strip_messages(cmd):
    return MESSAGE_ARG.sub(lambda m: m.group(0) if ("$(" in m.group(1) or "`" in m.group(1)) else " -m MSG", cmd)


FORBIDDEN_TEXT = [str(STATE), ".local/state/hambe", "grant.json", "hambe.yaml", str(HAMBE_DIR / "hooks"),
                  str(HAMBE_DIR / "delegate"), str(HAMBE_DIR / "config"), "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                  "GOOGLE_API_KEY", "OPENAI_API_KEY"]


def protected(path_str):
    try:
        p = Path(os.path.expanduser(path_str)).resolve()
    except Exception:  # noqa: BLE001
        return False
    if p.name == "hambe.yaml":
        return True
    return any(p == d or d in p.parents for d in PROTECTED_DIRS)


def block(reason):
    print(f"[hambe guard] {reason}", file=sys.stderr)
    return 2


def main():
    try:
        d = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return 0
    tool, ti = d.get("tool_name", ""), d.get("tool_input") or {}
    if tool == "Bash":
        cmd = ti.get("command", "")
        code = strip_messages(cmd)
        if CLOUD_CLI.search(code):
            return block("Cloud CLIs can't be run from Bash. Use the hambe-delegate tools (delegate, web_search).")
        for t in FORBIDDEN_TEXT:
            if t in cmd:
                return block(f"This command touches a protected Hambe path or secret ({t!r}).")
        if WEB_FETCH.search(code) and not active_grant():
            return block("Fetching from the internet needs /delulu (it's web search by another route). "
                         "Don't retry another way: answer from local knowledge and say it may be out of date, "
                         "or tell the user to resend their message starting with /delulu. "
                         "If this is a build download, ask the user to run it or resend with /delulu.")
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        if path and protected(path):
            return block(f"{path} is protected: Hambe's own config, hooks, state and hambe.yaml are user-only.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
