# API

The FastAPI service runs locally at `http://localhost:8000`; interactive API
documentation is available at `/docs`.

## Analyze a PDF or image

`POST /api/reports/analyze`

Send a multipart form request with one `file` field containing a PDF, JPG,
JPEG, or PNG image. The API returns `202 Accepted` and a job identifier; poll
`GET /api/reports/jobs/{job_id}` for its status:

```json
{
  "job_id": "generated-job-id",
  "status": "queued",
  "result": null,
  "error": null,
  "error_code": null
}
```

Job status is `queued`, `processing`, `completed`, or `failed`. A completed
job includes the original analysis response in `result`; a failed job includes
a user-facing `error` and its HTTP-style status in `error_code`. RQ stores job
state and results in Redis so they remain available across API restarts and
between API instances. Signed-in jobs can only be polled by their owner.

The completed `result.analysis.parameters` contains each extracted measurement
and its classification. The score is unavailable unless at least three values
can be scored. Recognized names include pH, TDS, turbidity, total hardness,
chloride, fluoride, nitrate, iron, sulphate, cadmium, arsenic, lead, copper,
total coliform, and residual chlorine. `ND` and `NR` readings are retained in
`reported_value`. Parameters without configured standards are returned with
status `unavailable` and are not included in the water-quality score.

The endpoint extracts selectable PDF text and also OCRs dominant embedded scan
images, so a small amount of selectable text does not prevent table OCR. It uses
Tesseract for scanned PDF pages and uploaded images. Install the Tesseract
executable on the backend host in addition to installing
`backend/requirements.txt`. Tesseract must be on `PATH`, or set
`OCR_TESSERACT_CMD` in the backend environment to its executable path. The
optional `OCR_LANGUAGE` setting defaults to `eng` and
requires the corresponding Tesseract language data to be installed; `OCR_DPI`
controls scanned-page rendering and defaults to `200`. If the OCR executable
or language data is unavailable, the job fails with an OCR error.
Uploads are limited to 20 MiB, 20 PDF pages, and images up to 8,000 pixels on
either side and 25 megapixels total. OCR subprocesses are limited to 20 seconds
per recognition call. These limits can be adjusted with `MAX_UPLOAD_SIZE_BYTES`,
`MAX_PDF_PAGES`, `MAX_IMAGE_DIMENSION_PX`, `MAX_IMAGE_PIXELS`,
`OCR_TIMEOUT_SECONDS`, and `MAX_CONCURRENT_UPLOADS`. Each Tesseract recognition
call is subject to `OCR_TIMEOUT_SECONDS`; table-aware image OCR may use multiple
calls for one upload. The Redis queue accepts up
to `MAX_QUEUED_ANALYSIS_JOBS` waiting jobs (default 25); add worker processes to
increase active analysis concurrency. Requests exceeding upload size or
page/image limits return `413 Payload Too Large`; a full queue returns
`429 Too Many Requests` with `Retry-After`.
Unreadable files are rejected, and reports without supported labeled
measurements fail with job `error_code` 422 instead of returning an empty
analysis.

When the frontend user is signed in, it sends the Supabase access token in an
`Authorization: Bearer <token>` header. The backend verifies the token with
Supabase Auth, then saves report metadata, extracted measurements, and the
analysis result in MongoDB Atlas under the verified user ID. Uploaded file
bytes remain in the Redis job payload until its retention expires; they are
not stored in MongoDB. Anonymous jobs return an analysis but do not persist it.
A saved job result has `saved_to_history: true`.

The upload page allows two successful guest analyses per browser before
prompting for sign-in. This client-side allowance is stored in browser storage;
the API itself does not enforce a guest analysis count.

## Other endpoints

- `GET /` and `GET /api/health` — service health checks.
- `POST /api/reports/upload` — validates and accepts a supported PDF or image
  upload and returns temporary upload metadata; it does not persist the file.
- `GET /api/reports/jobs/{job_id}` — returns the state and, when complete, the
  result of an analysis job.
- `POST /api/analysis/analyze` — analyzes a JSON body containing validated
  parameters.
- `POST /api/ai/explain` — formats a supplied analysis into a deterministic,
  plain-language explanation using its reported values, statuses, and ranges.
- `GET /api/reports?page=1&page_size=20` — returns one page of saved reports
  for the authenticated user, including `total`, `total_pages`, `has_next`, and
  `has_previous`. `page_size` must be between 1 and 100. The legacy `limit`
  query parameter remains supported.
- `GET /api/reports/{report_id}` — returns one saved report belonging to the
  authenticated user. Reports owned by another user are returned as not found.

The two report-read endpoints require a valid Supabase bearer access token.
The backend requires `SUPABASE_URL` and `SUPABASE_KEY` to validate it, and
`MONGODB_URI` to access Atlas. Database credentials stay on the backend.
MongoDB operations use bounded timeouts: `MONGODB_TIMEOUT_MS` (10,000 ms),
`MONGODB_SERVER_SELECTION_TIMEOUT_MS` (5,000 ms),
`MONGODB_CONNECT_TIMEOUT_MS` (5,000 ms), and
`MONGODB_SOCKET_TIMEOUT_MS` (10,000 ms). Database timeouts are surfaced as
`503 Service Unavailable` errors or failed-job `error_code` 503.

## Redis analysis queue

Set `REDIS_URL` in the backend environment, install `backend/requirements.txt`,
then run the API and at least one worker as separate processes from `backend/`:

```sh
docker run --name aquacheck-redis -p 127.0.0.1:6379:6379 \
  -v aquacheck-redis:/data redis:7-alpine redis-server --appendonly yes
uvicorn app.main:app --host 0.0.0.0 --port 8000
python -m app.worker
```

Run the Redis command once, then run the API and worker commands in separate
terminals. Set `REDIS_URL=redis://localhost:6379/0` in `backend/.env` for this
local setup.

Run additional `python -m app.worker` processes or replicas to process more
reports concurrently. Workers also run RQ's scheduler so retry intervals are
honored. Failed OCR timeouts and transient database/worker errors are retried
up to three times with increasing delays; invalid files and reports without
supported measurements fail immediately. Successful results and non-retryable
input failures remain available for one hour; retry-exhausted worker failures
remain for one day. Redis must use
persistent storage (AOF or equivalent managed Redis persistence) if queued work
and status must survive a Redis restart. Use a private Redis endpoint, preferably
TLS for remote connections. Job records retain uploaded bytes for their result
retention period, so configure Redis access and retention with that data lifetime
in mind.

On native Windows, `python -m app.worker` uses RQ's `SimpleWorker` to avoid
the unsupported `os.wait4` work-horse monitor. It processes jobs in the worker
process but does not start RQ's scheduled-retry scheduler; run the worker on
Linux (including WSL or Render) when automatic delayed retries are needed.

### Render deployment

Use Render's Docker runtime with `backend/Dockerfile` and Docker context
`backend`. The image installs the native Tesseract executable and English
language data. For Render's native Python runtime, `backend/apt.txt` lists the
same system packages for installation at build time; `pytesseract` alone is not
enough to perform OCR.

Deploy two services from the same repository and branch using that Dockerfile:

- **Web Service** (root directory `backend`): build with
  the Dockerfile; start with
  `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
- **Background Worker** (root directory `backend`): build with
  the same Dockerfile; start with `python -m app.worker`.

Configure both services to use the same `REDIS_URL` and
`ANALYSIS_QUEUE_NAME` (default `report-analysis`). The worker also needs the
MongoDB settings and OCR configuration used by the API. Use a Redis connection
URL (`redis://` or `rediss://`), not a provider's HTTPS REST endpoint. If Redis
is reachable but no worker is listening to the analysis queue, the API processes
the report in-process and returns the completed result immediately. This keeps
uploads usable but does not provide durable queue status across API restarts or
multiple API instances; configure a worker connected to the same Redis URL and
queue for durable job processing.

Explanations use local rule-based formatting; they do not require Ollama, a
model download, or a hosted AI service. The explanation describes only the
values and classifications included in the supplied analysis and is not a
determination that water is safe to drink.
