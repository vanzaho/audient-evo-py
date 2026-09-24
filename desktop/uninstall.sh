#!/bin/bash
# Remove the evoqt GUI installed by desktop/install.sh.
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$DATA/audient-evo-py"
rm -f "$HOME/.local/bin/evoqt" \
    "$DATA/icons/hicolor/scalable/apps/audient-evo.svg" \
    "$DATA/applications/audient-evo.desktop"

command -v update-desktop-database &>/dev/null && update-desktop-database "$DATA/applications" || true
echo "Removed evoqt. Saved configs stay in ~/.config/audient-evo-py/."
