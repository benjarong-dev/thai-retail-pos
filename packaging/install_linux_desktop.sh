#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP_FILE="$HOME/.local/share/applications/thai-retail-pos.desktop"
mkdir -p "$(dirname "$DESKTOP_FILE")"

cat << EOF > "$DESKTOP_FILE"
[Desktop Entry]
Version=1.0
Type=Application
Name=Thai Retail POS
Comment=Open-Source Local Point of Sale
Exec=python3 "$APP_DIR/run_pos.py" --port 8090 --open-browser
Path=$APP_DIR
Terminal=true
Categories=Office;Finance;
EOF

chmod +x "$DESKTOP_FILE"
echo "Installed Thai Retail POS desktop launcher at $DESKTOP_FILE"
