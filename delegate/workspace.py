"""Task workspaces: runs/<task-id>/ with task.json and one file per step. Stdlib only."""
import json
import re
import secrets
import time
from pathlib import Path

from common import RUNS_DIR, load_json, write_json


def _slug(s, n=40):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:n].strip("-") or "task"


def new_task(goal):
    tid = f"{time.strftime('%Y-%m-%d')}-{_slug(goal)}-{secrets.token_hex(2)}"
    d = RUNS_DIR / tid
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "task.json", {"id": tid, "goal": goal, "created": time.time(), "status": "open", "steps": []})
    return tid


def task_dir(tid):
    d = (RUNS_DIR / tid).resolve()
    if RUNS_DIR.resolve() not in d.parents or not (d / "task.json").exists():
        raise ValueError(f"unknown task_id {tid!r}")
    return d


def record_step(tid, step, provider, model, prompt, result):
    d = task_dir(tid)
    t = load_json(d / "task.json", {})
    n = len(t.get("steps", [])) + 1
    name = f"{n:02d}-{_slug(step or provider, 30)}"
    ext = ".json" if result.get("text", "").lstrip().startswith(("{", "[")) else ".md"
    (d / f"{name}{ext}").write_text(result.get("text", "") or "")
    (d / f"{name}.prompt.txt").write_text(prompt)
    t.setdefault("steps", []).append({
        "n": n, "step": step, "provider": provider, "model": model, "ok": result.get("ok"),
        "error": result.get("error"), "output": f"{name}{ext}", "usage": result.get("usage"),
        "latency_s": round(result.get("latency_s", 0), 2), "ts": time.time()})
    write_json(d / "task.json", t)
    return str(d / f"{name}{ext}")


def summary(tid):
    return json.dumps(load_json(task_dir(tid) / "task.json", {}), indent=1)
