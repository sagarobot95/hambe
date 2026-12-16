"""Read a plan.md: find its modules and its "done when" checks. Deterministic, no model needed.

A module is a heading that looks like one of:
  "## Module 1: Collector (`usage/usaged.py`)"   "### 2. GNOME extension"   "## Collector"  (under a "Modules" heading)
Its path is the first backtick token in the heading or body that looks like a path.
"""
import hashlib
import re

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
MODULE_WORD = re.compile(r"(?i)^(?:module|component|part|step)\s*\d*\s*[:.)-]?\s*")
NUMBERED = re.compile(r"^\d+[.)]\s+|^\d+\s*[:-]\s+")
MODULES_SECTION = re.compile(r"(?i)^(modules?|components?|parts|build( order)?|implementation( plan)?)\b")
DONE_SECTION = re.compile(r"(?i)\b(done when|definition of done|acceptance( criteria)?|verification|how to verify|checks?)\b")
NOT_MODULE = re.compile(r"(?i)^(overview|goal|goals|context|background|notes?|rules?|ground rules|out of scope|"
                        r"non-goals|done when|acceptance|verification|testing strategy|risks?|open questions|"
                        r"summary|references?|appendix|schema|constraints?|requirements?)\b")
PATHLIKE = re.compile(r"`([~./\w@-]+(?:/[\w.@-]+)+/?|[\w.@-]+/|[\w@-]+\.(?:py|js|ts|tsx|c|cc|cpp|h|hpp|rs|go|sh|json|yaml|yml|"
                      r"toml|css|html|md|service|launch\.py|xml|msg|srv))`")
FENCE = re.compile(r"^```")


def plan_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def slug(name, maxlen=12):
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    words = s.split("_")
    out = ""
    for w in words:
        nxt = (out + "_" + w) if out else w
        if len(nxt) > maxlen:
            break
        out = nxt
    return out or s[:maxlen] or "module"


def _sections(lines):
    """[(level, title, start, end)] for every heading, end exclusive; fenced code ignored."""
    heads, fence = [], False
    for i, ln in enumerate(lines):
        if FENCE.match(ln.strip()):
            fence = not fence
            continue
        m = None if fence else HEADING.match(ln)
        if m:
            heads.append((len(m.group(1)), m.group(2).strip(), i))
    out = []
    for k, (lvl, title, i) in enumerate(heads):
        end = len(lines)
        for lvl2, _, j in heads[k + 1:]:
            if lvl2 <= lvl:
                end = j
                break
        out.append((lvl, title, i, end))
    return out


def _clean_title(title):
    t = re.sub(r"`[^`]*`", "", title)          # drop inline paths
    t = re.sub(r"\([^)]*\)", "", t)           # drop "(...)"
    t = MODULE_WORD.sub("", t.strip())
    t = NUMBERED.sub("", t.strip())
    return t.strip(" :-—–").strip() or title.strip()


def _first_path(text):
    m = PATHLIKE.search(text)
    return m.group(1) if m else None


def _summary(body_lines):
    paras, cur = [], []
    for ln in body_lines:
        s = ln.strip()
        if not s or FENCE.match(s) or HEADING.match(ln):
            if cur:
                paras.append(" ".join(cur))
                cur = []
            if paras:
                break
            continue
        cur.append(s.lstrip("-*> ").strip())
    if cur and not paras:
        paras.append(" ".join(cur))
    s = paras[0] if paras else ""
    return (s[:300] + "…") if len(s) > 300 else s


def parse_modules(text):
    lines = text.splitlines()
    secs = _sections(lines)
    explicit = [s for s in secs if re.match(r"(?i)^(module|component)\s*\d*\b", s[1])]
    if explicit:
        chosen = explicit
    else:
        chosen = []
        for lvl, title, i, end in secs:
            if MODULES_SECTION.match(title):
                kids = [s for s in secs if i < s[2] < end and s[0] == lvl + 1]
                chosen += [k for k in kids if not NOT_MODULE.match(_clean_title(k[1]))]
        if not chosen:  # numbered headings anywhere at the same level
            numbered = [s for s in secs if NUMBERED.match(s[1])]
            if len(numbered) >= 2:
                lvl = min(s[0] for s in numbered)
                chosen = [s for s in numbered if s[0] == lvl and not NOT_MODULE.match(_clean_title(s[1]))]
    mods, seen = [], set()
    for lvl, title, i, end in chosen:
        body = lines[i + 1:end]
        name = _clean_title(title)
        mid = slug(name)
        base, n = mid, 2
        while mid in seen:
            mid = f"{base[:10]}{n}"
            n += 1
        seen.add(mid)
        mods.append({"id": mid, "name": name, "path": _first_path(title) or _first_path("\n".join(body)),
                     "summary": _summary(body), "section": "\n".join(lines[i:end]).strip()})
    return mods


def parse_checks(text):
    """Commands and statements under "done when"/acceptance headings: {"commands": [...], "items": [...]}."""
    lines = text.splitlines()
    cmds, items = [], []
    for lvl, title, i, end in _sections(lines):
        if not DONE_SECTION.search(title):
            continue
        fence = False
        for ln in lines[i + 1:end]:
            s = ln.strip()
            if FENCE.match(s):
                fence = not fence
                continue
            if fence:
                if s and not s.startswith("#"):
                    cmds.append(s)
            elif re.match(r"^([-*]|\d+[.)])\s+", s):
                item = re.sub(r"^([-*]|\d+[.)])\s+", "", s)
                items.append(item)
                for c in re.findall(r"`([^`]{3,})`", item):
                    if re.match(r"^(python3?|pytest|bash|sh|make|npm|node|cargo|go|colcon|ros2|\./|~/|systemctl|"
                                r"gnome-extensions|ctest|cmake)\b", c):
                        cmds.append(c)
    dedup = list(dict.fromkeys(cmds))
    return {"commands": dedup, "items": items}


INTERFACE = re.compile(r"(?i)\b(schema|interface|api|format|contract|protocol|output|message|topic|endpoint|"
                       r"data model|file layout|cli)\b")


def interface_parts(section):
    """Sub-sections of a module that other modules depend on (output schema, API, message format...)."""
    lines = section.splitlines()
    out = []
    for lvl, title, i, end in _sections(lines)[1:]:
        if INTERFACE.search(title):
            out.append("\n".join(lines[i:end]).strip())
    return "\n\n".join(out)


DEP_LINE = re.compile(r"(?i)\b(depends?\s+on|dependenc(?:y|ies)|requires?|after|builds?\s+on|uses|needs|consumes|"
                      r"imports?|reads)\b")


def dependencies(modules):
    """{module id: set(ids it depends on)} from lines like "Depends on: collector" or "uses Module 1's output".

    Only lines with a dependency word count; a module is matched by its id, its name, its path or "Module N".
    """
    out = {m["id"]: set() for m in modules}
    for m in modules:
        for line in (m.get("section") or "").splitlines():
            if not DEP_LINE.search(line):
                continue
            low = line.lower()
            for i, o in enumerate(modules, 1):
                if o["id"] == m["id"]:
                    continue
                hit = (re.search(rf"\b{re.escape(o['id'])}\b", low)
                       or (len(o.get("name") or "") > 3 and o["name"].lower() in low)
                       or (len((o.get("path") or "").strip("/")) > 2 and (o.get("path") or "").strip("/").lower() in low)
                       or re.search(rf"\bmodule\s+{i}\b", low))
                if hit:
                    out[m["id"]].add(o["id"])
    return out
