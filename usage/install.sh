#!/usr/bin/env bash
# Install the Hambe usage widget: systemd user service + GNOME Shell extension.
# Run by the user, not by the builder.
set -euo pipefail

HAMBE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_SRC="$HAMBE_DIR/usage/hambe-usaged.service"
EXT_SRC="$HAMBE_DIR/extensions/hambe-usage@local"
UNIT_DST="$HOME/.config/systemd/user/hambe-usaged.service"
EXT_DST="$HOME/.local/share/gnome-shell/extensions/hambe-usage@local"

echo "==> Installing systemd user service"
mkdir -p "$HOME/.config/systemd/user"
cp "$UNIT_SRC" "$UNIT_DST"
systemctl --user daemon-reload
systemctl --user enable --now hambe-usaged

echo "==> Installing GNOME Shell extension"
mkdir -p "$EXT_DST"
cp -r "$EXT_SRC/." "$EXT_DST/"

# On X11 GNOME Shell a brand-new extension cannot be enabled before a shell
# reload, so enable it via the gsettings key instead. Keep existing entries,
# don't add a duplicate.
EXT_UUID="hambe-usage@local"
current=$(gsettings get org.gnome.shell enabled-extensions)
new=$(python3 "$HAMBE_DIR/usage/gsettings_list.py" add "$current" "$EXT_UUID")
if [ "$new" != "$current" ]; then
    gsettings set org.gnome.shell enabled-extensions "$new"
fi

echo ""
echo "Done. On X11 GNOME Shell you must reload the shell once to load the"
echo "extension: press Alt+F2, type 'r', press Enter."
echo "(On Wayland, log out and back in.)"