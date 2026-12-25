"""hambe.yaml (per-project builder assignments) and the pending /implement questions.

Only hooks call save_assignments(): the model's tools are denied write access to hambe.yaml.
"""
import os
import re
import time
from pathlib import Path

import yaml

from common import STATE, load_json, session_id, write_json

PENDING_FILE = Path(os.environ.get("HAMBE_PENDING_FILE") or STATE / "pending-assign.json")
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


def _opt(builder, model):
    if builder == "local":
        return "Local (Qwen)", "Built on this machine; nothing leaves it."
    if builder == "claude":
        return (f"Claude {model.capitalize()}" if model else "Claude",
                "Claude Pro subscription (claude -p); this module's files are sent to Anthropic.")
    pool = "Claude/GPT pool" if (model or "").startswith(("claude", "gpt")) else "Gemini pool"
    return (f"agy · {model}" if model else "agy",
            f"Antigravity, Google quota ({pool}); this module's files are sent to Google.")


def options_for(sugg):
    """Up to 4 choices: the suggestion (exact model) first, then the strongest useful alternatives."""
    rec = (sugg["builder"], sugg.get("model") if sugg["builder"] != "local" else None)
    tier = sugg.get("tier", "balanced")
    alt_claude = "opus" if (rec != ("claude", "opus") and (tier == "deep" or rec[0] == "claude")) else "sonnet"
    agy_opt = (sugg.get("options") or {}).get("agy")
    if rec[0] == "agy":   # offer the other agy family too (Gemini <-> Claude-on-agy)
        agy_opt = "claude-opus-5-5-medium" if not (rec[1] or "").startswith("claude") else "gemini-4-hydrogen-medium"
    cands = [rec, ("local", None), ("claude", alt_claude), ("agy", agy_opt or "gemini-4-hydrogen-medium")]
    seen, out = set(), []
    for i, (b, m) in enumerate(cands):
        if (b, m) in seen:
            continue
        seen.add((b, m))
        label, desc = _opt(b, m)
        out.append({"label": label + (" (Recommended)" if i == 0 else ""), "description": desc})
    return out[:4]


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


MODEL_RX = re.compile(r"\b(opus|sonnet|haiku|gemini-[\w.-]+|claude-[\w.-]+|gpt-[\w.-]+)\b")


def parse_choice(answer, suggestion=None):
    """'Claude Opus' -> ('claude', 'opus'); 'agy · claude-opus-5-5-medium' -> ('agy', that model);
    'Local (Qwen) (Recommended)' -> ('local', None). None if unclear."""
    a = (answer or "").strip().lower()
    if not a:
        return None
    if a in ("accept", "recommended", "ok", "yes") and suggestion:
        return suggestion["builder"], suggestion.get("model")
    if re.search(r"\b(agy|antigravity|gemini|gpt)\b", a):        # agy first: its labels contain "claude-..." too
        builder = "agy"
    elif re.search(r"\bclaude\b", a):
        builder = "claude"
    elif re.search(r"\b(local|qwen|colibri)\b", a):
        builder = "local"
    else:
        return None
    if builder == "local":
        return "local", None
    m = MODEL_RX.search(a)
    model = m.group(1) if m else None
    fam = re.search(r"\b(neon|carbon|hydrogen|orchestrator)\b(?:\s+(low|medium|high|xhigh))?", a)
    if builder == "agy" and model is None and fam:
        model = ("gemini-pro-orchestrator" if fam.group(1) == "orchestrator"
                 else f"gemini-4-{fam.group(1)}-{fam.group(2) or ('high' if fam.group(1) == 'carbon' else 'medium')}")
    if builder == "agy" and model in ("opus", "sonnet", "haiku"):
        model = f"claude-{model}-5-5-medium"
    if builder == "claude" and model and not model in ("opus", "sonnet", "haiku"):
        model = next((x for x in ("opus", "sonnet", "haiku") if x in model), None)
    if model is None and suggestion and suggestion.get("builder") == builder:
        model = suggestion.get("model")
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
