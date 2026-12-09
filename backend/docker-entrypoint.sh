#!/bin/sh
# Container start: migrate, first-run setup, then serve. Each step is safe to repeat on every start.
set -e
alembic upgrade head
python -m app.bootstrap
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="*"
