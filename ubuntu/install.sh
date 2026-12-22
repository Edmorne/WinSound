#!/usr/bin/env bash
# WinSound - Ubuntu 22.04 kurulumu
#   PC -> Telefon : WinSound (tarayicidan dinleme, gecikme testi)
#   Telefon -> PC : AirPlay alicisi (shairport-sync)
# Kullanim (tek satir, internetten):
#   wget -qO- https://raw.githubusercontent.com/Edmorne/WinSound/main/ubuntu/install.sh | bash
# veya indirilmis klasorde:  bash install.sh
set -euo pipefail

REPO="Edmorne/WinSound"
PORT=8765
DEST="$HOME/.local/share/winsound"
UNITS="$HOME/.config/systemd/user"
BIN="$HOME/.local/bin"

if [ "$(id -u)" -eq 0 ]; then
  echo "Bunu sudo ile degil, normal kullanicinla calistir."
  exit 1
fi

# AirPlay adi: ortam degiskeni > onceki kurulumdaki ad > varsayilan
# (Varsayilan ad ayri degiskende; ${...:-...} icinde tek tirnak bash'i bozar.)
DEFAULT_NAME="Edizin'Bilgisayarı"
OLD_NAME="$(grep -o -- '-a ".*"' "$UNITS/winsound-airplay.service" 2>/dev/null | sed 's/^-a "//; s/"$//' || true)"
[ -n "$OLD_NAME" ] && DEFAULT_NAME="$OLD_NAME"
AIRPLAY_NAME="${AIRPLAY_NAME:-$DEFAULT_NAME}"

# Betik internetten (wget | bash) calistirildiysa dosyalar yanimizda yok: GitHub'dan indir
SRC="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || pwd)"
if [ ! -f "$SRC/server.py" ]; then
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  echo "==> WinSound GitHub'dan indiriliyor ($REPO)..."
  URL="https://github.com/$REPO/archive/refs/heads/main.tar.gz"
  if command -v wget >/dev/null; then wget -qO- "$URL" | tar xz -C "$TMP"
  else curl -fsSL "$URL" | tar xz -C "$TMP"; fi
  SRC="$(echo "$TMP"/*/ubuntu)"
fi

echo "==> [1/6] Paketler kuruluyor (sifren istenebilir)..."
sudo apt-get update
sudo apt-get install -y python3 python3-aiohttp python3-cryptography pulseaudio-utils shairport-sync avahi-daemon libnotify-bin zenity

echo "==> [2/6] Dosyalar kopyalaniyor: $DEST"
mkdir -p "$DEST" "$UNITS" "$BIN" "$HOME/.local/share/applications"
for f in server.py webmic.py index.html manifest.json icon-180.png icon-512.png winsound.sh uninstall.sh; do
  cp "$SRC/$f" "$DEST/"
done
# Windows'tan kopyalandiysa satir sonlarini duzelt
sed -i 's/\r$//' "$DEST/server.py" "$DEST/webmic.py" "$DEST/winsound.sh" "$DEST/uninstall.sh" "$DEST/index.html" "$DEST/manifest.json"
chmod +x "$DEST/server.py" "$DEST/winsound.sh" "$DEST/uninstall.sh"
ln -sf "$DEST/winsound.sh" "$BIN/winsound"

echo "==> [3/6] AirPlay alicisi ayarlaniyor: \"$AIRPLAY_NAME\""
# Paketle gelen sistem servisi kullanicinin ses oturumuna erisemez; kapatip kullanici servisi kullaniyoruz
sudo systemctl disable --now shairport-sync.service >/dev/null 2>&1 || true
if shairport-sync -V 2>&1 | grep -qi -- '-pa'; then BACKEND=pa; else BACKEND=alsa; fi

cat > "$UNITS/winsound-airplay.service" <<EOF
[Unit]
Description=WinSound AirPlay alicisi (telefon -> PC)
After=pipewire-pulse.service pulseaudio.service network-online.target

[Service]
ExecStart=/usr/bin/shairport-sync -o $BACKEND -a "$AIRPLAY_NAME"
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

echo "==> [4/6] WinSound servisi ayarlaniyor (port $PORT)"
cat > "$UNITS/winsound.service" <<EOF
[Unit]
Description=WinSound - PC sesini telefona yayinlar
After=pipewire-pulse.service pulseaudio.service network-online.target

[Service]
Environment=PYTHONUNBUFFERED=1
Environment=WINSOUND_PORT=$PORT
ExecStart=/usr/bin/python3 $DEST/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now winsound.service winsound-airplay.service
systemctl --user restart winsound.service winsound-airplay.service

echo "==> [5/6] Uygulama menusune kisayol ekleniyor"
cat > "$HOME/.local/share/applications/winsound.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WinSound
Comment=PC sesini telefona gonder / telefondan AirPlay al
Exec=$DEST/winsound.sh pencere
Icon=$DEST/icon-512.png
Terminal=false
Categories=AudioVideo;Audio;
EOF
update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true

echo "==> [6/6] Guvenlik duvari"
if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  sudo ufw allow "$PORT"/tcp comment 'WinSound'
  sudo ufw allow "$((PORT + 100))"/tcp comment 'WinSound mikrofon'
  sudo ufw allow 5353/udp comment 'mDNS (AirPlay bulma)'
  sudo ufw allow 5000/tcp comment 'AirPlay'
  sudo ufw allow 6000:6011/udp comment 'AirPlay ses'
  echo "    ufw kurallari eklendi."
else
  echo "    ufw kapali, ek ayar gerekmiyor."
fi

sleep 2
IP="$(hostname -I | awk '{print $1}')"
echo
echo "===================================================="
echo " Kurulum tamam!"
echo "  PC -> Telefon : Safari'de  http://$IP:$PORT"
echo "  Telefon -> PC : AirPlay listesinde \"$AIRPLAY_NAME\""
echo "  Ikisi de bilgisayar acilinca kendiliginden baslar."
echo "  Durum icin:  winsound durum"
echo "===================================================="
"$DEST/winsound.sh" durum || true
