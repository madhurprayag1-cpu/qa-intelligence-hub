#!/bin/sh
# Start script for the alternative Render deployment (render.yaml). Production
# runs on Vercel (vercel.json) and does not use this file.
set -e

echo "[QAH] Preparing Python module search paths..."
# Relative to backend/, where the server runs. ".." is the repository root, which
# holds the `domains` package that the routers and a migration import.
export PYTHONPATH=".:..:../qa-engine:../ai-engine${PYTHONPATH:+:$PYTHONPATH}"

echo "[QAH] Entering backend directory..."
cd backend

echo "[QAH] Executing Alembic database schema migrations..."
alembic upgrade head

# Insert-only: adds missing airlines/airports/flights, never updates or deletes
# existing rows. Set SEED_ON_START=false to skip seeding entirely.
echo "[QAH] Initializing reference seed data (insert-only; SEED_ON_START=${SEED_ON_START:-true})..."
python -m app.db.init_db

echo "[QAH] Starting FastAPI ASGI server on port ${PORT:-8000}..."
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
