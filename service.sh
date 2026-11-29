 #!/usr/bin/env bash
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
compose() {
  local files=(-f docker-compose.yml -f docker-compose.apps.yml)
  if [[ -f .env ]]; then
    while IFS= read -r setting || [[ -n "$setting" ]]; do
      if [[ "$setting" == "REMOTE_ACCESS_ENABLED=true" ]]; then
        files+=(-f docker-compose.remote.yml)
        break
      fi
    done < .env
  fi
  docker compose "${files[@]}" "$@"
}

case "${1:-status}" in
  up)
    docker info >/dev/null
    mkdir -p frontend/.data data-persistence/data data-persistence/models
    # Back up existing SQLite before the explicit migration step.
    python_bin=python3
    if [ -x .venv/bin/python ]; then python_bin=.venv/bin/python; fi
    "$python_bin" - <<'PY'
from pathlib import Path
import sqlite3
from datetime import datetime
p = Path('frontend/.data/sqlite.db')
if p.exists():
    backup = p.with_name('sqlite.db.bak-docker-' + datetime.now().strftime('%Y%m%d%H%M%S%f'))
    with sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    print('Database backup:', backup)
PY
    compose build web agent web-migrate
    compose run --rm --no-deps web-migrate
    compose up -d
    echo 'Containers started. Web: http://localhost:3000; retrieval readiness: http://localhost:8000/ready'
    ;;
  stop)
    services="$(compose config --services)"
    if [[ "$services" == *ngrok* ]]; then compose stop ngrok; fi
    compose stop web agent
    ;;
  status) compose ps ;;
  logs) compose logs --tail=100 -f "${2:-agent}" ;;
  update)
    case "${2:-}" in
      agent|web) compose up -d --build --no-deps "$2" ;;
      *) echo 'Usage: bash service.sh update agent|web' >&2; exit 2 ;;
    esac
    ;;
  *) echo 'Usage: bash service.sh up|stop|status|logs [agent|web]|update agent|web' >&2; exit 2 ;;
esac
