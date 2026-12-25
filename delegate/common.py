"""Shared paths, config and the /delulu grant for hambe-delegate and its hooks. Stdlib only."""
import hashlib
import json
import os
import time
from pathlib import Path

HAMBE_DIR = Path(os.environ.get("HAMBE_DIR") or Path(__file__).resolve().parents[1])
STATE = Path(os.environ.get("HAMBE_STATE") or Path.home() / ".local" / "state" / "hambe")
# The Hambe app runs several conversations at once: each gets its own grant (pi/bridge.py sets the variable).
GRANT_FILE = Path(os.environ.get("HAMBE_GRANT_FILE") or STATE / "grant.json")
QUOTA_FILE = STATE / "quota.json"
RUNS_DIR = Path(os.environ.get("HAMBE_RUNS") or HAMBE_DIR / "runs")
GRANT_MAX_AGE_S = 12 * 3600  # a grant never outlives a long working session

# Environment passed to delegate CLIs: an allowlist, so no API-key variable can ever reach them.
ENV_ALLOW = ("HOME", "PATH", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "TMPDIR", "XDG_RUNTIME_DIR")


def clean_env(extra=None):
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    env.update(extra or {})
    return env


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except Exception:  # noqa: BLE001
        return default


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def config(name):
    return load_json(HAMBE_DIR / "config" / f"{name}.json", {})


# ---------- /delulu grant ----------

def session_id():
    """Hambe's own session ID, set by bin/hambe and inherited by hooks and the MCP server."""
    return os.environ.get("HAMBE_SESSION", "")


def write_grant(prompt, claude_session=""):
    write_json(GRANT_FILE, {
        "session": session_id(), "claude_session": claude_session, "ts": time.time(),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    })


def revoke_grant():
    try:
        GRANT_FILE.unlink()
    except FileNotFoundError:
        pass


def active_grant():
    """The current /delulu grant, or None. It must belong to this Hambe session and be fresh."""
    g = load_json(GRANT_FILE, None)
    if not g:
        return None
    if session_id() and g.get("session") != session_id():
        return None
    if time.time() - g.get("ts", 0) > GRANT_MAX_AGE_S:
        return None
    return g


def public_project(cwd=None):
    """True when the working directory is inside a project listed in config/policy.json public_projects."""
    cwd = Path(cwd or os.getcwd()).resolve()
    for p in config("policy").get("public_projects", []):
        p = Path(os.path.expanduser(p)).resolve()
        if cwd == p or p in cwd.parents:
            return True
    return False
