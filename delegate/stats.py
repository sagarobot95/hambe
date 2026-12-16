"""Phase 6: learn from history. Read-only over Hambe's own records; never calls a model.

Builder track record: every build in every project's history.jsonl, scored by what happened NEXT for that
module: the first real check after the build (run_check), or the user's /verdict (which wins). Grouped by
builder and topic (gnome, systemd, python...). "First-time pass" = the build passed without a fix.

Model performance: usage.db calls per (provider, model, kind): success rate, median latency and tokens.
Learned results change a suggestion only with at least MIN_SAMPLES outcomes; until then they are only shown.
"""
import json
import re
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

import memory
from common import STATE

MIN_SAMPLES = 3
CLEAR_GAP = 0.34          # a builder must beat the rule's choice by this pass rate to replace it
USAGE_DB = STATE / "usage.db"


def _histories():
    root = memory.MEM / "projects"
    if not root.is_dir():
        return
    for d in sorted(root.iterdir()):
        p = d / "history.jsonl"
        if not p.exists():
            continue
        events = []
        for line in p.read_text().splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        yield d.name, events


def build_outcomes():
    """[{project, module, builder, model, topics, ok, source}] one per build that has an outcome."""
    out = []
    for proj, events in _histories():
        open_builds = {}  # module -> build event awaiting its first outcome
        for e in events:
            ev, mod = e.get("event"), e.get("module")
            if ev == "check" and not mod:   # older records: take the module from the worktree path
                m = re.search(r"\.hambe-worktrees/[^/]+?-([a-z0-9_]+)(/|$)", e.get("target", ""))
                mod = m.group(1) if m and m.group(1) in open_builds else None
            if ev == "build" and mod:
                if e.get("ok") is False:   # the builder itself failed (no output / error)
                    out.append(_row(proj, e, False, "build error"))
                    continue
                open_builds[mod] = e
            elif ev in ("check", "verdict") and mod in open_builds:
                b = open_builds[mod]
                if ev == "verdict":
                    out.append(_row(proj, b, bool(e.get("ok")), "your verdict"))
                    del open_builds[mod]
                elif e.get("ok") is not None:
                    out.append(_row(proj, b, bool(e["ok"]), f"{e.get('kind')} check"))
                    del open_builds[mod]
            elif ev == "verdict" and mod:  # verdict on the latest build even after a check scored it
                for row in reversed(out):
                    if row["project"] == proj and row["module"] == mod:
                        row.update(ok=bool(e.get("ok")), source="your verdict")
                        break
    return out


def _row(proj, b, ok, source):
    return {"project": proj, "module": b["module"], "builder": b.get("builder"), "model": b.get("model"),
            "topics": b.get("topics") or memory.topics_of(b.get("module", "") + " " + (b.get("path") or "")),
            "ok": ok, "source": source}


def builder_record(rows=None):
    """{topic: {builder: [passes, total]}}"""
    rec = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in build_outcomes() if rows is None else rows:
        for t in r["topics"] or ["general"]:
            rec[t][r["builder"]][1] += 1
            rec[t][r["builder"]][0] += int(r["ok"])
    return rec


def learned_choice(topics, rule_builder, rows=None):
    """-> (builder or None, note). builder is set only when history clearly beats the rule's choice."""
    agg = defaultdict(lambda: [0, 0])
    want = set(topics)
    for r in build_outcomes() if rows is None else rows:   # each build counts once, if it shares a topic
        if want & set(r["topics"] or ["general"]):
            agg[r["builder"]][0] += int(r["ok"])
            agg[r["builder"]][1] += 1
    if not agg:
        return None, ""
    parts = [f"{b} {p}/{n}" for b, (p, n) in sorted(agg.items())]
    note = f"history on {'/'.join(topics)}: " + ", ".join(parts) + " passed first time"
    rate = {b: p / n for b, (p, n) in agg.items() if n >= MIN_SAMPLES}
    if not rate:
        return None, note + f" (under {MIN_SAMPLES} each, rules decide)"
    best = max(rate, key=lambda b: (rate[b], agg[b][1]))
    mine = rate.get(rule_builder)
    if best != rule_builder and rate[best] >= 0.6 and (mine is None and agg[rule_builder][1] >= MIN_SAMPLES
                                                       or mine is not None and rate[best] - mine >= CLEAR_GAP):
        return best, note
    return None, note


def model_perf(kind=None):
    """{(provider, model, kind): {n, ok_rate, p50_latency_s, p50_tokens_in, p50_tokens_out}}"""
    if not USAGE_DB.exists():
        return {}
    con = sqlite3.connect(USAGE_DB)
    q = "SELECT provider, model, kind, ok, latency_s, tokens_in + tokens_cache_read + tokens_cache_write, tokens_out FROM calls"
    rows = con.execute(q + (" WHERE kind = ?" if kind else ""), (kind,) if kind else ()).fetchall()
    con.close()
    groups = defaultdict(list)
    for prov, model, k, ok, lat, tin, tout in rows:
        groups[(prov, model, k)].append((ok, lat or 0, tin or 0, tout or 0))
    out = {}
    for key, xs in groups.items():
        oks = [x for x in xs if x[0]]
        out[key] = {"n": len(xs), "ok_rate": round(len(oks) / len(xs), 2),
                    "p50_latency_s": round(statistics.median(x[1] for x in oks), 1) if oks else None,
                    "p50_tokens_in": int(statistics.median(x[2] for x in oks)) if oks else None,
                    "p50_tokens_out": int(statistics.median(x[3] for x in oks)) if oks else None}
    return out


def best_model(provider, kind, default, candidates=None):
    """Keep `default` unless it is measurably unreliable (n>=MIN_SAMPLES, ok<0.7) and a tried alternative of the
    same provider is reliable; among reliable ones prefer the faster. -> (model, note)."""
    perf = {m: v for (p, m, k), v in model_perf(kind).items() if p == provider and (not candidates or m in candidates)}
    d = perf.get(default)
    note = (f"{default}: {d['n']} calls, {int(d['ok_rate'] * 100)}% ok, median {d['p50_latency_s']} s"
            if d and d["p50_latency_s"] is not None else "")
    if not d or d["n"] < MIN_SAMPLES or d["ok_rate"] >= 0.7:
        return default, note
    good = {m: v for m, v in perf.items() if m != default and v["n"] >= MIN_SAMPLES and v["ok_rate"] >= 0.9}
    if not good:
        return default, note + " (unreliable, but no measured alternative yet)"
    m = min(good, key=lambda x: good[x]["p50_latency_s"] or 1e9)
    return m, note + f"; switched to {m} ({int(good[m]['ok_rate'] * 100)}% ok, median {good[m]['p50_latency_s']} s)"


def report():
    lines = ["# Hambe track record", "", "## Builders (first-time pass rate after a real check or your /verdict)"]
    rec = builder_record()
    if not rec:
        lines.append("No scored builds yet: they get scored by run_check results after /build, or by /verdict.")
    for t in sorted(rec):
        cells = [f"{b} {p}/{n}" for b, (p, n) in sorted(rec[t].items())]
        lines.append(f"- {t}: " + ", ".join(cells))
    lines += ["", "## Models (usage log)"]
    perf = model_perf()
    if not perf:
        lines.append("No calls logged yet.")
    for (p, m, k), v in sorted(perf.items()):
        lines.append(f"- {k:10} {p}/{m}: {v['n']} calls, {int(v['ok_rate'] * 100)}% ok, median "
                     f"{v['p50_latency_s']} s, tokens in/out {v['p50_tokens_in']}/{v['p50_tokens_out']}")
    lines += ["", f"Learned results change suggestions only with at least {MIN_SAMPLES} outcomes per builder and topic."]
    return "\n".join(lines)
