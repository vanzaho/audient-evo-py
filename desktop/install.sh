#!/bin/bash
# Install the evoqt GUI for the current user and add it to the app menu.
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
    echo "Run as your normal user (no sudo) - installs into ~/.local."
    exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA/audient-evo-py"
BIN="$HOME/.local/bin/evoqt"
ICON="$DATA/icons/hicolor/scalable/apps/audient-evo.svg"
DESKTOP="$DATA/applications/audient-evo.desktop"

if ! python3 -c "import PyQt6.QtWidgets" 2>/dev/null; then
    if command -v apt-get &>/dev/null; then
        echo "PyQt6 missing - installing python3-pyqt6 (needs sudo)..."
        sudo apt-get install -y python3-pyqt6
    else
        echo "Error: PyQt6 missing. Install it (e.g. pacman -S python-pyqt6, dnf install python3-pyqt6)."
        exit 1
    fi
fi

echo "Copying app to $APP_DIR..."
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/evo"
cp "$REPO"/{evoqt.py,evotui.py} "$APP_DIR/"
cp "$REPO"/evo/*.py "$APP_DIR/evo/"

mkdir -p "$(dirname "$BIN")" "$(dirname "$ICON")" "$(dirname "$DESKTOP")"
cat > "$BIN" <<EOF
#!/bin/sh
exec python3 "$APP_DIR/evoqt.py" "\$@"
EOF
chmod +x "$BIN"

cp "$REPO/desktop/audient-evo.svg" "$ICON"
sed "s|@BIN@|$BIN|" "$REPO/desktop/audient-evo.desktop" > "$DESKTOP"

command -v update-desktop-database &>/dev/null && update-desktop-database "$DATA/applications" || true
command -v gtk-update-icon-cache &>/dev/null && gtk-update-icon-cache -q -t "$DATA/icons/hicolor" || true

echo "Installed: 'Audient EVO' in the app menu, or run: $BIN"
if ! id -nG | grep -qw dialout; then
    echo "Note: this session is not in the 'dialout' group yet - log out/in before launching."
fi
