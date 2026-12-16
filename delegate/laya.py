"""Laya decision model via colibri's C engine (`coli serve --model ~/Models/laya`, POST /v1/systemone).

Started on demand on 127.0.0.1:8001 (about 1 s to load, about 0.3 s per decision, ~1.7 GB RAM, CPU).
Every function degrades to None when Laya isn't available; callers fall back to rules.
"""
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

URL = os.environ.get("HAMBE_LAYA_URL", "http://127.0.0.1:8001")
MODEL_DIR = Path(os.environ.get("HAMBE_LAYA_MODEL", Path.home() / "Models" / "laya"))
COLIBRI = Path(os.environ.get("HAMBE_COLIBRI_DIR", Path.home() / "colibri"))

MODULE_QUESTIONS = {
    "complexity": {"type": "score", "instructions": "How hard is this software module to build correctly?",
                   "criteria": ["simple boilerplate", "moderate", "hard algorithmic or architectural"]},
    "kind": {"type": "choice", "instructions": "What kind of work is this module mostly?",
             "criteria": {"logic": "core program logic, data processing, algorithms",
                          "platform": "OS, desktop, shell, systemd, drivers, hardware integration",
                          "ui": "user interface, web front end, visuals",
                          "glue": "configuration, scripts, wiring, boilerplate",
                          "docs": "documentation or tests only"}},
    "tier": {"type": "choice",
             "instructions": "How much reasoning does this task need from the model that does it?",
             "criteria": {"light": "routine or boilerplate work, short and well specified; speed matters most",
                          "balanced": "a normal module or task with some design decisions and edge cases",
                          "deep": "hard algorithms, tricky correctness, architecture, concurrency or subtle math "
                                  "where a stronger model clearly pays off"}},
    "needs_current_info": {"type": "noul", "instructions": "Does building this need up-to-date knowledge of a "
                                                          "fast-changing external API or release?"},
}


def _up(timeout=1.0):
    try:
        with urllib.request.urlopen(URL + "/v1/models", timeout=timeout):
            return True
    except Exception:  # noqa: BLE001
        return False


def ensure_running(wait_s=15):
    if os.environ.get("HAMBE_LAYA") == "off":
        return False
    if _up():
        return True
    if not (MODEL_DIR / "rl_agent_config.json").exists() or not (COLIBRI / "c" / "coli").exists():
        return False
    port = URL.rsplit(":", 1)[-1]
    log = open(os.devnull, "w")
    subprocess.Popen(["python3", str(COLIBRI / "c" / "coli"), "serve", "--model", str(MODEL_DIR),
                      "--host", "127.0.0.1", "--port", port], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    t = time.time()
    while time.time() - t < wait_s:
        if _up(0.5):
            return True
        time.sleep(0.3)
    return False


def decide(state, questions=None, timeout=60):
    """Answers dict from Laya, or None if it isn't available."""
    if not ensure_running():
        return None
    body = json.dumps({"model": "jev-latest", "state": state, "questions": questions or MODULE_QUESTIONS}).encode()
    try:
        req = urllib.request.Request(URL + "/v1/systemone", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r).get("answers")
    except Exception:  # noqa: BLE001
        return None
