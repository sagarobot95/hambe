"""Builder suggestions for plan modules: deterministic rules first, Laya as an extra signal, quota-aware.

suggest(module, laya_answers=None, usage=None) -> {builder, model, reason, alternatives}
The user always makes the final choice; this only proposes.
"""
import re

import memory
import modelpick
import stats
from common import config

BUILDERS = ("local", "claude", "agy")

CONFIDENTIAL = re.compile(
    r"(?i)\b(credential|secret|password|api[ _-]?key|private key|token|client data|customer data|personal data|"
    r"pii|proprietary|confidential|internal only|calibration|vehicle config|airframe param|license key|payment)")
HARD = re.compile(
    r"(?i)\b(algorithm|ekf|kalman|fusion|slam|odometry|optimi[sz]|planner|planning|scheduler|concurren|"
    r"distributed|consensus|real[- ]time|lock[- ]free|compiler|parser for|protocol|cryptograph|numerical|"
    r"solver|control loop|pid|mpc|inference engine|architecture)")
PLATFORM = re.compile(
    r"(?i)\b(gnome|gtk|gjs|systemd|dbus|udev|kernel|driver|x11|wayland|desktop|tray|shell extension|"
    r"launchd|windows service|install script|packaging|deb|rpm|docker|container|gpu|cuda|firmware)")
UI = re.compile(r"(?i)\b(ui|user interface|front[- ]?end|web page|dashboard|react|css|html|widget|layout|theme|visual)")
CURRENT = re.compile(r"(?i)\b(latest|newest|current (version|release|api)|up[- ]to[- ]date|recent release|v\d+\.\d+)")
SMALL = re.compile(r"(?i)\b(launch (file|script)|config(uration)? file|readme|docs?|documentation|boilerplate|"
                   r"scaffold|wrapper|glue|makefile|cli flags|argument parsing|logging setup)")


def _models():
    d = config("models").get("build", {})
    return {"claude": d.get("claude", "sonnet"), "agy": d.get("agy", "gemini-4-carbon-medium"),
            "agy_ui": d.get("agy_ui", "gemini-4-neon-medium")}


def _pool(builder, model):
    if builder == "agy":
        return "agy-gemini" if model.startswith("gemini") else "agy-claude"
    return builder


def _near_limit(pool, usage):
    """usage: the widget's usage.json providers dict. True when a 5h or weekly bar is at 90%+."""
    key = {"claude": "claude", "agy-gemini": "gemini", "agy-claude": "agy"}.get(pool)
    bars = (usage or {}).get(key) or {}
    return any((b or {}).get("used", 0) >= 0.9 for b in bars.values())


def suggest(module, laya_answers=None, usage=None, history_rows=None):
    text = " ".join(str(module.get(k, "")) for k in ("name", "summary", "path"))
    m = _models()
    signals = []
    la = laya_answers or {}
    kind = (la.get("kind") or {}).get("choice")
    kind_conf = (la.get("kind") or {}).get("confidence", 0)
    cx = (la.get("complexity") or {}).get("score")
    cur = (la.get("needs_current_info") or {}).get("noul", 0)

    if CONFIDENTIAL.search(text):
        word = CONFIDENTIAL.search(text).group(0)
        return {"builder": "local", "model": None, "reason": f"mentions '{word}', so keep it on this machine",
                "alternatives": [], "signals": ["confidential"]}

    hard = bool(HARD.search(text)) or (cx is not None and cx >= 1.5)
    platform = bool(PLATFORM.search(text)) or (kind == "platform" and kind_conf >= 0.35)
    ui = bool(UI.search(text)) or (kind == "ui" and kind_conf >= 0.35)
    current = bool(CURRENT.search(text)) or cur >= 0.4
    small = bool(SMALL.search(text)) or (cx is not None and cx < 0.6) or kind in ("glue", "docs")
    for name, on in (("hard", hard), ("platform", platform), ("ui", ui), ("current-info", current), ("small", small)):
        if on:
            signals.append(name)

    if hard:
        choice = ("claude", m["claude"], "hard algorithmic/architectural work")
    elif platform:
        choice = ("claude", m["claude"], "platform-specific work (local Qwen's weak spot in testing)")
    elif current:
        choice = ("agy", m["agy"], "needs up-to-date API knowledge (Gemini)")
    elif ui:
        choice = ("agy", m["agy_ui"], "UI work")
    elif small:
        choice = ("local", None, "small or boilerplate; local Qwen handles it")
    else:
        choice = ("local", None, "core logic of moderate size; local Qwen did well on this in testing")

    order = [choice] + [c for c in (("local", None, "fallback"), ("claude", m["claude"], "alternative"),
                                    ("agy", m["agy"], "alternative")) if c[0] != choice[0]]
    reason_extra = ""
    first = order[0][0]
    if first != "local" and (_near_limit("claude", usage) if first == "claude"
                             else _near_limit("agy-gemini", usage) and _near_limit("agy-claude", usage)):
        reason_extra = f" ({order[0][0]} is near its usage limit, so suggesting the next option)"
        order = order[1:] + order[:1]
    topics = memory.topics_of(" ".join(str(module.get(k, "")) for k in ("name", "path", "summary", "section")))
    learned, hist_note = stats.learned_choice([t for t in topics if t not in ("testing", "git")] or topics,
                                              order[0][0], rows=history_rows)
    if learned:
        pick = next(o for o in order if o[0] == learned)
        order = [(pick[0], pick[1], f"learned from history (rules said {order[0][0]})")] + \
                [o for o in order if o[0] != learned]
        signals.append("learned")
    b, _model, why = order[0]
    # The concrete model: Laya's judgement of the task (tier) + measured speed + quota (modelpick).
    tier, tier_why = modelpick.tier_for(laya_answers, signals)
    family = "gemini" if (ui or current) else None
    models = {bb: modelpick.pick(bb, tier, usage, family if bb == "agy" else None) for bb in ("claude", "agy")}
    model = models[b][0]["model"] if b in models and models[b][0] else None
    if b != "local":
        why += f"; {models[b][0]['model']}: {models[b][1]}"
    if hist_note:
        why += f"; {hist_note}"
    if laya_answers:
        why += f"; Laya: kind={kind} ({kind_conf:.2f})" + (f", complexity={cx:.2f}" if cx is not None else "")
    return {"builder": b, "model": model, "tier": tier, "tier_reason": tier_why,
            "options": {bb: (e["model"] if e else None) for bb, (e, _w) in models.items()},
            "reason": why + reason_extra, "alternatives": [o[0] for o in order[1:]], "signals": signals}
