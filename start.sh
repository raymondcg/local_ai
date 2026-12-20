#!/usr/bin/env bash
# Raspberry Pi (or any Linux host) entrypoint for Open WebUI + ngrok.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Read KEY from .env without bash expansion (safe for $ in values) and strip CR.
env_get() {
  local key="$1"
  local file=".env"
  local line=""
  [[ -f "$file" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "$line" || "$line" == \#* ]] && continue
    if [[ "$line" == "${key}="* ]]; then
      printf '%s' "${line#${key}=}"
      return 0
    fi
  done <"$file"
}

compose() {
  if docker compose version >/dev/null 2>&1; then
    docker compose "$@"
  elif command -v docker-compose >/dev/null 2>&1; then
    docker-compose "$@"
  else
    echo "error: neither 'docker compose' nor 'docker-compose' is available" >&2
    exit 1
  fi
}

require_env() {
  local missing=0
  local basalt_url ngrok_token ngrok_url api_key
  basalt_url="$(env_get BASALT_URL)"
  ngrok_token="$(env_get NGROK_AUTHTOKEN)"
  ngrok_url="$(env_get NGROK_URL)"
  api_key="$(env_get BASALT_API_KEY)"

  if [[ -z "$basalt_url" ]]; then
    echo "error: BASALT_URL is required (LAN URL of Basalt, e.g. http://192.168.1.50:8080)" >&2
    missing=1
  fi
  if [[ -z "$ngrok_token" ]]; then
    echo "error: NGROK_AUTHTOKEN is required (set it in .env; get it from https://dashboard.ngrok.com/get-started/your-authtoken )" >&2
    missing=1
  fi
  if [[ -z "$ngrok_url" ]]; then
    echo "error: NGROK_URL is required (reserved https URL from the ngrok dashboard)" >&2
    missing=1
  fi
  if [[ -z "$api_key" ]]; then
    echo "error: BASALT_API_KEY is required (must match Basalt --api-key on Windows)" >&2
    missing=1
  fi
  if [[ "$missing" -ne 0 ]]; then
    echo "Copy .env.example to .env and fill in the values." >&2
    exit 1
  fi
}

usage() {
  cat <<'EOF'
Usage: ./start.sh [up|down|status|logs|restart]

  up       Start Open WebUI + ngrok (default)
  down     Stop and remove containers
  status   Show compose service status
  logs     Follow container logs
  restart  Recreate containers so .env changes (e.g. BASALT_URL) apply
EOF
}

cmd="${1:-up}"

case "$cmd" in
  up|start)
    require_env
    compose up -d
    port="$(env_get Openwebui_Port)"
    echo "Open WebUI: http://localhost:${port:-3000}"
    echo "ngrok: $(env_get NGROK_URL) -> $(env_get BASALT_URL)"
    echo "Auth: Basalt API key (Bearer). Logs: ./start.sh logs ngrok"
    ;;
  down|stop)
    compose down
    ;;
  status|ps)
    compose ps
    ;;
  logs)
    shift || true
    compose logs -f "$@"
    ;;
  restart)
    require_env
    # Recreate so Compose re-interpolates .env (compose restart keeps old env).
    compose up -d --force-recreate
    echo "Recreated stack against $(env_get BASALT_URL)"
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    echo "error: unknown command '$cmd'" >&2
    usage
    exit 1
    ;;
esac
