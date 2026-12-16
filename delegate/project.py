"""hambe.yaml (per-project builder assignments) and the pending /implement questions.

Only hooks call save_assignments(): the model's tools are denied write access to hambe.yaml.
"""
import re
import time
from pathlib import Path

import yaml

from common import STATE, load_json, session_id, write_json

PENDING_FILE = STATE / "pending-assign.json"
YAML_NAME = "hambe.yaml"
QUESTION_RX = re.compile(r"module\s+«([a-z0-9_]+)»")


def yaml_path(project_dir):
    return Path(project_dir).expanduser().resolve() / YAML_NAME


def load(project_dir):
    p = yaml_path(project_dir)
    if not p.exists():
        return {"default": "local", "modules": {}}
    data = yaml.safe_load(p.read_text()) or {}
    data.setdefault("default", "local")
    data.setdefault("modules", {})
    return data


def question_text(mod, sugg):
    where = f" ({mod['path']})" if mod.get("path") else ""
    return f"Who builds module «{mod['id']}»{where}? Suggested: {sugg['builder']}, because {sugg['reason']}."


def options_for(sugg):
    labels = {"local": ("Local (Qwen)", "Built on this machine; nothing leaves it."),
              "claude": ("Claude", "Claude Pro subscription via claude -p (needs this module's files sent to Claude)."),
              "agy": ("agy", "Antigravity (Gemini) subscription (needs this module's files sent to Google).")}
    order = [sugg["builder"]] + [b for b in ("local", "claude", "agy") if b != sugg["builder"]]
    out = []
    for i, b in enumerate(order):
        label, desc = labels[b]
        if b != "local" and sugg.get("model") and i == 0:
            desc += f" Model: {sugg['model']}."
        out.append({"label": label + (" (Recommended)" if i == 0 else ""), "description": desc})
    return out


def write_pending(project_dir, plan_path, phash, modules):
    """modules: [{id, name, path, suggestion}]"""
    write_json(PENDING_FILE, {"session": session_id(), "created": time.time(),
                              "project_dir": str(Path(project_dir).expanduser().resolve()),
                              "plan": str(plan_path), "plan_hash": phash,
                              "modules": {m["id"]: {"name": m["name"], "path": m.get("path"),
                                                    "suggestion": m["suggestion"]} for m in modules}})


def read_pending():
    p = load_json(PENDING_FILE, None)
    if not p or p.get("session") != session_id():
        return None
    return p


def parse_choice(answer, suggestion=None):
    """'Claude (Recommended)' -> ('claude', model); 'agy gemini-4-carbon-high' -> ('agy', that model). None if unclear."""
    a = (answer or "").strip().lower()
    if not a:
        return None
    if a in ("accept", "recommended", "ok", "yes") and suggestion:
        return suggestion["builder"], suggestion.get("model")
    builder = None
    for b, words in (("local", ("local", "qwen", "colibri")), ("claude", ("claude",)), ("agy", ("agy", "gemini", "antigravity"))):
        if any(re.search(rf"\b{w}\b", a) for w in words):
            builder = b
            break
    if builder is None:
        return None
    model = None
    m = re.search(r"\b(opus|sonnet|haiku|gemini-[\w.-]+|claude-[\w.-]+)\b", a)
    if m and builder != "local":
        model = m.group(1)
        if builder == "agy" and model in ("opus", "sonnet", "haiku"):
            model = f"claude-{model}-5-5-medium"
        if builder == "claude" and model.startswith("gemini"):
            model = None
    elif builder != "local" and suggestion and suggestion.get("builder") == builder:
        model = suggestion.get("model")
    if builder == "agy" and m is None and "gemini" in a and model is None:
        model = (suggestion or {}).get("model") if (suggestion or {}).get("builder") == "agy" else None
    return builder, model


def save_assignments(choices, source):
    """choices: {module_id: (builder, model)}. Uses the pending /implement state. Returns (path, applied, skipped)."""
    pend = read_pending()
    if not pend:
        return None, {}, list(choices)
    data = load(pend["project_dir"])
    applied, skipped = {}, []
    for mid, (builder, model) in choices.items():
        info = pend["modules"].get(mid)
        if not info:
            skipped.append(mid)
            continue
        entry = {"builder": builder}
        if info.get("path"):
            entry["path"] = info["path"]
        if model and builder != "local":
            entry["model"] = model
        if builder != "local":
            entry["fallback"] = "local"
        entry["suggested"] = info["suggestion"]["builder"]
        data["modules"][mid] = entry
        applied[mid] = entry
    if applied:
        data["plan"] = pend["plan"]
        data["plan_hash"] = pend["plan_hash"]
        data["approved_by"] = "user"
        data["approved_via"] = source
        data["approved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        header = ("# Written by Hambe from YOUR answers (/implement or /assign). The model cannot edit this file.\n"
                  "# You can edit it by hand. builder: local | claude | agy. A cloud builder here is a standing\n"
                  "# grant for that module's files only; the secret scanner still checks everything sent.\n")
        yaml_path(pend["project_dir"]).write_text(header + yaml.safe_dump(data, sort_keys=False))
        import memory
        memory.record(pend["project_dir"], "assigned", via=source,
                      modules={m: e["builder"] for m, e in applied.items()})
    return yaml_path(pend["project_dir"]), applied, skipped
