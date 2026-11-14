#!/usr/bin/env bash
# WinSound yonetimi:  winsound <komut>
set -uo pipefail

PORT="$(systemctl --user show winsound.service -p Environment 2>/dev/null | grep -o 'WINSOUND_PORT=[0-9]*' | cut -d= -f2)"
PORT="${PORT:-8765}"
UNIT_AIR="$HOME/.config/systemd/user/winsound-airplay.service"
SERVICES=(winsound.service winsound-airplay.service)

ip_addr() { hostname -I | awk '{print $1}'; }
url() { echo "http://$(ip_addr):$PORT"; }
airplay_name() { grep -o -- '-a ".*"' "$UNIT_AIR" 2>/dev/null | sed 's/^-a "//; s/"$//'; }

case "${1:-durum}" in
  durum|status)
    for s in "${SERVICES[@]}"; do
      printf '  %-26s %s\n' "$s" "$(systemctl --user is-active "$s")"
    done
    echo "  Telefonda ac      : $(url)"
    echo "  AirPlay adi       : $(airplay_name)"
    ;;
  baslat|start)    systemctl --user start "${SERVICES[@]}" && echo "Baslatildi." ;;
  durdur|stop)     systemctl --user stop "${SERVICES[@]}" && echo "Durduruldu." ;;
  yeniden|restart) systemctl --user restart "${SERVICES[@]}" && echo "Yeniden baslatildi." ;;
  log|logs)        journalctl --user -u winsound.service -u winsound-airplay.service -n 50 -f ;;
  adres|url)       url ;;
  isim|name)
    [ -n "${2:-}" ] || { echo "Kullanim: winsound isim \"Yeni Ad\""; exit 1; }
    case "$2" in *'"'*) echo "Ad cift tirnak (\") iceremez."; exit 1 ;; esac
    NAME_ESC="$(printf '%s' "$2" | sed 's/[&|\\]/\\&/g')"
    sed -i "s|-a \".*\"|-a \"$NAME_ESC\"|" "$UNIT_AIR"
    systemctl --user daemon-reload
    systemctl --user restart winsound-airplay.service
    echo "AirPlay adi: $2"
    ;;
  guncelle|update)
    # En son surumu GitHub'dan indirip yeniden kurar (AirPlay adi korunur)
    # exec: kurulum bu dosyanin ustune yazacagi icin bu betik okunmaya devam etmemeli
    exec bash -c 'wget -qO- "https://raw.githubusercontent.com/Edmorne/WinSound/main/ubuntu/install.sh" | bash'
    ;;
  pencere)
    # Uygulama menusunden acilinca: servisleri baslat ve adresi goster
    systemctl --user start "${SERVICES[@]}" >/dev/null 2>&1
    MSG="Telefonda Safari'de ac:\n<b>$(url)</b>\n\nAirPlay adi: <b>$(airplay_name)</b>"
    if command -v zenity >/dev/null; then
      zenity --info --title="WinSound" --width=360 --text="$MSG" 2>/dev/null
    else
      notify-send "WinSound" "$(url)"
    fi
    ;;
  *)
    echo "Komutlar: durum | baslat | durdur | yeniden | log | adres | isim \"Ad\" | guncelle"
    exit 1
    ;;
esac
