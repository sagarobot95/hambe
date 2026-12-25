#!/usr/bin/env bash
# Runs in the app's container: the private screen, its web view, and pi-gui.
set -euo pipefail
export DISPLAY=:1
umask 077
tigervncpasswd -f <<<"$HAMBE_WINDOW_KEY" >/tmp/key
unset HAMBE_WINDOW_KEY
Xvnc :1 -geometry 1440x900 -depth 24 -rfbport -1 -rfbunixpath /tmp/vnc -SecurityTypes VncAuth -PasswordFile /tmp/key \
     -AlwaysShared -AcceptSetDesktopSize -nolisten tcp -nolisten local >/tmp/xvnc.log 2>&1 &
for _ in $(seq 100); do [ -S /tmp/vnc ] && [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.05; done
mkdir -p /tmp/web && cp -r /opt/novnc/core /opt/novnc/vendor /hambe/pi/app/web/. /tmp/web/
# noVNC first tries out H.264 on the graphics card and waits for the answer, which may never come. This screen never sends H.264.
sed -i 's/^supportsWebCodecsH264Decode = await .*$//' /tmp/web/core/util/browser.js
websockify --web /tmp/web --unix-target=/tmp/vnc 127.0.0.1:6080 >/tmp/web.log 2>&1 &
python3 /hambe/pi/app/relay.py unix:/hambe/sock/window tcp:127.0.0.1:6080 &
openbox --config-file /hambe/pi/app/openbox.xml >/tmp/openbox.log 2>&1 &
# --no-sandbox: Chromium's own sandbox needs rights this container doesn't have; the container is the sandbox.
export GDK_SCALE="${HAMBE_APP_SCALE%%.*}"
PHONE_ARGS=()
if [ "${HAMBE_PHONE:-0}" = 1 ]; then
  PHONE_ARGS=(--remote-debugging-port=9222)     # inside this container only, which has no network
  ELECTRON_RUN_AS_NODE=1 /opt/pi-gui/pi-gui /hambe/pi/phone/gateway.js >/tmp/phone.log 2>&1 &
fi
exec dbus-run-session -- /opt/pi-gui/pi-gui --no-sandbox --disable-gpu --disable-dev-shm-usage --force-device-scale-factor="$HAMBE_APP_SCALE" "${PHONE_ARGS[@]}" ${HAMBE_APP_ARGS:-}
