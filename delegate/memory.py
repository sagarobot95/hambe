"""Hambe's long-term memory, owned by Hambe (not by any model), in ~/.local/state/hambe/memory/.

lessons.json   global lessons learned from reviews, tagged by topic. Models can only PROPOSE a lesson;
               the user approves it (/lessons approve ...), via a hook. Approved lessons matching a module's
               topics are added to every build brief, local or cloud (cloud briefs are secret-scanned).
projects/<name>-<hash>/history.jsonl   what happened: assignments, builds (builder, model, ok, files, time).
projects/<name>-<hash>/notes.md        the user's own notes for the project (local builds only; never sent to cloud).
The model's tools are denied write access to this folder.
"""
import hashlib
import json
import re
import time
from pathlib import Path

from common import STATE, load_json, write_json

MEM = STATE / "memory"
LESSONS_FILE = MEM / "lessons.json"

TOPICS = {
    "gnome": r"gnome|gjs|shell extension|st\.|clutter|panelmenu|popupmenu|gsettings|mutter",
    "systemd": r"systemd|\.service\b|systemctl|user unit|journalctl",
    "shell": r"\bbash\b|\.sh\b|shell script|install script|uninstall|set -e",
    "python": r"\bpython|\.py\b|pytest|unittest|pip\b",
    "testing": r"\btests?\b|unittest|pytest|fixture|test_",
    "javascript": r"\.m?js\b|javascript|typescript|\bnode\b|\.tsx?\b",
    "ros2": r"\bros ?2\b|\bros_|colcon|rclpy|rclcpp|launch file|\.msg\b|gazebo",
    "px4": r"\bpx4\b|mavlink|mavros|uorb|ardupilot",
    "docker": r"docker|container|compose",
    "cuda": r"\bcuda\b|\bgpu\b|nvcc|tensorrt",
    "git": r"\bgit\b|worktree|branch|merge",
    "web": r"\bhtml\b|\bcss\b|react|front[- ]?end|http server|rest api|fastapi|flask",
}
_TOPIC_RX = {k: re.compile(v, re.I) for k, v in TOPICS.items()}

SEED = [
    ("gnome", "To enable a NEW GNOME Shell extension from an install script, add its uuid to the gsettings list "
              "org.gnome.shell enabled-extensions (parse the list properly, handle the empty form '@as []', keep the "
              "other entries, no duplicates). `gnome-extensions enable` fails on X11 until the shell is reloaded."),
    ("gnome", "GNOME Shell 46 widgets: a PopupMenu is not an actor (no add_child): add a PopupMenu.PopupBaseMenuItem "
              "with menu.addMenuItem() and put widgets inside it. St.BoxLayout has `vertical`, there is no "
              "`horizontal` property (it throws). St CSS has no percent widths: size bars with set_width() in pixels "
              "inside a fixed-width track. Subclass PanelMenu.Button with GObject.registerClass."),
    ("gnome", "GNOME extension lifecycle: in disable() remove every GLib timeout, cancel pending async reads with a "
              "Gio.Cancellable, and make callbacks return early once disabled. metadata.json: no empty \"url\" or "
              "\"settings-schema\" keys."),
    ("systemd", "systemd --user units can start before the desktop session sets PATH: set "
                "Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin when the service runs user-installed CLIs."),
    ("shell", "Scripts with `set -e` stop at the first failing command: handle commands that can legitimately fail, "
              "and never hide real errors with `|| true`. Fail with a clear message instead."),
    ("testing", "Tests must execute the logic with real inputs (fixtures, temp files and databases, mocked external "
                "commands) and check exact results. Never test only that certain words appear in a source file."),
]


def topics_of(text):
    return sorted(k for k, rx in _TOPIC_RX.items() if rx.search(text or ""))


def _load():
    data = load_json(LESSONS_FILE, None)
    if data is None:
        now = time.strftime("%Y-%m-%d")
        data = {"next_id": len(SEED) + 1, "lessons": [
            {"id": i + 1, "topics": [t], "text": txt, "status": "approved", "source": "review 2026-12-16",
             "created": now, "approved_by": "user"} for i, (t, txt) in enumerate(SEED)]}
        write_json(LESSONS_FILE, data)
    return data


def lessons(status=None):
    return [l for l in _load()["lessons"] if status is None or l["status"] == status]


def propose(text, topics=None, source="model"):
    data = _load()
    text = " ".join(str(text).split())[:600]
    if not text:
        raise ValueError("empty lesson")
    tops = sorted(set(topics or []) & set(TOPICS)) or topics_of(text) or ["general"]
    lid = data["next_id"]
    data["next_id"] += 1
    data["lessons"].append({"id": lid, "topics": tops, "text": text, "status": "proposed", "source": source,
                            "created": time.strftime("%Y-%m-%d")})
    write_json(LESSONS_FILE, data)
    return lid, tops


def add_by_user(text, topics=None):
    lid, tops = propose(text, topics, source="user")
    set_status([lid], "approved")
    return lid, tops


def set_status(ids, status):
    """status: approved | rejected | removed. Returns ids changed."""
    data = _load()
    done = []
    for l in data["lessons"]:
        if l["id"] in ids or ("all-proposed" in ids and l["status"] == "proposed"):
            if status == "removed":
                l["status"] = "removed"
            else:
                l["status"] = status
                if status == "approved":
                    l["approved_by"] = "user"
            done.append(l["id"])
    write_json(LESSONS_FILE, data)
    return done


def relevant(text, limit=8):
    tops = set(topics_of(text))
    hits = [l for l in lessons("approved") if tops & set(l["topics"])]
    return hits[:limit]


def brief(text):
    hits = relevant(text)
    if not hits:
        return ""
    return ("## Lessons from earlier builds (follow these)\n" +
            "\n".join(f"- [{','.join(l['topics'])}] {l['text']}" for l in hits))


# ------------------------------------------------------------------ project memory
def _main_root(root):
    """A worktree's checks belong to the main project: map ~/.hambe-worktrees/<repo>-<module> back to <repo>."""
    if root.parent.name == ".hambe-worktrees":
        for cand in root.parent.parent.iterdir():
            if cand.is_dir() and root.name.startswith(cand.name + "-") and (cand / ".git").exists():
                return cand
    return root


def project_dir_of(project_root):
    root = _main_root(Path(project_root).expanduser().resolve())
    h = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    d = MEM / "projects" / f"{root.name}-{h}"
    d.mkdir(parents=True, exist_ok=True)
    meta = d / "project.json"
    if not meta.exists():
        write_json(meta, {"root": str(root), "created": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return d


def record(project_root, event, **fields):
    d = project_dir_of(project_root)
    with (d / "history.jsonl").open("a") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **fields}) + "\n")


def history(project_root, n=20):
    p = project_dir_of(project_root) / "history.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines()[-n:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def notes(project_root):
    p = project_dir_of(project_root) / "notes.md"
    return p.read_text() if p.exists() else ""


def add_note(project_root, text):
    p = project_dir_of(project_root) / "notes.md"
    with p.open("a") as f:
        f.write(f"- {time.strftime('%Y-%m-%d')}: {' '.join(text.split())}\n")
    return p
