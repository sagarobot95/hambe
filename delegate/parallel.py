"""Parallel cloud builds: a small scheduler that runs in background threads inside the MCP server.

- At most `max_parallel` cloud builds at once (default 3).
- A module waits for the modules it depends on (plan.dependencies) that are in the same job; if one of them fails,
  it is skipped.
- Before starting a build, `quota_ok(module)` must say yes; otherwise the module is skipped (quota).
- After `stop_after` failures (build or check), no new builds start; queued ones are skipped.
- `build(module)` returns (ok, text); `checks(module)` returns (ok, text). Both run in the worker thread.
Thread-safe; nothing here writes to stdout.
"""
import threading
import time
import uuid

STATES = ("queued", "running", "checking", "passed", "failed", "skipped")
_JOBS = {}
_JOBS_LOCK = threading.Lock()


class Job:
    def __init__(self, modules, deps, build, checks, quota_ok, max_parallel=3, stop_after=2):
        self.id = uuid.uuid4().hex[:8]
        self.order = list(modules)
        self.deps = {m: set(deps.get(m, ())) & set(modules) for m in modules}
        self._build, self._checks, self._quota_ok = build, checks, quota_ok
        self.max_parallel = max(1, int(max_parallel))
        self.stop_after = max(1, int(stop_after))
        self.state = {m: "queued" for m in modules}
        self.text = {m: "" for m in modules}
        self.why = {m: "" for m in modules}
        self.started = {}
        self.finished = {}
        self.reported = set()
        self.failures = 0
        self.stopped = ""
        self.cv = threading.Condition()
        self.created = time.time()
        self._cycle_check()

    def _cycle_check(self):
        seen, stack = set(), set()

        def visit(m):
            if m in stack:
                return True
            if m in seen:
                return False
            seen.add(m)
            stack.add(m)
            cyc = any(visit(d) for d in self.deps[m])
            stack.discard(m)
            return cyc
        for m in self.order:
            if visit(m):     # a cycle in the plan: ignore dependencies rather than deadlock
                self.deps = {k: set() for k in self.order}
                self.cycle_note = "the plan's dependencies form a cycle; they were ignored"
                return
        self.cycle_note = ""

    # ---- scheduling -------------------------------------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._run, name=f"hambe-job-{self.id}", daemon=True).start()
        return self

    def _running(self):
        return sum(1 for s in self.state.values() if s in ("running", "checking"))

    def _next(self):
        for m in self.order:
            if self.state[m] != "queued":
                continue
            bad = [d for d in self.deps[m] if self.state[d] in ("failed", "skipped")]
            if bad:
                self._finish(m, "skipped", f"depends on {', '.join(sorted(bad))}, which did not pass")
                continue
            if all(self.state[d] == "passed" for d in self.deps[m]):
                return m
        return None

    def _finish(self, m, state, why="", text=None):
        self.state[m] = state
        self.why[m] = why
        if text is not None:
            self.text[m] = text
        self.finished[m] = time.time()
        if state == "failed":
            self.failures += 1
        self.cv.notify_all()

    def _run(self):
        with self.cv:
            while True:
                if self.failures >= self.stop_after and not self.stopped:
                    self.stopped = f"stopped starting new builds after {self.failures} failures"
                    for m in self.order:
                        if self.state[m] == "queued":
                            self._finish(m, "skipped", self.stopped)
                while self._running() < self.max_parallel and not self.stopped:
                    m = self._next()
                    if m is None:
                        break
                    ok, why = self._quota_ok(m)
                    if not ok:
                        self._finish(m, "skipped", why)
                        continue
                    self.state[m] = "running"
                    self.started[m] = time.time()
                    threading.Thread(target=self._work, args=(m,), name=f"hambe-build-{m}", daemon=True).start()
                if self.done():
                    self.cv.notify_all()
                    return
                self.cv.wait(timeout=5)

    def _work(self, m):
        try:
            ok, text = self._build(m)
        except Exception as e:  # noqa: BLE001
            ok, text = False, f"build crashed: {e}"
        if not ok:
            with self.cv:
                self._finish(m, "failed", "build failed", text)
            return
        with self.cv:
            self.state[m] = "checking"
            self.text[m] = text
            self.cv.notify_all()
        try:
            cok, ctext = self._checks(m)
        except Exception as e:  # noqa: BLE001
            cok, ctext = False, f"checks crashed: {e}"
        with self.cv:
            self._finish(m, "passed" if cok else "failed", "" if cok else "a required check failed",
                         text + "\n\n" + ctext)

    # ---- reporting --------------------------------------------------------------------------------------------
    def done(self):
        return all(s in ("passed", "failed", "skipped") for s in self.state.values())

    def wait(self, seconds):
        """Block until something finishes that has not been reported yet, the job is done, or `seconds` pass."""
        end = time.time() + max(0, seconds)
        with self.cv:
            while not self.done() and not self._unreported() and time.time() < end:
                self.cv.wait(timeout=min(5, max(0.05, end - time.time())))

    def _unreported(self):
        return [m for m in self.order if m in self.finished and m not in self.reported]

    def status(self, full=False):
        with self.cv:
            now = time.time()
            rows = []
            for m in self.order:
                s = self.state[m]
                t = ""
                if m in self.started:
                    t = f" {(self.finished.get(m, now) - self.started[m]):.0f}s"
                rows.append(f"- {m}: {s.upper()}{t}" + (f" ({self.why[m]})" if self.why[m] else "")
                            + (f" waiting for {', '.join(sorted(d for d in self.deps[m] if self.state[d] != 'passed'))}"
                               if s == "queued" and any(self.state[d] != "passed" for d in self.deps[m]) else ""))
            new = self._unreported() if not full else [m for m in self.order if m in self.finished]
            details = [f"### {m}: {self.state[m].upper()}\n{self.text[m]}" for m in new if self.text[m]]
            self.reported.update(new)
            head = f"Job {self.id}: " + ("DONE" if self.done() else "running") + \
                   f" ({sum(s == 'passed' for s in self.state.values())} passed, {self.failures} failed, " \
                   f"{sum(s == 'skipped' for s in self.state.values())} skipped, {self._running()} running)"
            notes = [n for n in (self.stopped, self.cycle_note) if n]
            return "\n".join([head] + notes + rows + ([""] + details if details else []))


def submit(job):
    with _JOBS_LOCK:
        _JOBS[job.id] = job
    return job.start()


def get(job_id):
    with _JOBS_LOCK:
        return _JOBS.get(job_id)
