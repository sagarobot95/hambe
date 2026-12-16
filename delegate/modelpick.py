"""Pick the concrete model for a builder/delegate: Laya judges the task, measurements and quota pick the model.

Tier (how much reasoning the task needs): Laya's "tier" choice + complexity score, plus the rules' hard/small
signals -> light | balanced | deep.
Candidates: config/models.json "catalog" (every model Hambe may use, per builder, with its tier and pool).
Among candidates at the needed tier: skip pools whose 5h/weekly bar is >= 70% (unless nothing else is left),
then prefer the fastest measured (hambe-bench + real calls), then the cheaper effort level.
"""
import json
import statistics
from collections import defaultdict

from common import STATE, config

TIERS = ("light", "balanced", "deep")
POOL_BAR = {"claude": "claude", "agy-gemini": "gemini", "agy-claude": "agy"}
NEAR_LIMIT = 0.70

DEFAULT_CATALOG = [
    # builder claude = Claude Pro subscription (claude -p)
    {"builder": "claude", "model": "haiku", "tier": "light", "pool": "claude", "label": "Claude Haiku"},
    {"builder": "claude", "model": "sonnet", "tier": "balanced", "pool": "claude", "label": "Claude Sonnet"},
    {"builder": "claude", "model": "opus", "tier": "deep", "pool": "claude", "label": "Claude Opus"},
    # builder agy = Antigravity (Google quota): Gemini pool and Claude/GPT pool
    {"builder": "agy", "model": "gemini-4-hydrogen-low", "tier": "light", "pool": "agy-gemini"},
    {"builder": "agy", "model": "gemini-4-hydrogen-medium", "tier": "balanced", "pool": "agy-gemini"},
    {"builder": "agy", "model": "gemini-4-neon-medium", "tier": "balanced", "pool": "agy-gemini"},
    {"builder": "agy", "model": "gemini-4-carbon-high", "tier": "deep", "pool": "agy-gemini"},
    {"builder": "agy", "model": "gemini-pro-orchestrator", "tier": "deep", "pool": "agy-gemini"},
    {"builder": "agy", "model": "claude-sonnet-5-5-low", "tier": "light", "pool": "agy-claude"},
    {"builder": "agy", "model": "claude-sonnet-5-5-medium", "tier": "balanced", "pool": "agy-claude"},
    {"builder": "agy", "model": "claude-opus-5-5-medium", "tier": "deep", "pool": "agy-claude"},
    {"builder": "agy", "model": "claude-opus-5-5-high", "tier": "deep", "pool": "agy-claude"},
]

TIER_QUESTION = {"tier": {"type": "choice",
                          "instructions": "How much reasoning does this task need from the model that does it?",
                          "criteria": {"light": "routine or boilerplate work, short and well specified; speed matters most",
                                       "balanced": "a normal module or task with some design decisions and edge cases",
                                       "deep": "hard algorithms, tricky correctness, architecture, concurrency or "
                                               "subtle math where a stronger model clearly pays off"}}}

_EFFORT = {"low": 0, "medium": 1, "high": 2, "xhigh": 3}


def catalog():
    c = config("models").get("catalog")
    return c if isinstance(c, list) and c else DEFAULT_CATALOG


def label(entry):
    if entry.get("label"):
        return entry["label"]
    return f"agy · {entry['model']}" if entry["builder"] == "agy" else f"{entry['builder']} {entry['model']}"


def tier_for(laya_answers=None, signals=()):
    la = laya_answers or {}
    cx = (la.get("complexity") or {}).get("score")
    t = (la.get("tier") or {}).get("choice")
    if "hard" in signals or (cx is not None and cx >= 1.5) or t == "deep":
        return "deep", "hard work" if "hard" in signals else f"Laya: {t or 'complexity ' + format(cx, '.2f')}"
    if "small" in signals or t == "light" or (cx is not None and cx < 0.6):
        return "light", "small/routine work" if "small" in signals else f"Laya: {t or 'low complexity'}"
    return "balanced", f"Laya: {t}" if t else "normal module"


def _speed():
    """{model: median seconds} from hambe-bench results and real successful calls."""
    xs = defaultdict(list)
    bench = STATE / "bench.json"
    if bench.exists():
        try:
            for run in json.loads(bench.read_text())["runs"]:
                for r in run["results"]:
                    if r.get("passed"):
                        xs[r["model"].split(":", 1)[1]].append(r["latency_s"])
        except (ValueError, KeyError):
            pass
    try:
        import stats
        for (_p, m, k), v in stats.model_perf().items():
            if k in ("build", "delegate") and v.get("p50_latency_s"):
                xs[m].append(v["p50_latency_s"])
    except Exception:  # noqa: BLE001
        pass
    return {m: statistics.median(v) for m, v in xs.items() if v}


def _bar(pool, usage):
    bars = (usage or {}).get(POOL_BAR.get(pool, ""), {}) or {}
    return max(((b or {}).get("used") or 0) for b in bars.values()) if bars else 0.0


def pick(builder, tier, usage=None, prefer_family=None):
    """-> (entry, reason). prefer_family: 'gemini' or 'claude' to prefer that family inside agy (e.g. UI, search)."""
    cands = [e for e in catalog() if e["builder"] == builder]
    if not cands:
        return None, f"no {builder} models in the catalog"
    order = TIERS.index(tier)
    at = [e for e in cands if e["tier"] == tier] or \
         [e for e in cands if TIERS.index(e["tier"]) > order] or cands
    speed = _speed()
    notes = []
    ok_pool = [e for e in at if _bar(e["pool"], usage) < NEAR_LIMIT]
    if ok_pool and len(ok_pool) < len(at):
        full = sorted({e["pool"] for e in at if e not in ok_pool})
        notes.append(f"skipped {', '.join(full)} (quota ≥{int(NEAR_LIMIT * 100)}%)")
    pool = ok_pool or at

    def key(e):
        fam = 0 if prefer_family and e["model"].startswith(prefer_family) else 1
        eff = _EFFORT.get(e["model"].rsplit("-", 1)[-1], 1)
        return (fam if prefer_family else 0, speed.get(e["model"], 1e6), eff)

    best = min(pool, key=key)
    s = speed.get(best["model"])
    why = f"{tier} task" + (f", measured ~{s:.0f}s" if s else "") + (f"; {'; '.join(notes)}" if notes else "")
    return best, why
