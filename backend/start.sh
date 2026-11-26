
#!/usr/bin/env bash



# Start FastAPI
uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" &
API_PID=$!

# Start Redis Queue worker
python -m app.worker &
WORKER_PID=$!

# Stop both processes if either one exits
trap 'kill "$API_PID" "$WORKER_PID" 2>/dev/null || true' SIGINT SIGTERM

wait -n "$API_PID" "$WORKER_PID"
