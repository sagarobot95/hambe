#!/usr/bin/env python3
"""A pretend laptop for the UI test: the same answers as pi/phone/gateway.js, on http://localhost:8787."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

W, cv = "/home/me/music app", threading.Condition()
S = {"rev": 1, "asked": True, "status": "running", "threads": ["t1", "t2"], "items": [
    ("user", "calc.py has a bug. Fix it, then check it.", "", ""), ("tool", "Read calc.py", "def add(a, b):\n    return a - b", "success")]}
Q = {"requestId": "q1", "kind": "select", "title": "Let Hambe edit this file? calc.py", "message": "",
     "options": ["Yes", "Yes, and all file changes until I quit", "No"], "initial": ""}


def finish():
    time.sleep(1)
    with cv:
        S["items"] += [("tool", "Edited calc.py", "- return a - b\n+ return a + b", "success"),
                       ("hambe", "Fixed: `add` was **subtracting**.\n```python\ndef add(a, b):\n    return a + b\n```\nThe check passes.", "", "")]
        S["status"], S["rev"] = "idle", S["rev"] + 1
        cv.notify_all()


class H(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def out(self, d, status=200):
        b = json.dumps(d).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def ok(self):
        return self.headers.get("Authorization") == "Bearer test"

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self.ok():
            return self.out({"error": "This phone is not paired"}, 401)
        with cv:
            if u.path == "/v1/projects":
                rows = [{"id": i, "title": t, "status": s, "updatedAt": "2026-12-25T10:00:00Z", "preview": p, "unseen": i == "t2", "question": i == "t1" and S["asked"]}
                        for i, t, s, p in (("t1", "Fix the calculator", S["status"], "Done"), ("t2", "Tidy the readme", "idle", "The readme is shorter now.")) if i in S["threads"]]
                return self.out({"rev": S["rev"], "projects": [{"id": W, "name": "music app", "chat": False, "threads": rows}, {"id": "/x", "name": "first-project", "chat": False, "threads": []},
                    {"id": "/chats", "name": "Chats", "chat": True, "threads": [{"id": "c1", "title": "Best monsoon treks", "status": "idle", "updatedAt": "2026-12-25T10:00:00Z", "preview": "Three routes stand out", "unseen": False, "question": False}]}]})
            if u.path == "/v1/thread" and q.get("workspace") == W:
                return self.out({"rev": S["rev"], "id": q["id"], "workspace": W, "title": "Fix the calculator", "status": S["status"], "note": "⌂ local only", "error": "",
                                 "question": Q if S["asked"] else None,
                                 "items": [{"id": str(n), "at": "", "kind": k, "text": t, "detail": d, "status": s} for n, (k, t, d, s) in enumerate(S["items"])]})
            if u.path == "/v1/wait":
                cv.wait_for(lambda: S["rev"] != int(q["since"]), 10)
                return self.out({"rev": S["rev"]})
        self.out({"error": "no such thread"}, 409)

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/pair":
            return self.out({"token": "test"}) if b["code"].replace("-", "") == "ABCDEFGH" else self.out({"error": "Wrong code"}, 403)
        if not self.ok():
            return self.out({"error": "This phone is not paired"}, 401)
        with cv:
            if self.path == "/v1/answer" and b["value"] == "Yes" and b["requestId"] == "q1":
                S["asked"] = False
                threading.Thread(target=finish).start()
            elif self.path == "/v1/send":
                S["items"] += [("user", b["text"], "", ""), ("hambe", "You said: " + b["text"], "", "")]
            elif self.path == "/v1/threads":
                S["rev"] += 1
                cv.notify_all()
                return self.out({"workspace": W, "id": "t1"})
            S["rev"] += 1
            cv.notify_all()
        self.out({})


ThreadingHTTPServer(("127.0.0.1", 8787), H).serve_forever()
