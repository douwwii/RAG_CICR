#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -x .venv/bin/python || ! -f frontend/node_modules/vite/bin/vite.js ]] || ! command -v node >/dev/null; then
  echo 'Installez les dépendances Python et frontend selon README-web.md.' >&2
  exit 1
fi
if [[ ! -s catalogue.sqlite ]]; then
  echo 'Catalogue absent ou vide. Suivez la section Installation de README-web.md pour initialiser le catalogue et son index.' >&2
  exit 1
fi
.venv/bin/python - <<'PY'
import errno
import socket
import sys

for port in (8000, 5173):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            sys.exit(f"Port {port} déjà utilisé. Si Sillage est ouvert, rejoignez http://127.0.0.1:5173.")
PY
backend_pid=''
frontend_pid=''
cleanup() {
  [[ -z "$frontend_pid" ]] || kill "$frontend_pid" 2>/dev/null || true
  [[ -z "$backend_pid" ]] || kill "$backend_pid" 2>/dev/null || true
  wait || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
.venv/bin/python -m uvicorn web.app:app --app-dir src --host 127.0.0.1 --port 8000 &
backend_pid=$!
(cd frontend && exec node node_modules/vite/bin/vite.js) &
frontend_pid=$!
echo 'Application : http://127.0.0.1:5173 — Ctrl+C pour arrêter les deux serveurs.'
wait -n "$backend_pid" "$frontend_pid"
