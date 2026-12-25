// Two tabs in pi-gui's sidebar: Chats (the web and planning) and Projects (work on files). Only the look: what a chat may do
// is decided in pi/hambe.ts and pi/bridge.py. pi-gui draws the sidebar itself; this adds the tabs and marks its rows.
(() => {
  const root = document.documentElement, NAME = "Chats";
  const last = { chats: "", projects: "" };
  const set = (el, k, v) => { if (el.dataset[k] !== v) el.dataset[k] = v; };
  const show = (tab) => { set(root, "hambeTab", tab); try { localStorage.setItem("hambe.tab", tab); } catch {} draw(); };
  let tab; try { tab = localStorage.getItem("hambe.tab"); } catch {}
  root.dataset.hambeTab = tab === "chats" ? "chats" : "projects";

  // A new thread starts where the open tab says: in Chats, or in the last project used.
  const pick = () => {
    const s = document.querySelector(".new-thread__workspace");
    if (!s) return;
    const chat = [...s.options].find((o) => o.text === NAME), now = s.selectedOptions[0];
    if (now && now !== chat) last.projects = now.value;
    const want = root.dataset.hambeTab === "chats" ? chat : now === chat ? [...s.options].find((o) => o.value === last.projects) ?? [...s.options].find((o) => o !== chat) : now;
    if (!want || want === now) return;
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(s, want.value);
    s.dispatchEvent(new Event("change", { bubbles: true }));
  };

  function draw() {
    const add = document.querySelector(".sidebar__new");
    if (add && !document.querySelector(".hambe-tabs")) {
      const bar = document.createElement("div");
      bar.className = "hambe-tabs";
      for (const [id, label] of [["chats", "Chats"], ["projects", "Projects"]]) {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.tab = id; b.textContent = label;
        b.addEventListener("click", () => { show(id); pick(); });
        bar.append(b);
      }
      add.before(bar);
    }
    for (const b of document.querySelectorAll(".hambe-tabs button")) b.setAttribute("aria-pressed", String(b.dataset.tab === root.dataset.hambeTab));
    for (const r of document.querySelectorAll(".sidebar .session-row"))
      set(r, "hambeKind", r.querySelector(".session-row__context")?.textContent.trim() === NAME || r.closest(".workspace-group")?.dataset.hambeKind === "chats" ? "chats" : "projects");
    for (const g of document.querySelectorAll(".sidebar .workspace-group"))
      set(g, "hambeKind", g.querySelector(".workspace-row")?.textContent.trim().startsWith(NAME) ? "chats" : "projects");
    pick();
  }
  let due;
  new MutationObserver(() => { due ??= requestAnimationFrame(() => { due = undefined; draw(); }); }).observe(document, { subtree: true, childList: true, characterData: true });

  // Opening a thread another way (a notification, the search) brings its tab forward.
  let open = "";
  const follow = (st) => {
    const id = st?.activeView === "threads" ? st.selectedSessionId : "";
    if (!id || id === open) return;
    open = id;
    const w = st.workspaces.find((x) => x.sessions.some((s) => s.id === id));
    if (w) show((w.name ?? "") === NAME ? "chats" : "projects");
  };
  const wait = setInterval(() => { if (!window.piApp) return; clearInterval(wait); window.piApp.onStateChanged(follow); draw(); }, 50);
})();
