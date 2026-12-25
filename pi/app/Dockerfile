# The Hambe app: pi-gui (github.com/minghinmatthewlam/pi-gui, MIT), pinned, drawn on a private screen (Xvnc) that
# pi/app/start shows in a window. It runs without a network, so nothing in it can reach a cloud model.
# Built by pi/app/start.
FROM node:24-bookworm-slim AS app
ADD --checksum=sha256:4116a0a3bc73a3d0872cdb556f860be2ba2a640f4991cf327e7744e1d1f117b1 \
    https://github.com/minghinmatthewlam/pi-gui/releases/download/v1.0.1/pi-gui_1.0.1_amd64.deb /pi-gui.deb
RUN dpkg-deb -x /pi-gui.deb /x && cd /x/opt/pi-gui/resources \
  && npx -y @electron/asar@3.4.1 extract app.asar app && rm -r app.asar app.asar.unpacked \
  # A project's own .pi folder must never load: its code would run inside the app, next to Hambe's rules.
  && f=app/node_modules/@earendil-works/pi-coding-agent/dist/core/settings-manager.js \
  && test "$(grep -c 'options.projectTrusted ?? true' $f)" = 1 && test "$(grep -c 'projectTrusted = true' $f)" -ge 1 \
  && sed -i 's/options\.projectTrusted ?? true/false/; s/projectTrusted = true/projectTrusted = false/' $f \
  # A message that Hambe refuses starts no run; without this the thread would show "Working" for ever.
  && f=app/node_modules/@pi-gui/pi-sdk-driver/dist/session-supervisor.js \
  && test "$(grep -c 'record.promptStarting = true;' $f)" = 1 && test "$(grep -c '^            if (isExtensionCommand) {$' $f)" = 1 \
  && sed -i -e 's/record\.promptStarting = true;/& record.lastBefore = session.messages.at(-1);/' \
       -e 's/^            if (isExtensionCommand) {$/            if (runId \&\& record.runningRunId === runId \&\& !session.isStreaming \&\& session.messages.at(-1) === record.lastBefore) { record.status = "idle"; record.runningRunId = undefined; await this.syncRecordAfterSessionMutation(record, { emitUpdate: true }); }\n&/' $f \
  && mkdir /novnc && chmod -R a+rX /x && cd /novnc && npm pack @novnc/novnc@1.7.0 && tar xzf *.tgz && chmod -R a+rX /x /novnc

# With HAMBE_PHONE=1 the app keeps a second, hidden window: the one the phone works in (pi/phone/gateway.js).
RUN <<'P' node
const fs = require("fs"), f = "/x/opt/pi-gui/resources/app/out/main/main.js";
let s = fs.readFileSync(f, "utf8");
const put = (a, b) => { if (s.split(a).length !== 2) throw new Error("patch no longer fits: " + a); s = s.replace(a, () => b); };
put('  window.once("ready-to-show", () => {\n    if (!backgroundTestMode) {', '  window.once("ready-to-show", () => {\n    if (!backgroundTestMode && !window.hambePhone) {');
put("\n  createAppWindow();\n", `\n  createAppWindow();
  if (process.env.HAMBE_PHONE === "1") {
    const phone = createAppWindow();
    phone.hambePhone = true;
    phone.webContents.setBackgroundThrottling(false);
    phone.webContents.on("did-finish-load", () => phone.webContents.executeJavaScript("window.hambePhone = 1; 0"));
  }\n`);
fs.writeFileSync(f, s);
// Hambe's colours in place of pi-gui's default ones, and its stylesheet (pi/app/web/hambe.css, read when the app starts).
const dir = "/x/opt/pi-gui/resources/app/out/renderer/", js = dir + "assets/" + fs.readdirSync(dir + "assets").find((n) => /^index-.*\.js$/.test(n));
for (const file of [f, js]) {
  let t = fs.readFileSync(file, "utf8"), n = 0;
  const swap = (re, to) => { t = t.replace(re, () => (n++, to)); };
  swap(/"#ffffff",\s*"#282825",\s*"#526795"/, '"#fffcf0", "#1c0b04", "#a93d1b"');
  swap(/"#1d1d1c",\s*"#eeeeea",\s*"#9aaed8"/, '"#160c07", "#fff3dc", "#ffd302"');
  swap(/name:\s*"Default",\s*description:\s*"The pi-gui palette\."/, 'name: "Hambe", description: "The colours of Hambe\'s icon."');
  if (n !== 3) throw new Error("the colours no longer fit: " + file);
  if (file === js) t = t.replace(/Ask pi (anything|to)/g, "Ask Hambe $1");
  fs.writeFileSync(file, t);
}
const page = fs.readFileSync(dir + "index.html", "utf8");
fs.writeFileSync(dir + "index.html", page.replace("</head>", '<link rel="stylesheet" href="file:///hambe/pi/app/web/hambe.css"><script defer src="file:///hambe/pi/app/web/tabs.js"></script></head>'));
P

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash ca-certificates dbus-x11 fd-find fonts-dejavu-core fonts-liberation fonts-noto-color-emoji libasound2t64 \
      libatspi2.0-0t64 libgbm1 libgtk-3-0t64 libnotify4 libnss3 libsecret-1-0 libuuid1 libxss1 libxtst6 openbox \
      procps python3 ripgrep tigervnc-standalone-server tigervnc-tools websockify xauth xdg-utils \
  && rm -rf /var/lib/apt/lists/* && ln -s /usr/bin/fdfind /usr/local/bin/fd
COPY --from=app /x/opt/pi-gui /opt/pi-gui
COPY --from=app /novnc/package /opt/novnc
# The app's git and terminal run in the worker container (see worker.py): there is no real git here.
RUN ! command -v git && ln -s /hambe/pi/app/worker.py /usr/local/bin/git && ln -s /hambe/pi/app/worker.py /usr/local/bin/worker-shell
ENTRYPOINT ["bash", "/hambe/pi/app/inside.sh"]
