#!/usr/bin/env bash
# Open WebUI moved to the local-ui project. ngrok now runs on the Windows Basalt host.
set -euo pipefail
echo "Open WebUI is started from the local-ui repo (compose)." >&2
echo "On the Windows machine running Basalt: .\\start.ps1 serve --detach && .\\start.ps1 ngrok-up" >&2
exit 1
