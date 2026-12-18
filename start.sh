#!/bin/bash

# Start backend and frontend concurrently
# Ctrl+C stops both processes

cleanup() {
    kill $(jobs -p) 2>/dev/null
    wait
}
trap cleanup INT TERM

echo "Starting backend (FastAPI)..."
# dev_server.py is uvicorn --reload on port 8000 that also restarts a worker
# that died; plain uvicorn leaves the port open and every request hanging.
cd backend && source .venv/bin/activate && python dev_server.py &

echo "Starting frontend (Vite)..."
cd frontend && npm run dev &

wait
