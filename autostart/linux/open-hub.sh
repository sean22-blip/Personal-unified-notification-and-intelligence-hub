#!/usr/bin/env bash
# Waits for the hub, then opens it in its own window.
root="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
setting() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$root/.env" 2>/dev/null | tail -n1 | tr -d '\r"' | sed 's/[[:space:]]*$//'; }
port="$(setting HUB_PORT)"
url="http://localhost:${port:-8000}"
get() {
  if command -v curl >/dev/null; then curl -fsS --noproxy localhost,172.17.0.1 -m 5 "$1" 2>/dev/null
  else wget -q --no-proxy -T 5 -O - "$1" 2>/dev/null; fi
}

up() { get "$url/healthz" >/dev/null; }

if ! up; then
  docker info >/dev/null 2>&1 || systemctl --user start docker-desktop >/dev/null 2>&1
  asked=""
  for _ in $(seq 1 120); do
    if [ -z "$asked" ] && docker info >/dev/null 2>&1; then
      # Also covers a container that was stopped by hand.
      docker compose --project-directory "$root" up -d >/dev/null 2>&1
      asked=1
    fi
    up && break
    sleep 3
  done
fi

# Start Bonsai 2 unless it is already answering. Docker reaches it at this address only, not your network.
bonsai="$(setting BONSAI_DIR)"
if [ -n "$bonsai" ] && [ -x "$bonsai/scripts/start_llama_server.sh" ] && ! get http://172.17.0.1:8080/health >/dev/null; then
  model="$(setting BONSAI_MODEL)"
  (cd "$bonsai" && BONSAI_HOST=172.17.0.1 BONSAI_MODEL="${model:-4B}" setsid ./scripts/start_llama_server.sh -np 1 >/tmp/bonsai-hub.log 2>&1 &)
fi

show() {
  case "$(setting HUB_BROWSER)" in brave) first=brave-browser ;; edge) first=microsoft-edge ;; chrome) first=google-chrome ;; *) first= ;; esac
  for browser in $first google-chrome google-chrome-stable chromium chromium-browser microsoft-edge brave-browser; do
    if command -v "$browser" >/dev/null; then setsid "$browser" --app="$1" --start-maximized >/dev/null 2>&1 & return; fi
  done
  xdg-open "$1"
}
show "$url"

# Then the Study page, every time. STUDY_AUTO_OPEN=0 turns this off.
[ "$(setting STUDY_AUTO_OPEN)" = "0" ] && exit 0
sleep 2
show "$url/#study"
