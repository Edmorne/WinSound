#!/usr/bin/env bash
# WinSound'u kaldirir (apt paketlerine dokunmaz).  Kullanim: bash uninstall.sh
set -uo pipefail
systemctl --user disable --now winsound.service winsound-airplay.service 2>/dev/null
rm -f "$HOME/.config/systemd/user/winsound.service" "$HOME/.config/systemd/user/winsound-airplay.service"
systemctl --user daemon-reload
rm -rf "$HOME/.local/share/winsound"
rm -f "$HOME/.local/bin/winsound" "$HOME/.local/share/applications/winsound.desktop"
echo "WinSound kaldirildi."
echo "Paketleri de silmek istersen: sudo apt remove shairport-sync python3-aiohttp"
