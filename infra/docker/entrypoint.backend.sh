#!/bin/sh
set -e

echo "→ Running database migrations..."
/opt/venv/bin/alembic upgrade head

# If docker-compose (or K8s) passes a command via CMD, run that.
# Otherwise default to the API server.
if [ $# -gt 0 ]; then
    echo "→ Starting: $*"
    exec "$@"
else
    echo "→ Starting Voyage API..."
    exec /opt/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
fi
