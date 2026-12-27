#!/bin/sh
# Install the mx4 daemon as a systemd --user service for the current user.
set -eu

MX4_BIN="${MX4_BIN:-$(command -v mx4 || true)}"
if [ -z "$MX4_BIN" ]; then
    echo "mx4 not found on PATH. Activate the virtualenv or pip install the package first." >&2
    exit 1
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/mx4d.service"

mkdir -p "$UNIT_DIR"
sed "s|@MX4_BIN@|$MX4_BIN|g" "$ROOT/packaging/systemd/mx4d.service.in" > "$UNIT"
echo "wrote $UNIT"
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload
    echo "next: systemctl --user enable --now mx4d"
    echo "logs: journalctl --user -u mx4d -f"
else
    echo "systemctl not found; the unit was installed but not reloaded."
fi
