#!/usr/bin/env python3
"""hambe-delegate: MCP server (stdio, JSON-RPC 2.0, one message per line). Stdlib only.

The only path from Hambe to cloud models. Every cloud call passes the gate:
  1. a /delulu grant for this session, or a public project;
  2. the secret/PII scanner over the prompt and every attached file;
  3. the provider's quota not marked exhausted.
"""
import json
import os
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import builder  # noqa: E402
import checks_auto  # noqa: E402
import laya  # noqa: E402
import memory  # noqa: E402
import modelpick  # noqa: E402
import parallel  # noqa: E402
import plan as planlib  # noqa: E402
import policy  # noqa: E402
import project  # noqa: E402
import runners  # noqa: E402
import stats  # noqa: E402
import usage  # noqa: E402
import workspace  # noqa: E402
from common import active_grant, config, public_project  # noqa: E402
from scanner import format_findings, scan  # noqa: E402

SERVER_INFO = {"name": "hambe-delegate", "version": "0.3.0"}
MAX_FILE_BYTES = 200_000

DEFAULTS = {"claude": "sonnet", "agy": "gemini-4-neon-low", "web_search": "gemini-4-neon-low"}

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "findings": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "url": {"type": "string"}}, "required": ["url"]}},
    },
    "required": ["answer", "sources"],
}

TOOLS = [
    {
        "name": "hambe_status",
        "description": "Show whether cloud delegation is allowed right now (/delulu grant or public project), "
                       "which providers are out of quota, and the last few delegate calls. Call this before planning to delegate.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "task_start",
        "description": "Create a task workspace (runs/<task_id>/) to hold every step's output. Returns task_id.",
        "inputSchema": {"type": "object", "properties": {"goal": {"type": "string"}}, "required": ["goal"]},
    },
    {
        "name": "delegate",
        "description": "Send a self-contained subtask to a cloud model and get its answer. Only works when the user "
                       "started their message with /delulu (or the project is public); the prompt and files are scanned "
                       "for secrets and blocked if any are found. provider: 'claude' (Claude Pro: sonnet|haiku|opus) or "
                       "'agy' (Antigravity: gemini-4-neon-low|gemini-4-carbon-medium|claude-sonnet-5-5-low|...). "
                       "Pass only what the subtask needs. Never paste the user's private code.",
        "inputSchema": {"type": "object", "properties": {
            "provider": {"type": "string", "enum": ["claude", "agy"]},
            "prompt": {"type": "string"},
            "model": {"type": "string"},
            "task_id": {"type": "string"},
            "step": {"type": "string", "description": "short step name, e.g. 'plan'"},
            "context_files": {"type": "array", "items": {"type": "string"},
                              "description": "files to attach (each scanned); e.g. a previous step's output"},
            "output_schema": {"type": "object", "description": "optional JSON schema the answer must follow"},
        }, "required": ["provider", "prompt"]},
    },
    {
        "name": "web_search",
        "description": "Search the web with Gemini (via agy, read-only) and get {answer, findings, sources}. Needs /delulu. "
                       "The query is scanned; never include private names, paths or code.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string"}, "task_id": {"type": "string"}, "model": {"type": "string"}},
            "required": ["query"]},
    },
    {
        "name": "task_summary",
        "description": "Show a task's record: steps, who did each, outputs, tokens.",
        "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
    },
    {
        "name": "implement_analyze",
        "description": "Step 1 of /implement. Reads a plan.md, finds its modules and suggests a builder for each "
                       "(local / claude / agy) with a reason (rules + Laya + current usage). Returns the modules and "
                       "READY-MADE AskUserQuestion questions: pass them to AskUserQuestion VERBATIM (same question text, "
                       "max 4 per call, never fill in answers yourself). The user's answers are saved to hambe.yaml "
                       "automatically. Runs locally; no /delulu needed.",
        "inputSchema": {"type": "object", "properties": {
            "plan_path": {"type": "string"},
            "project_dir": {"type": "string", "description": "project root (default: current directory)"}},
            "required": ["plan_path"]},
    },
    {
        "name": "project_assignments",
        "description": "Show the project's hambe.yaml: which builder builds each module (as chosen by the user).",
        "inputSchema": {"type": "object", "properties": {"project_dir": {"type": "string"}}},
    },
    {
        "name": "build_module",
        "description": "Build one module with its assigned builder (from hambe.yaml), or `via` an override. Creates a "
                       "git worktree on branch hambe/<module>. local: returns the worktree and brief, then YOU build "
                       "it there. claude/agy: sends the module (scanned) to that subscription and writes the returned "
                       "files into the worktree. Local->cloud overrides need /delulu. After any build, run the plan's "
                       "checks (plan_checks) in the worktree, then merge the branch only if they pass.",
        "inputSchema": {"type": "object", "properties": {
            "module": {"type": "string"},
            "via": {"type": "string", "enum": ["local", "claude", "agy"]},
            "project_dir": {"type": "string"},
            "task_id": {"type": "string"}}, "required": ["module"]},
    },
    {
        "name": "plan_checks",
        "description": "List the plan's 'done when' checks: shell commands to run and statements to verify. Run "
                       "every command yourself (Bash) and report real output; never claim a check passed without running it.",
        "inputSchema": {"type": "object", "properties": {"plan_path": {"type": "string"},
                                                         "project_dir": {"type": "string"}}},
    },
    {
        "name": "lesson_propose",
        "description": "Propose a short, general lesson learned from a review or a failed check (e.g. a platform "
                       "gotcha), so future builds avoid the mistake. It is NOT used until the user approves it with "
                       "/lessons approve <id>. One concrete rule per lesson; no project secrets, paths or names.",
        "inputSchema": {"type": "object", "properties": {
            "text": {"type": "string"},
            "topics": {"type": "array", "items": {"type": "string"},
                       "description": "from: gnome, systemd, shell, python, testing, javascript, ros2, px4, docker, cuda, git, web"}},
            "required": ["text"]},
    },
    {
        "name": "project_memory",
        "description": "Show this project's memory: the user's notes, recent history (assignments, builds and their "
                       "results) and the approved lessons relevant to it. Read it when starting work on a project.",
        "inputSchema": {"type": "object", "properties": {"project_dir": {"type": "string"}}},
    },
    {
        "name": "run_check",
        "description": "Run a REAL check and return its verdict and evidence. kind='gnome_extension': loads the "
                       "extension dir in a throwaway headless GNOME Shell (own session and settings) and reports "
                       "ACTIVE or the JS error. kind='script': runs an install/uninstall script in a sandbox (read-only "
                       "filesystem, fake HOME, no network, stub gsettings/systemctl) and shows every action it would "
                       "take plus problems; pass then=[uninstall.sh] to check it restores the original state. "
                       "build_module lists the checks each module needs: run all of them before asking to merge.",
        "inputSchema": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["gnome_extension", "script"]},
            "target": {"type": "string", "description": "extension directory or script path"},
            "then": {"type": "array", "items": {"type": "string"}}}, "required": ["kind", "target"]},
    },
    {
        "name": "hambe_report",
        "description": "Hambe's track record: each builder's first-time pass rate per topic (from real checks and "
                       "the user's /verdict) and each model's success rate, speed and tokens per kind of task.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "route_task",
        "description": "Decide who should do a subtask: you (local Qwen), Claude or agy, and with which model. Call it "
                       "before every delegation and follow it. Fixed rules come first (no /delulu or anything private "
                       "-> local); only then does Laya judge how hard the task is. Local only; sends nothing.",
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string", "description": "the subtask exactly as you would send it"},
            "needs_web": {"type": "boolean", "description": "true when it needs current information from the internet"}},
            "required": ["task"]},
    },
    {
        "name": "pick_model",
        "description": "Recommend the best and most efficient cloud model for a task before delegating: Laya judges "
                       "how much reasoning it needs (light/balanced/deep); measured speed (hambe-bench, real calls) "
                       "and current quota pick the model. Returns provider, model and why. Local only; no /delulu.",
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string", "description": "a short description of the subtask"},
            "provider": {"type": "string", "enum": ["claude", "agy"], "description": "omit to consider both"}},
            "required": ["task"]},
    },
    {
        "name": "build_start",
        "description": "Start several module builds at once. Cloud modules (assigned claude/agy in hambe.yaml) build in "
                       "the background, up to max_parallel at a time, each in its own worktree; a module waits for "
                       "modules it depends on; required real checks run automatically after each build; no new builds "
                       "start after 2 failures. Local modules are NOT run here: the result lists them for you to build "
                       "one at a time with build_module while the cloud ones run. Then follow with build_status.",
        "inputSchema": {"type": "object", "properties": {
            "modules": {"type": "array", "items": {"type": "string"}, "description": "module ids; omit for all assigned"},
            "max_parallel": {"type": "integer", "minimum": 1, "maximum": 4},
            "project_dir": {"type": "string"},
            "task_id": {"type": "string"}}},
    },
    {
        "name": "build_status",
        "description": "Progress of a build_start job. Waits up to `wait` seconds for the next module to finish, then "
                       "returns every module's state and the full result (files, builder notes, check evidence) of "
                       "modules that finished since the last call.",
        "inputSchema": {"type": "object", "properties": {
            "job": {"type": "string"},
            "wait": {"type": "integer", "minimum": 0, "maximum": 300},
            "full": {"type": "boolean", "description": "repeat results already shown"}}, "required": ["job"]},
    },
]


class Refused(Exception):
    pass


def gate(texts, pool, open_in_chats=False):
    """texts: [(source, text)]. Raises Refused with a user-facing reason."""
    # HAMBE_CHAT is set by pi/bridge.py for the app's chats only: the user asked for web search there without /delulu.
    if not (active_grant() or public_project() or (open_in_chats and os.environ.get("HAMBE_CHAT") == "1")):
        raise Refused("Cloud delegation is OFF for this task. The user must start their message with /delulu "
                      "(or list the project in config/policy.json public_projects). Do the work locally, or tell "
                      "the user they can resend with /delulu.")
    findings = []
    for source, text in texts:
        findings += scan(text, source)
    if findings:
        raise Refused("Blocked by the secret/PII scanner; nothing was sent:\n" + format_findings(findings) +
                      "\nRemove or generalise these and try again, or do this part locally.")
    if usage.exhausted(pool):
        raise Refused(f"{pool} is out of quota until its reset (see hambe_status). Use another provider or do it locally.")


def _pool(provider, model):
    if provider == "agy":
        return "agy-gemini" if model.startswith("gemini") else "agy-claude"
    return "claude"


def _read_files(paths):
    out = []
    for p in paths or []:
        fp = Path(os.path.expanduser(p))
        if not fp.is_file():
            raise Refused(f"context file not found: {p}")
        data = fp.read_bytes()[:MAX_FILE_BYTES]
        out.append((fp.name, data.decode("utf-8", errors="replace")))
    return out


def _finish(provider, model, kind, prompt, res, task_id, step):
    u = res.get("usage") or {}
    usage.log_call(task_id=task_id, step=step, provider=provider, model=model, kind=kind, ok=int(res["ok"]),
                   error=res.get("error"), latency_s=round(res.get("latency_s", 0), 2), **u)
    if res.get("quota_hit"):
        usage.mark_exhausted(_pool(provider, model), reason=res.get("error", ""))
    saved = workspace.record_step(task_id, step or kind, provider, model, prompt, res) if task_id else None
    head = (f"[{provider}/{model}] {'ok' if res['ok'] else 'FAILED'} in {res.get('latency_s', 0):.1f}s, "
            f"tokens in/out {u.get('tokens_in', 0) + u.get('tokens_cache_read', 0) + u.get('tokens_cache_write', 0)}"
            f"/{u.get('tokens_out', 0)}" + (f", saved to {saved}" if saved else ""))
    body = res["text"] if res["ok"] else f"error: {res.get('error')}"
    return f"{head}\n\n{body}", not res["ok"]


def tool_hambe_status(_a):
    g = active_grant()
    return json.dumps({
        "cloud_delegation": "ALLOWED (/delulu)" if g else ("ALLOWED (public project)" if public_project() else "OFF"),
        "quota_exhausted": usage.quota_state(),
        "recent_calls": usage.recent(5),
    }, indent=1), False


def tool_task_start(a):
    return json.dumps({"task_id": workspace.new_task(a["goal"])}), False


def tool_delegate(a):
    provider = a["provider"]
    model = a.get("model")
    if not model:
        entry, _why = _pick_for(a["prompt"], provider)
        model = entry["model"] if entry else (config("models").get("defaults", {}).get(provider) or DEFAULTS[provider])
        model, _note = stats.best_model(provider, "delegate", model)
    files = _read_files(a.get("context_files"))
    gate([("prompt", a["prompt"])] + files, _pool(provider, model))
    prompt = a["prompt"]
    for name, text in files:
        prompt += f"\n\n<file name=\"{name}\">\n{text}\n</file>"
    cwd = runners.scratch_dir((workspace.task_dir(a["task_id"]) if a.get("task_id") else Path(os.environ.get(
        "TMPDIR", "/tmp")) / "hambe-scratch") / "cwd")
    if provider == "claude":
        res = runners.run_claude(prompt, model=model, cwd=cwd, json_schema=a.get("output_schema"))
    else:
        res = runners.run_agy(prompt, model=model, cwd=cwd, json_schema=a.get("output_schema"))
    return _finish(provider, model, "delegate", prompt, res, a.get("task_id"), a.get("step"))


def tool_web_search(a):
    model = a.get("model")
    if not model:
        model, _note = stats.best_model("agy", "web_search",
                                        config("models").get("defaults", {}).get("web_search") or DEFAULTS["web_search"])
    gate([("query", a["query"])], _pool("agy", model), open_in_chats=True)
    prompt = ("Search the web and answer the question below. Use current sources; prefer official docs, release "
              "pages and primary sources. Return the answer, key findings and the source URLs you used.\n\n"
              f"Question: {a['query']}")
    cwd = runners.scratch_dir((workspace.task_dir(a["task_id"]) if a.get("task_id") else Path(os.environ.get(
        "TMPDIR", "/tmp")) / "hambe-scratch") / "cwd")
    res = runners.run_agy(prompt, model=model, cwd=cwd, mode="plan", json_schema=SEARCH_SCHEMA, no_tools=False)
    return _finish("agy", model, "web_search", prompt, res, a.get("task_id"), "search")


def tool_task_summary(a):
    return workspace.summary(a["task_id"]), False


def _usage_bars():
    try:
        return (json.loads((Path.home() / ".local/state/hambe/usage.json").read_text()) or {}).get("providers") or {}
    except (OSError, ValueError):
        return {}


def tool_implement_analyze(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    pp = Path(a["plan_path"]).expanduser()
    pp = pp if pp.is_absolute() else (proj / pp)
    if not pp.is_file():
        raise Refused(f"plan not found: {pp}")
    text = pp.read_text()
    mods = planlib.parse_modules(text)
    if not mods:
        raise Refused("No modules found. Give modules their own headings, e.g. '## Module 1: Name (`path/`)', "
                      "or list them under a '## Modules' heading.")
    bars = _usage_bars()
    current = project.load(proj)
    out, laya_ok = [], True
    for m in mods:
        la = laya.decide(f"{m['name']}: {m['summary']}") if laya_ok else None
        laya_ok = la is not None
        m["suggestion"] = policy.suggest(m, la, bars)
        prev = current["modules"].get(m["id"])
        out.append({"id": m["id"], "name": m["name"], "path": m["path"], "summary": m["summary"][:160],
                    "suggested": m["suggestion"]["builder"], "model": m["suggestion"]["model"],
                    "reason": m["suggestion"]["reason"], "currently": prev.get("builder") if prev else None})
    project.write_pending(proj, pp, planlib.plan_hash(text), mods)
    qs = [{"question": project.question_text(m, m["suggestion"]), "header": m["id"][:12],
           "multiSelect": False, "options": project.options_for(m["suggestion"])} for m in mods]
    batches = [qs[i:i + 4] for i in range(0, len(qs), 4)]
    changed = current.get("plan_hash") not in (None, planlib.plan_hash(text))
    return json.dumps({
        "project_dir": str(proj), "plan": str(pp), "laya": "used" if laya_ok else "unavailable (rules only)",
        "plan_changed_since_last_assignment": changed, "modules": out,
        "next": "Show the user a short table (module, path, suggestion, reason). Then call AskUserQuestion once per "
                "batch below with the questions EXACTLY as given. Do not answer them yourself. If the answers are "
                "not saved, tell the user they can type: /assign <module>=<local|claude|agy> ... or /assign accept",
        "ask_user_question_batches": batches}, indent=1), False


def tool_project_assignments(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    p = project.yaml_path(proj)
    return (p.read_text() if p.exists() else f"No hambe.yaml in {proj}. Run /implement <plan.md> first."), False


def tool_plan_checks(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    pp = a.get("plan_path") or project.load(proj).get("plan")
    if not pp or not Path(pp).is_file():
        raise Refused("plan not found; pass plan_path")
    return json.dumps(planlib.parse_checks(Path(pp).read_text()), indent=1), False


def tool_build_module(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    mid = a["module"]
    try:
        b, model, entry, reason = builder.resolve(proj, mid, a.get("via"))
        wt, branch, dirty = builder.worktree(proj, mid)
    except builder.BuildError as e:
        raise Refused(str(e))
    note = (" NOTE: the main checkout has uncommitted changes; the worktree starts from the last commit, so "
            "commit first if the module depends on them.") if dirty else ""
    if b == "local":
        data = project.load(proj)
        sec = next((m["section"] for m in planlib.parse_modules(Path(data["plan"]).read_text()) if m["id"] == mid), "")
        memory.record(proj, "build", module=mid, builder="local", model=None, ok=None, worktree=str(wt),
                      path=entry.get("path"), topics=memory.topics_of(" ".join([mid, entry.get("path") or "", sec])))
        extra = memory.brief(" ".join([mid, entry.get("path") or "", sec]))
        pnotes = memory.notes(proj)
        sec += ("\n\n" + extra if extra else "") + (f"\n\n## Project notes (from the user)\n{pnotes}" if pnotes else "")
        return (f"Local build of «{mid}» ({reason}). Work ONLY in the worktree {wt} (branch {branch}), inside "
                f"{entry.get('path')}. When done, run plan_checks, the project's tests and the required real "
                f"checks there, show the real output, then ask the user before merging {branch}.{note}\n\n"
                f"{checks_auto.required_text(wt, entry.get('path'), sec)}\n\n## Module plan\n{sec}"), False
    text, is_err = _cloud_build(proj, mid, b, model, entry, reason, wt, branch, a.get("task_id"))
    return text + (note if not is_err else ""), is_err


_REC_LOCK = threading.Lock()


def _record(proj, event, **f):
    with _REC_LOCK:
        memory.record(proj, event, **f)


def _cloud_prompt_checked(proj, mid, b, model, entry, wt):
    """The scanned cloud prompt; raises Refused if the scanner or the quota says no (nothing sent)."""
    try:
        prompt, ctx = builder.cloud_prompt(proj, mid, entry, wt)
    except builder.BuildError as e:
        raise Refused(str(e))
    findings = []
    for name, txt in [("prompt", prompt)] + ctx:
        findings += scan(txt, name)
    if findings:
        raise Refused("Blocked by the secret/PII scanner; nothing was sent:\n" + format_findings(findings) +
                      "\nRemove these from the module/plan, or build it locally (via local).")
    pool = _pool(b, model)
    if usage.exhausted(pool):
        raise Refused(f"{pool} is out of quota; use via local or the other provider (needs /delulu).")
    return prompt


def _cloud_build(proj, mid, b, model, entry, reason, wt, branch, task_id=None, prompt=None):
    prompt = prompt or _cloud_prompt_checked(proj, mid, b, model, entry, wt)
    cwd = builder.empty_cwd()
    if b == "claude":
        res = runners.run_claude(prompt, model=model, cwd=cwd, system=builder.BUILD_SYSTEM,
                                 json_schema=builder.FILES_SCHEMA, timeout=1800)
    else:
        res = runners.run_agy(builder.BUILD_SYSTEM + "\n\n" + prompt, model=model, cwd=cwd, mode="plan",
                              json_schema=builder.FILES_SCHEMA, timeout=1800)
    btopics = memory.topics_of(" ".join([mid, entry.get("path") or "", prompt[:20000]]))
    head, is_err = _finish(b, model, "build", prompt, res, task_id, f"build-{mid}")
    if is_err:
        _record(proj, "build", module=mid, builder=b, model=model, ok=False, error=(res.get("error") or "")[:200],
                      path=entry.get("path"), topics=btopics)
        return head + f"\nFallback: build it locally with build_module(module='{mid}', via='local').", True
    try:
        d = builder.parse_files_json(res["text"])
    except (builder.BuildError, ValueError) as e:
        return f"{head.splitlines()[0]}\nCould not read the builder's output: {e}", True
    written, rejected = builder.apply_files(wt, entry.get("path"), d["files"])
    _record(proj, "build", module=mid, builder=b, model=model, ok=True, files=written, rejected=rejected,
                  latency_s=round(res.get("latency_s", 0), 1), path=entry.get("path"), topics=btopics)
    stat = builder._git(wt, "status", "--short", check=False)
    return (f"{head.splitlines()[0]}\nBuilt «{mid}» with {b}/{model} ({reason}).\nWorktree: {wt} (branch {branch})\n"
            f"Wrote {len(written)} file(s): {', '.join(written) or 'none'}\n"
            + (f"REJECTED (outside {entry.get('path')}): {', '.join(rejected)}\n" if rejected else "")
            + f"git status:\n{stat}\n\nBuilder notes: {d.get('notes', '')}\n\n"
              f"{checks_auto.required_text(wt, entry.get('path'))}\n\nNext: run plan_checks, the tests and the "
              f"required real checks in the worktree, show real output, then ask the user before merging."), False


def tool_lesson_propose(a):
    findings = scan(a["text"], "lesson")
    if findings:
        raise Refused("A lesson must be general; it contains private details:\n" + format_findings(findings))
    lid, tops = memory.propose(a["text"], a.get("topics"))
    return (f"Lesson #{lid} proposed (topics: {', '.join(tops)}). Tell the user it is waiting for approval: "
            f"/lessons approve {lid}  (or /lessons reject {lid})."), False


def tool_project_memory(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    y = project.load(proj)
    topic_text = " ".join(f"{k} {v.get('path', '')}" for k, v in y.get("modules", {}).items())
    if y.get("plan") and Path(y["plan"]).is_file():
        topic_text += " " + Path(y["plan"]).read_text()[:20000]
    rel = memory.relevant(topic_text, limit=20)
    return json.dumps({"project": str(proj), "notes": memory.notes(proj) or "(none: the user can add with /note ...)",
                       "history": memory.history(proj),
                       "lessons": [f"#{l['id']} [{','.join(l['topics'])}] {l['text']}" for l in rel],
                       "proposed_lessons_waiting": [l["id"] for l in memory.lessons("proposed")]}, indent=1), False


def tool_run_check(a):
    t = Path(os.path.expanduser(a["target"]))
    if not t.exists():
        raise Refused(f"not found: {t}")
    verdict, text = checks_auto.run(a["kind"], t, a.get("then") or [])
    try:
        top = builder._git(t if t.is_dir() else t.parent, "rev-parse", "--show-toplevel", check=False)
        if top:
            main = memory._main_root(Path(top))
            mod = Path(top).name[len(main.name) + 1:] if Path(top) != main else None
            memory.record(top, "check", kind=a["kind"], target=str(t), ok=verdict, module=mod,
                          summary=text.splitlines()[0][:160])
    except Exception:  # noqa: BLE001
        pass
    return text, not verdict


def tool_hambe_report(_a):
    return stats.report(), False


def _pick_for(task, provider=None):
    la = laya.decide(task[:800], questions=modelpick.TIER_QUESTION | {"complexity": laya.MODULE_QUESTIONS["complexity"]})
    tier, tier_why = modelpick.tier_for(la)
    bars = _usage_bars()
    if provider:
        e, why = modelpick.pick(provider, tier, bars)
        return e, f"{tier_why}; {why}"
    opts = [(p,) + modelpick.pick(p, tier, bars) for p in ("agy", "claude")]
    speed = modelpick._speed()
    p, e, why = min((o for o in opts if o[1]), key=lambda o: speed.get(o[1]["model"], 1e6))
    return e, f"{tier_why}; {why}"


def tool_route_task(a):
    """Rules decide whether the cloud is possible at all; Laya only chooses among what is left."""
    def out(who, why, **more):
        return json.dumps({"who": who, **more, "why": why}, indent=1), False

    if not (active_grant() or public_project()):
        return out("local", "cloud delegation is off (the user did not type /delulu): do it yourself")
    findings = scan(a["task"], "task")
    if findings:
        return out("local", "it contains private details, which stay on this machine:\n" + format_findings(findings))
    if a.get("needs_web"):
        return out("agy", "web search goes to Gemini", use="web_search")
    la = laya.decide(a["task"][:800], questions=modelpick.TIER_QUESTION | {"complexity": laya.MODULE_QUESTIONS["complexity"]})
    if la is None:
        return out("local", "Laya is not available, so nothing says this needs a cloud model: do it yourself")
    tier, tier_why = modelpick.tier_for(la)
    if tier == "light":
        return out("local", f"{tier_why}: quick enough to do yourself")
    bars = _usage_bars()
    speed = modelpick._speed()
    opts = [e for e, _why in (modelpick.pick(b, tier, bars) for b in ("agy", "claude"))
            if e and not usage.exhausted(e["pool"]) and not policy._near_limit(e["pool"], bars)]
    if not opts:
        return out("local", f"{tier_why}, but every cloud model is at its limit: do it yourself")
    e = min(opts, key=lambda e: speed.get(e["model"], 1e6))
    return out(e["builder"], f"{tier_why}; fastest {tier} model with quota left", use="delegate", model=e["model"])


def tool_pick_model(a):
    e, why = _pick_for(a["task"], a.get("provider"))
    if not e:
        raise Refused("no model available for that provider")
    return json.dumps({"provider": e["builder"], "model": e["model"], "pool": e["pool"], "tier": e["tier"],
                       "why": why}, indent=1), False


_CHECK_SEMA = {"gnome_extension": threading.Semaphore(1), "script": threading.Semaphore(2)}


def _auto_checks(proj, mid, wt, path, section):
    """Run the module's required real checks (same as run_check). -> (all passed, evidence text)."""
    req = checks_auto.required(wt, path, section)
    if not req:
        return True, "Required real checks: none detected for this module (still run plan_checks)."
    ok_all, out = True, []
    for kind, target, then in req:
        if "<" in target:
            ok_all = False
            out.append(f"[{kind}] FAILED: expected {target}, but the builder did not create it.")
            _record(proj, "check", kind=kind, target=target, ok=False, module=mid, summary="expected files missing")
            continue
        with _CHECK_SEMA.get(kind, threading.Semaphore(1)):
            verdict, text = checks_auto.run(kind, Path(target), then)
        ok_all &= bool(verdict)
        out.append(f"[{kind}] {target}\n{text}")
        _record(proj, "check", kind=kind, target=str(target), ok=verdict, module=mid,
                summary=(text.splitlines() or [""])[0][:160])
    return ok_all, "Required real checks (run automatically):\n" + "\n\n".join(out)


def tool_build_start(a):
    proj = Path(a.get("project_dir") or os.getcwd()).expanduser().resolve()
    y = project.load(proj)
    if not y.get("modules"):
        raise Refused("no assignments in hambe.yaml yet; run /implement first.")
    mods = planlib.parse_modules(Path(y["plan"]).read_text()) if y.get("plan") and Path(y["plan"]).is_file() else []
    sections = {m["id"]: m.get("section", "") for m in mods}
    wanted = a.get("modules") or [m for m in ([x["id"] for x in mods] or list(y["modules"])) if m in y["modules"]]
    cloud, local, refused, info = [], [], [], {}
    for mid in wanted:
        try:
            b, model, entry, reason = builder.resolve(proj, mid, None)
        except builder.BuildError as e:
            refused.append(f"- {mid}: {e}")
            continue
        if b == "local":
            local.append(mid)
            continue
        try:
            wt, branch, _dirty = builder.worktree(proj, mid)       # one at a time: git locks the repo
            prompt = _cloud_prompt_checked(proj, mid, b, model, entry, wt)
        except (builder.BuildError, Refused) as e:
            refused.append(f"- {mid}: {e}")
            continue
        info[mid] = dict(b=b, model=model, entry=entry, reason=reason, wt=wt, branch=branch, prompt=prompt)
        cloud.append(mid)
    deps = planlib.dependencies(mods) if mods else {}

    def build(mid):
        i = info[mid]
        text, is_err = _cloud_build(proj, mid, i["b"], i["model"], i["entry"], i["reason"], i["wt"], i["branch"],
                                    a.get("task_id"), prompt=i["prompt"])
        return not is_err, text

    def checks(mid):
        i = info[mid]
        return _auto_checks(proj, mid, i["wt"], i["entry"].get("path"), sections.get(mid, ""))

    def quota_ok(mid):
        pool = _pool(info[mid]["b"], info[mid]["model"])
        if usage.exhausted(pool):
            return False, f"{pool} is out of quota"
        if policy._near_limit(pool, _usage_bars()):
            return False, f"{pool} is at 90%+ of its limit; build it later or locally"
        return True, ""

    lines = []
    if cloud:
        job = parallel.submit(parallel.Job(cloud, deps, build, checks, quota_ok,
                                           max_parallel=a.get("max_parallel") or 3))
        lines.append(f"Started job {job.id}: {len(cloud)} cloud build(s), up to {job.max_parallel} at a time.")
        for mid in cloud:
            d = sorted(job.deps[mid])
            lines.append(f"- {mid}: {info[mid]['b']}/{info[mid]['model']}" + (f" (after {', '.join(d)})" if d else ""))
        if job.cycle_note:
            lines.append(f"Note: {job.cycle_note}.")
    else:
        lines.append("No cloud modules to start.")
    if local:
        lines.append(f"\nLocal modules (build them yourself NOW, one at a time, with build_module, while the cloud "
                     f"builds run): {', '.join(local)}")
    if refused:
        lines.append("\nNot started (nothing was sent for these):\n" + "\n".join(refused))
    if cloud:
        lines.append(f"\nFollow progress with build_status(job='{job.id}', wait=120). Show the user each result as "
                     f"it arrives. Merge nothing until the user approves each branch, one at a time.")
    return "\n".join(lines), not cloud and not local


def tool_build_status(a):
    job = parallel.get(a["job"])
    if not job:
        raise Refused(f"no job {a['job']} in this session (jobs live only while Hambe runs).")
    job.wait(min(int(a.get("wait", 120)), 300))
    text = job.status(full=bool(a.get("full")))
    if job.done():
        text += ("\n\nAll builds finished. For each PASSED module: run plan_checks commands in its worktree and "
                 "show real output, then ask the user before merging its branch (one at a time). For FAILED ones, "
                 "show why; offer a local rebuild (build_module via local) or a different model. Suggest /verdict "
                 "after the user reviews.")
    return text, False


HANDLERS = {"hambe_status": tool_hambe_status, "task_start": tool_task_start, "delegate": tool_delegate,
            "web_search": tool_web_search, "task_summary": tool_task_summary,
            "implement_analyze": tool_implement_analyze, "project_assignments": tool_project_assignments,
            "plan_checks": tool_plan_checks, "build_module": tool_build_module,
            "run_check": tool_run_check, "route_task": tool_route_task, "pick_model": tool_pick_model, "build_start": tool_build_start, "build_status": tool_build_status, "hambe_report": tool_hambe_report, "lesson_propose": tool_lesson_propose, "project_memory": tool_project_memory}


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification
        return None
    if method == "initialize":
        pv = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": pv, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        fn = HANDLERS.get(p.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {p.get('name')}"}}
        try:
            text, is_err = fn(p.get("arguments") or {})
        except Refused as e:
            text, is_err = f"REFUSED: {e}", True
        except Exception as e:  # noqa: BLE001
            text, is_err = f"internal error: {e}\n{traceback.format_exc(limit=3)}", True
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": is_err}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
