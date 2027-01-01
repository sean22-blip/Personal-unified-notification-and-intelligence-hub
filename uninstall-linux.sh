#!/usr/bin/env bash
# Stops the hub and removes its launchers. Your saved data stays in Docker.
root="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/unified-hub.desktop" "${XDG_DATA_HOME:-$HOME/.local/share}/applications/unified-hub.desktop"
docker compose --project-directory "$root" down
echo "Removed. To erase the saved data too, run: docker volume rm unified-hub_hub-data"
