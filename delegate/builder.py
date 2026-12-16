"""Build one plan module with its assigned builder.

local : Hambe (Qwen) builds it itself in a git worktree; this module only prepares the worktree and brief.
claude/agy : the cloud model gets NO file tools. It receives (scanned) the module's plan section, the shared
             plan text and the module's current files inside the prompt, runs in an empty directory, and returns
             whole files as JSON. Hambe writes back only files inside the module's path, in the worktree.
Integration (tests, merge) is always local and is done by Hambe afterwards.
"""
import fnmatch
import json
import re
import subprocess
import tempfile
from pathlib import Path

import plan as planlib
import memory
import project
from common import active_grant, config

MAX_CONTEXT_BYTES = 150_000
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "build", "install", "log", "dist"}

FILES_SCHEMA = {
    "type": "object",
    "properties": {
        "files": {"type": "array", "items": {"type": "object", "properties": {
            "path": {"type": "string", "description": "path relative to the project root"},
            "content": {"type": "string", "description": "the complete new file content"}},
            "required": ["path", "content"]}},
        "notes": {"type": "string", "description": "what you built, assumptions, anything the integrator must do"},
    },
    "required": ["files", "notes"],
}

BUILD_SYSTEM = ("You are a senior engineer building ONE module of a larger project for a local integrator. "
                "You have no tools: everything you may use is in the prompt. Return the complete content of every "
                "file you create or change (never diffs, never placeholders), only inside the module's path, as the "
                "JSON object requested. Include tests for the module if the plan asks for them and they live under "
                "the module's path. Follow the plan's ground rules exactly.")


class BuildError(Exception):
    pass


def _git(cwd, *args, check=True):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise BuildError(f"git {' '.join(args)} failed: {p.stderr.strip()[:300]}")
    return p.stdout.strip()


def resolve(project_dir, module_id, via=None):
    """-> (builder, model, entry, reason). Raises BuildError if not allowed."""
    data = project.load(project_dir)
    entry = data["modules"].get(module_id)
    if entry is None:
        raise BuildError(f"module '{module_id}' is not in hambe.yaml. Run /implement <plan.md> first "
                         f"(known: {', '.join(data['modules']) or 'none'}).")
    assigned = entry.get("builder", data.get("default", "local"))
    builder = via or assigned
    if builder not in ("local", "claude", "agy"):
        raise BuildError(f"unknown builder '{builder}' (use local, claude or agy)")
    if builder == "local":
        return "local", None, entry, "local build" + (" (override)" if via and via != assigned else "")
    if builder == assigned:
        reason = "assigned in hambe.yaml by the user (standing grant for this module's files)"
    elif active_grant():
        reason = "override to a cloud builder allowed by /delulu for this message"
    else:
        raise BuildError(f"module '{module_id}' is assigned to {assigned}; switching it to {builder} sends its files "
                         f"to the cloud, which needs your message to start with /delulu (or change it via /implement).")
    model = entry.get("model") if builder == assigned else None
    if not model:
        import modelpick
        entry_pick, _why = modelpick.pick(builder, "balanced")
        model = entry_pick["model"] if entry_pick else {"claude": "sonnet", "agy": "claude-sonnet-5-5-medium"}[builder]
    return builder, model, entry, reason


def worktree(project_dir, module_id):
    root = Path(project_dir).expanduser().resolve()
    if _git(root, "rev-parse", "--is-inside-work-tree", check=False) != "true":
        raise BuildError(f"{root} is not a git repository. Module builds use git worktrees so every builder's "
                         f"changes stay separate and reviewable. Run `git init && git add -A && git commit -m init` "
                         f"there first (Hambe will not do that for you).")
    top = Path(_git(root, "rev-parse", "--show-toplevel"))
    if not _git(top, "rev-parse", "--verify", "-q", "HEAD", check=False):
        raise BuildError("the repository has no commits yet; make a first commit so worktrees have a base.")
    branch = f"hambe/{module_id}"
    wt = top.parent / ".hambe-worktrees" / f"{top.name}-{module_id}"
    if not wt.exists():
        exists = _git(top, "rev-parse", "--verify", "-q", branch, check=False)
        args = ["worktree", "add", str(wt), branch] if exists else ["worktree", "add", "-b", branch, str(wt)]
        _git(top, *args)
    dirty = bool(_git(top, "status", "--porcelain", check=False))
    return wt, branch, dirty


def _module_files(wt, rel_path):
    if not rel_path:
        return []
    base = wt / rel_path.rstrip("/")
    files = [base] if base.is_file() else ([p for p in base.rglob("*") if p.is_file()
                                            and not (set(p.relative_to(wt).parts) & SKIP_DIRS)] if base.is_dir() else [])
    return sorted(files)


def _interface_files(wt, globs):
    out = []
    for g in globs or []:
        out += [p for p in wt.glob(g) if p.is_file()]
    return sorted(set(out))


def _shared_plan_text(plan_text, module_id):
    """The plan minus the OTHER modules' sections (each cloud builder sees only its own module)."""
    mods = planlib.parse_modules(plan_text)
    text = plan_text
    for m in mods:
        if m["id"] != module_id and m["section"]:
            shared = planlib.interface_parts(m["section"])
            stub = f"(Module «{m['id']}» – {m['name']}: built separately; its code is not shown."
            stub += (" Its shared interfaces, which your module must match exactly:)\n\n" + shared) if shared else ")"
            text = text.replace(m["section"], stub)
    return text


def in_scope(rel, module_path):
    rel = rel.lstrip("./")
    mp = (module_path or "").strip("/").lstrip("./")
    if not mp or ".." in Path(rel).parts or rel.startswith("/"):
        return False
    return rel == mp or rel.startswith(mp + "/") or fnmatch.fnmatch(rel, mp)


def cloud_prompt(project_dir, module_id, entry, wt):
    data = project.load(project_dir)
    plan_path = Path(data.get("plan") or "")
    if not plan_path.is_file():
        raise BuildError(f"plan file not found: {plan_path}")
    plan_text = plan_path.read_text()
    mod = next((m for m in planlib.parse_modules(plan_text) if m["id"] == module_id), None)
    if not mod:
        raise BuildError(f"module '{module_id}' is no longer in {plan_path}; run /implement again.")
    files = [(p, "module") for p in _module_files(wt, entry.get("path"))]
    files += [(p, "interface") for p in _interface_files(wt, data.get("interfaces")) if p not in dict(files)]
    parts, total = [], 0
    for p, kind in files:
        b = p.read_bytes()
        if b"\0" in b[:2000]:
            continue
        total += len(b)
        if total > MAX_CONTEXT_BYTES:
            raise BuildError(f"module context is over {MAX_CONTEXT_BYTES // 1000} kB; split the module or build it locally.")
        parts.append((str(p.relative_to(wt)), kind, b.decode("utf-8", errors="replace")))
    prompt = [f"# Build module «{module_id}»: {mod['name']}",
              f"Module path (you may only write inside it): {entry.get('path')}",
              "", "## The plan (other modules are hidden)", _shared_plan_text(plan_text, module_id), "",
              "## Current files"]
    if not parts:
        prompt.append("(none yet: create them)")
    for rel, kind, txt in parts:
        prompt += [f"### {rel} ({kind}{', read-only' if kind == 'interface' else ''})", "```", txt, "```"]
    lessons = memory.brief(" ".join([mod["name"], entry.get("path") or "", mod["section"]]))
    if lessons:
        prompt += ["", lessons]
    prompt += ["", "Return JSON {files:[{path, content}], notes}. Paths relative to the project root, inside the "
                   "module path only."]
    return "\n".join(prompt), [(rel, txt) for rel, _k, txt in parts]


def apply_files(wt, module_path, files):
    written, rejected = [], []
    for f in files:
        rel = str(f.get("path", "")).strip()
        if not in_scope(rel, module_path):
            rejected.append(rel)
            continue
        dst = (wt / rel.lstrip("./")).resolve()
        if not str(dst).startswith(str(wt.resolve()) + "/"):
            rejected.append(rel)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(f.get("content", ""))
        written.append(rel)
    return written, rejected


def empty_cwd():
    return tempfile.mkdtemp(prefix="hambe-build-")


def parse_files_json(text):
    try:
        d = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise BuildError("the builder did not return JSON")
        d = json.loads(m.group(0))
    if not isinstance(d.get("files"), list):
        raise BuildError("the builder's JSON has no 'files' list")
    return d
