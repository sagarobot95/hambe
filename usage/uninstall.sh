#!/usr/bin/env bash
# Uninstall the Hambe usage widget: stop the service, remove the extension.
set -euo pipefail

HAMBE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DST="$HOME/.config/systemd/user/hambe-usaged.service"
EXT_DST="$HOME/.local/share/gnome-shell/extensions/hambe-usage@local"

echo "==> Stopping and disabling systemd user service"
systemctl --user disable --now hambe-usaged 2>/dev/null || true
rm -f "$UNIT_DST"
systemctl --user daemon-reload

echo "==> Removing GNOME Shell extension"
# Remove the uuid from the gsettings key the same way install.sh added it,
# keeping all other entries.
EXT_UUID="hambe-usage@local"
current=$(gsettings get org.gnome.shell enabled-extensions)
new=$(python3 "$HAMBE_DIR/usage/gsettings_list.py" remove "$current" "$EXT_UUID")
if [ "$new" != "$current" ]; then
    gsettings set org.gnome.shell enabled-extensions "$new"
fi
rm -rf "$EXT_DST"

echo "Done."