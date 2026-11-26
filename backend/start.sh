
#!/usr/bin/env bash

if ! command -v tesseract >/dev/null 2>&1; then
	echo "Tesseract OCR is missing. Install tesseract-ocr and its English language data." >&2
	exit 1
fi

# Start FastAPI
uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" &
API_PID=$!

# Start Redis Queue worker
python -m app.worker &
WORKER_PID=$!

# Stop both processes if either one exits
trap 'kill "$API_PID" "$WORKER_PID" 2>/dev/null || true' SIGINT SIGTERM

wait -n "$API_PID" "$WORKER_PID"
