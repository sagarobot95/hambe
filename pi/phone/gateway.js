// The phone's way into the Hambe app. Runs in the app's container, which has no network: it listens on a socket that only the
// Tailscale container shares. It works the hidden window that pi-gui keeps for the phone, so what the phone opens never
// changes the laptop's screen, and everything typed on the phone goes through Hambe's rules like typing on the laptop.
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");

const SOCK = process.env.HAMBE_PHONE_SOCK || "/hambe/phone-sock/api";
const DIR = process.env.HAMBE_PHONE_DIR || "/hambe/phone";
const PAIR = `${DIR}/pair.json`, DEVICES = `${DIR}/devices.json`;
const MAX_BODY = 200_000, WAIT_MS = 25_000;

const hash = (s) => crypto.createHash("sha256").update(String(s)).digest("hex");
const read = (f, none) => { try { return JSON.parse(fs.readFileSync(f, "utf8")); } catch { return none; } };
const write = (f, d) => { fs.writeFileSync(`${f}.new`, JSON.stringify(d), { mode: 0o600 }); fs.renameSync(`${f}.new`, f); };
class Refused extends Error { constructor(status, text) { super(text); this.status = status; } }

// ---- the phone's window
let page, rev = Date.now();
const waiting = new Set();
let bumping;
const changed = () => { bumping ??= setTimeout(() => { bumping = undefined; rev++; for (const w of waiting) w(); waiting.clear(); }, 150); };

// Runs in the window: everything the gateway needs from pi-gui.
const HELPERS = `(() => {
  if (window.hambe) return;
  const CHATS = ${JSON.stringify(process.env.HAMBE_CHATS || "")};
  const app = window.piApp, ping = () => window.hambeChanged("");
  app.onStateChanged(ping); app.onSelectedTranscriptChanged(ping);
  const errors = {};
  const cut = (s, n) => (s = typeof s === "string" ? s : s == null ? "" : JSON.stringify(s)).length > n ? s.slice(0, n) + "…" : s;
  const find = (st, ws, id) => { const s = st.workspaces.find(w => w.id === ws)?.sessions.find(s => s.id === id); if (!s) throw new Error("no such thread"); return s; };
  const ui = (st, ws, id) => Object.entries(st.sessionExtensionUiBySession).find(([k]) => k.includes(ws) && k.endsWith(id))?.[1];
  const question = (st, ws, id) => { const q = ui(st, ws, id)?.pendingDialogs?.[0];
    return q ? { requestId: q.requestId, kind: q.kind, title: q.title, message: q.message ?? "", options: q.options ?? [], initial: q.initialValue ?? "" } : null; };
  const open = async (ws, id) => { let st = await app.getState(); find(st, ws, id);
    if (st.selectedWorkspaceId !== ws || st.selectedSessionId !== id || st.activeView !== "threads") st = await app.selectSession({ workspaceId: ws, sessionId: id });
    return app.getState(); };
  const send = (ws, id, text, opts) => { delete errors[id]; app.submitComposer(text, opts).then(st => { if (st?.lastError) errors[id] = st.lastError; }, e => { errors[id] = String(e.message ?? e); }).finally(ping); };
  window.hambe = {
    async list() { const st = await app.getState();
      return st.workspaces.map(w => ({ id: w.id, name: w.name ?? w.path.split("/").pop(), chat: !!CHATS && w.path === CHATS, threads: w.sessions.filter(s => !s.archivedAt).map(s => ({
        id: s.id, title: s.title, status: s.status, updatedAt: s.updatedAt, preview: cut(s.preview, 160), unseen: !!s.hasUnseenUpdate, question: !!question(st, w.id, s.id) }))
        .sort((a, b) => a.updatedAt < b.updatedAt ? 1 : -1) })); },
    async thread(ws, id) { const st = await open(ws, id), s = find(st, ws, id);
      let t; for (let i = 0; i < 40; i++) { t = await app.getSelectedTranscript(); if (t?.sessionId === id) break; await new Promise(k => setTimeout(k, 50)); }
      const items = (t?.sessionId === id ? t.transcript : []).slice(-300).map(m => ({ id: m.id, at: m.createdAt,
        ...(m.kind === "message" ? { kind: m.role === "user" ? "user" : m.role === "assistant" ? "hambe" : "note", text: cut(m.text, 20000), detail: "", status: "" }
          : m.kind === "tool" ? { kind: "tool", text: cut(m.label, 400), detail: cut(m.detail, 4000), status: m.status }
          : { kind: "note", text: cut(m.label, 400), detail: cut(m.detail, 1000), status: "" }) }));
      const statuses = (ui(st, ws, id)?.statuses ?? []).map(x => x.text).join(" · ");
      return { id, workspace: ws, title: s.title, status: s.status, note: statuses, error: errors[id] ?? "", question: question(st, ws, id), items }; },
    async send(ws, id, text) { const st = await open(ws, id); send(ws, id, text, find(st, ws, id).status === "running" ? { deliverAs: "followUp" } : undefined); },
    async create(ws, text, worktree) { const before = new Set((await app.getState()).workspaces.flatMap(w => w.sessions.map(s => s.id)));
      if (!(await app.getState()).workspaces.some(w => w.id === ws)) throw new Error("no such project");
      const failed = {}; app.startThread({ rootWorkspaceId: ws, environment: worktree ? "worktree" : "local", prompt: text }).catch(e => { failed.e = e; });
      for (let i = 0; i < 300; i++) { if (failed.e) throw failed.e;
        const st = await app.getState();
        for (const w of st.workspaces) for (const s of w.sessions) if (!before.has(s.id) && s.id === st.selectedSessionId) return { workspace: w.id, id: s.id };
        await new Promise(k => setTimeout(k, 100)); }
      throw new Error("the thread did not start"); },
    async stop(ws, id) { await open(ws, id); await app.cancelCurrentRun(); },
    async archive(ws, id) { find(await app.getState(), ws, id); await app.archiveSession({ workspaceId: ws, sessionId: id }); },
    async answer(ws, id, requestId, value) { const q = question(await app.getState(), ws, id);
      if (!q || q.requestId !== requestId) throw new Error("that question is no longer open");
      if (value !== null && q.kind === "select" && !q.options.includes(value)) throw new Error("not one of the answers");
      await app.respondToHostUiRequest(ws, id, value === null ? { requestId, cancelled: true } : q.kind === "confirm" ? { requestId, confirmed: value === "Yes" } : { requestId, value }); },
  };
})()`;

async function findPage() {
  const list = await (await fetch("http://127.0.0.1:9222/json")).json();
  for (const p of list.filter((x) => x.type === "page")) {
    const ws = new WebSocket(p.webSocketDebuggerUrl);
    await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
    let n = 0;
    const calls = new Map();
    ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id) { calls.get(m.id)?.(m); calls.delete(m.id); } else if (m.method === "Runtime.bindingCalled") changed(); };
    const call = (method, params = {}) => new Promise((ok) => { calls.set(++n, ok); ws.send(JSON.stringify({ id: n, method, params })); });
    const run = async (expression) => {
      const r = (await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result;
      if (r?.exceptionDetails) throw new Refused(409, (r.exceptionDetails.exception?.description ?? r.exceptionDetails.text).split("\n")[0].replace(/^Error: |Error invoking remote method '[^']*': (Error: )?/g, ""));
      return r?.result?.value;
    };
    if (await run("window.hambePhone === 1 && !!window.piApp")) {
      ws.onclose = () => { page = undefined; for (const c of calls.values()) c({}); };
      await call("Runtime.enable");
      await call("Runtime.addBinding", { name: "hambeChanged" });
      await run(HELPERS);
      return run;
    }
    ws.close();
  }
  throw new Refused(503, "Hambe is still starting");
}

// One at a time: the window has one open thread.
let queue = Promise.resolve();
const ask = (name, ...args) => {
  const r = queue.then(async () => {
    page ??= await findPage().catch((e) => { throw e instanceof Refused ? e : new Refused(503, "Hambe is still starting"); });
    return page(`window.hambe.${name}(${args.map((a) => JSON.stringify(a)).join(",")})`);
  });
  queue = r.catch(() => {});
  return r;
};

// ---- pairing
function pair({ code, name }) {
  const p = read(PAIR);
  if (!p || p.until < Date.now()) throw new Refused(403, "No pairing is open. Run hambe --pair on the laptop.");
  if (hash(String(code ?? "").toUpperCase().replace(/[^A-Z0-9]/g, "")) !== p.hash) {
    if ((p.wrong = (p.wrong ?? 0) + 1) >= 5) fs.rmSync(PAIR); else write(PAIR, p);
    throw new Refused(403, "Wrong code");
  }
  fs.rmSync(PAIR);
  const token = crypto.randomBytes(32).toString("base64url");
  write(DEVICES, [...read(DEVICES, []), { name: String(name ?? "iPhone").slice(0, 60), hash: hash(token), since: new Date().toISOString() }]);
  return { token };
}
const known = (req) => {
  const t = /^Bearer (\S+)$/.exec(req.headers.authorization ?? "")?.[1];
  return !!t && read(DEVICES, []).some((d) => d.hash === hash(t));
};

const str = (v, what, max = 100_000) => { if (typeof v !== "string" || !v.trim() || v.length > max) throw new Refused(400, `${what} is missing or too long`); return v; };
async function handle(req, url, body) {
  const route = `${req.method} ${url.pathname}`;
  if (route === "POST /v1/pair") return pair(body);
  if (!known(req)) throw new Refused(401, "This phone is not paired");
  const ws = () => str(body.workspace ?? url.searchParams.get("workspace"), "workspace", 1000);
  const id = () => str(body.id ?? url.searchParams.get("id"), "id", 200);
  switch (route) {
    case "GET /v1/projects": { const r = rev; return { rev: r, projects: await ask("list") }; }
    case "GET /v1/thread": { const r = rev; return { rev: r, ...(await ask("thread", ws(), id())) }; }
    case "GET /v1/wait":
      if (Number(url.searchParams.get("since")) === rev) await new Promise((ok) => { waiting.add(ok); setTimeout(() => { waiting.delete(ok); ok(); }, WAIT_MS); });
      return { rev };
    case "POST /v1/threads": return ask("create", ws(), str(body.text, "text"), body.worktree === true);
    case "POST /v1/send": await ask("send", ws(), id(), str(body.text, "text")); return {};
    case "POST /v1/stop": await ask("stop", ws(), id()); return {};
    case "POST /v1/archive": await ask("archive", ws(), id()); return {};
    case "POST /v1/answer": await ask("answer", ws(), id(), str(body.requestId, "requestId", 200), typeof body.value === "string" ? body.value : null); return {};
  }
  throw new Refused(404, "unknown request");
}

const server = http.createServer(async (req, res) => {
  let status = 200, out;
  try {
    let raw = "";
    req.setEncoding("utf8");
    for await (const c of req) if ((raw += c).length > MAX_BODY) throw new Refused(413, "too long");
    let body = {};
    if (raw) { try { body = JSON.parse(raw) ?? {}; } catch { throw new Refused(400, "not JSON"); } }
    out = await handle(req, new URL(req.url, "http://hambe"), body);
  } catch (e) {
    status = e.status ?? 500;
    out = { error: e.message };
  }
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  res.end(JSON.stringify(out));
});
fs.rmSync(SOCK, { force: true });
process.umask(0o077);
server.listen(SOCK);
