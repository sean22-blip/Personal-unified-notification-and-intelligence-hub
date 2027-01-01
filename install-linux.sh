#!/usr/bin/env bash
# Builds and starts the hub, then makes it open when you log in to your Linux desktop.
set -euo pipefail
root="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$root"

command -v docker >/dev/null || { echo "Docker is not installed. See https://docs.docker.com/engine/install/ and run this again."; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "The Docker Compose plugin is missing. Install docker-compose-plugin and run this again."; exit 1; }
if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running, or your user may not use it. Try:"
  echo "  sudo systemctl enable --now docker"
  echo "  sudo usermod -aG docker \"\$USER\"   (then log out and in; this group has root-level access)"
  exit 1
fi

if [ ! -f .env ]; then cp .env.example .env; chmod 600 .env; fi
chmod +x autostart/linux/open-hub.sh
docker compose up -d --build

autostart="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$autostart" "$apps"
for file in "$autostart/unified-hub.desktop" "$apps/unified-hub.desktop"; do
  cat > "$file" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Unified Hub
Comment=Calendar, mail, tasks and mentions on one page
Exec="$root/autostart/linux/open-hub.sh"
Icon=$root/hub/static/icon.svg
Terminal=false
Categories=Office;
DESKTOP
done

if command -v systemctl >/dev/null && systemctl list-unit-files docker.service 2>/dev/null | grep -q '^docker.service' \
   && ! systemctl is-enabled docker >/dev/null 2>&1; then
  echo "One more step, so Docker starts with the computer: sudo systemctl enable docker"
fi
echo "Done. The dashboard opens each time you log in, and from your app menu as Unified Hub."
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then (setsid autostart/linux/open-hub.sh >/dev/null 2>&1 &); fi
