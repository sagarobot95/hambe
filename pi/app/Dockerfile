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
  && mkdir /novnc && cd /novnc && npm pack @novnc/novnc@1.7.0 && tar xzf *.tgz && chmod -R a+rX /x /novnc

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
