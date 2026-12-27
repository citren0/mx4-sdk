#!/bin/sh
# Install a GNOME/X11 autostart entry for sessions without systemd --user.
set -eu

MX4_BIN="${MX4_BIN:-$(command -v mx4 || true)}"
if [ -z "$MX4_BIN" ]; then
    echo "mx4 not found on PATH. Activate the virtualenv or pip install the package first." >&2
    exit 1
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
ENTRY="$AUTOSTART_DIR/mx4-daemon.desktop"

mkdir -p "$AUTOSTART_DIR"
sed "s|@MX4_BIN@|$MX4_BIN|g" "$ROOT/packaging/autostart/mx4-daemon.desktop.in" > "$ENTRY"
echo "wrote $ENTRY"
