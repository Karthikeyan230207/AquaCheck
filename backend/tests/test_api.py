from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from threading import BoundedSemaphore
import time
from types import SimpleNamespace

import fitz
import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError
from fastapi.testclient import TestClient
from PIL import Image

from app.api import auth as auth_api
from app.api import reports as reports_api
from app.config.settings import settings
from app.extraction.ocr_engine import OCRTimeoutError, OCRUnavailableError
from app.middleware import upload_limits
from app.main import app
from app.services import report_job_service


client = TestClient(app)


class FakeCursor:
	def __init__(self, documents: list[dict[str, object]]) -> None:
		self.documents = documents

	def sort(self, keys, direction: int | None = None) -> "FakeCursor":
		sort_keys = keys if isinstance(keys, list) else [(keys, direction)]
		for key, sort_direction in reversed(sort_keys):
			self.documents.sort(
				key=lambda document: document[key],
				reverse=sort_direction < 0,
			)
		return self

	def skip(self, count: int) -> "FakeCursor":
		self.documents = self.documents[count:]
		return self

	def limit(self, count: int) -> "FakeCursor":
		self.documents = self.documents[:count]
		return self

	def __iter__(self) -> Iterator[dict[str, object]]:
		return iter(self.documents)


class FakeReportsCollection:
	def __init__(self) -> None:
		self.documents: dict[str, dict[str, object]] = {}
		self.find_filters: list[dict[str, object]] = []
		self.indexes: list[list[tuple[str, int]]] = []

	def create_index(self, keys: list[tuple[str, int]]) -> None:
		self.indexes.append(keys)

	def insert_one(self, document: dict[str, object]) -> None:
		self.documents[str(document["_id"])] = deepcopy(document)

	def replace_one(
		self,
		filter_document: dict[str, object],
		document: dict[str, object],
		upsert: bool = False,
	):
		doc_id = str(filter_document["_id"])
		if doc_id in self.documents or upsert:
			self.documents[doc_id] = deepcopy(document)
			return SimpleNamespace(matched_count=1, upserted_id=None)
		return SimpleNamespace(matched_count=0, upserted_id=None)

	def find(self, filter_document: dict[str, object], projection) -> FakeCursor:
		self.find_filters.append(filter_document)
		documents = [
			{key: value for key, value in document.items() if projection.get(key)}
			for document in self.documents.values()
			if document["user_id"] == filter_document["user_id"]
		]
		return FakeCursor(documents)

	def count_documents(self, filter_document: dict[str, object]) -> int:
		return sum(
			document["user_id"] == filter_document["user_id"]
			for document in self.documents.values()
		)

	def find_one(self, filter_document: dict[str, object], projection):
		document = self.documents.get(str(filter_document["_id"]))
		if document is None or document["user_id"] != filter_document["user_id"]:
			return None
		return {key: value for key, value in document.items() if projection.get(key)}

	def delete_one(self, filter_document: dict[str, object]):
		doc_id = str(filter_document.get("_id", ""))
		document = self.documents.get(doc_id)
		if document is not None and document.get("user_id") == filter_document.get("user_id"):
			del self.documents[doc_id]
			return SimpleNamespace(deleted_count=1)
		return SimpleNamespace(deleted_count=0)


@pytest.fixture(autouse=True)
def clear_auth_overrides(monkeypatch):
	def unavailable_redis_connection():
		raise RuntimeError("REDIS_URL is not configured for API tests.")

	app.dependency_overrides.clear()
	monkeypatch.setattr(
		report_job_service,
		"get_redis_connection",
		unavailable_redis_connection,
	)
	yield
	app.dependency_overrides.clear()


def _submit_and_wait_for_analysis(files, headers=None) -> dict[str, object]:
	response = client.post(
		"/api/reports/analyze",
		files=files,
		headers=headers,
	)
	assert response.status_code == 202, response.text
	job_id = response.json()["job_id"]
	deadline = time.monotonic() + 5

	while time.monotonic() < deadline:
		poll_response = client.get(
			f"/api/reports/jobs/{job_id}",
			headers=headers,
		)
		assert poll_response.status_code == 200, poll_response.text
		job = poll_response.json()
		if job["status"] in {"completed", "failed"}:
			return job
		time.sleep(0.01)

	raise AssertionError("Analysis job did not finish before the test timeout")


def test_health_endpoint() -> None:
	response = client.get("/api/health")

	assert response.status_code == 200
	assert response.json() == {"status": "ok"}


def test_cors_allows_browser_delete_preflight() -> None:
	response = client.options(
		"/api/reports/report-id",
		headers={
			"Origin": "http://localhost:3000",
			"Access-Control-Request-Method": "DELETE",
			"Access-Control-Request-Headers": "authorization",
		},
	)

	assert response.status_code == 200
	assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
	assert "DELETE" in response.headers["access-control-allow-methods"]


def test_swagger_docs_are_available() -> None:
	response = client.get("/docs")

	assert response.status_code == 200
	assert "swagger-ui" in response.text


def test_upload_rejects_unsupported_file_type() -> None:
	response = client.post(
		"/api/reports/upload",
		files={"file": ("notes.txt", b"not a report", "text/plain")},
	)

	assert response.status_code == 415


def test_upload_accepts_pdf_and_returns_temporary_report_id() -> None:
	document = fitz.open()
	document.new_page()
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 201
	assert response.json()["status"] == "uploaded"
	assert response.json()["size_bytes"] == len(pdf_data)
	assert response.json()["report_id"]


def test_upload_rejects_mismatched_file_signature() -> None:
	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.pdf", b"not a PDF", "application/pdf")},
	)

	assert response.status_code == 400


def test_upload_rejects_files_over_configured_size_limit(monkeypatch) -> None:
	monkeypatch.setattr(settings, "max_upload_size_bytes", 10)
	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.pdf", b"%PDF-123456", "application/pdf")},
	)

	assert response.status_code == 413


def test_upload_rejects_oversized_chunked_request(monkeypatch) -> None:
	monkeypatch.setattr(settings, "max_upload_size_bytes", 10)
	monkeypatch.setattr(upload_limits, "MAX_MULTIPART_OVERHEAD_BYTES", 5)
	request_body = b"x" * 20

	response = client.post(
		"/api/reports/upload",
		content=iter([request_body[:8], request_body[8:]]),
		headers={"Content-Type": "multipart/form-data; boundary=test-boundary"},
	)

	assert response.status_code == 413


def test_upload_rejects_pdf_over_page_limit(monkeypatch) -> None:
	monkeypatch.setattr(settings, "max_pdf_pages", 1)
	document = fitz.open()
	document.new_page()
	document.new_page()
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 413


def test_upload_rejects_images_over_dimension_limit(monkeypatch) -> None:
	monkeypatch.setattr(settings, "max_image_dimension_px", 10)
	image_buffer = BytesIO()
	Image.new("RGB", (11, 2), "white").save(image_buffer, format="PNG")

	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.png", image_buffer.getvalue(), "image/png")},
	)

	assert response.status_code == 413


def test_upload_rejects_when_concurrent_upload_limit_is_reached(monkeypatch) -> None:
	monkeypatch.setattr(upload_limits, "upload_slots", BoundedSemaphore(0))
	document = fitz.open()
	document.new_page()
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/upload",
		files={"file": ("sample.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 429
	assert response.headers["retry-after"] == "1"


def test_analyze_rejects_when_worker_pool_is_full(monkeypatch) -> None:
	monkeypatch.setattr(report_job_service, "_slots", BoundedSemaphore(0))
	document = fitz.open()
	document.new_page()
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/analyze",
		files={"file": ("sample.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 429
	assert response.headers["retry-after"] == "1"


def test_analyze_falls_back_when_no_queue_worker_is_connected(monkeypatch) -> None:
	connection = object()
	queue = SimpleNamespace(count=0)
	monkeypatch.setattr(report_job_service, "get_redis_connection", lambda: connection)
	monkeypatch.setattr(report_job_service, "get_analysis_queue", lambda _: queue)
	monkeypatch.setattr(
		report_job_service.Worker,
		"count",
		lambda **_kwargs: 0,
	)
	document = fitz.open()
	page = document.new_page()
	page.insert_text((72, 72), "pH: 7.0\nTDS: 320 mg/L\nIron: 0.2 mg/L")
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/analyze",
		files={"file": ("sample.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 202
	result = response.json()["result"]
	assert response.json()["status"] == "completed"
	assert [item["parameter"] for item in result["extracted_parameters"]] == [
		"pH",
		"TDS",
		"Iron",
	]


def test_analyze_falls_back_when_redis_worker_check_times_out(monkeypatch) -> None:
	connection = object()
	queue = SimpleNamespace(count=0)
	monkeypatch.setattr(report_job_service, "get_redis_connection", lambda: connection)
	monkeypatch.setattr(report_job_service, "get_analysis_queue", lambda _: queue)

	def timeout_worker_check(**_kwargs):
		raise RedisTimeoutError("Redis connection timed out")

	monkeypatch.setattr(report_job_service.Worker, "count", timeout_worker_check)
	document = fitz.open()
	page = document.new_page()
	page.insert_text(
		(72, 72),
		"""\
Parameter
Unit
Result
Reference Min
Reference Max
pH
-
7.2
6.5
8.5
TDS
mg/L
180
0
500
Turbidity
NTU
0.8
0
1
Total Hardness
mg/L
120
0
200
Chloride
mg/L
80
0
250
Fluoride
mg/L
0.7
0
1.0
Nitrate
mg/L
8
0
45
Iron
mg/L
0.1
0
0.3
""",
	)
	pdf_data = document.tobytes()
	document.close()

	response = client.post(
		"/api/reports/analyze",
		files={"file": ("water_sample_report_A.pdf", pdf_data, "application/pdf")},
	)

	assert response.status_code == 202
	result = response.json()["result"]
	assert [item["parameter"] for item in result["extracted_parameters"]] == [
		"pH",
		"TDS",
		"Turbidity",
		"Total Hardness",
		"Chloride",
		"Fluoride",
		"Nitrate",
		"Iron",
	]


def test_report_analysis_extracts_and_analyzes_pdf_measurements() -> None:
	document = fitz.open()
	page = document.new_page()
	page.insert_text((72, 72), "pH: 7.0\nTDS: 320 mg/L\nIron: 0.2 mg/L")
	pdf_data = document.tobytes()
	document.close()

	job = _submit_and_wait_for_analysis(
		{"file": ("water-report.pdf", pdf_data, "application/pdf")}
	)
	assert job["status"] == "completed"
	result = job["result"]
	assert result["filename"] == "water-report.pdf"
	assert result["page_count"] == 1
	assert [item["parameter"] for item in result["extracted_parameters"]] == [
		"pH",
		"TDS",
		"Iron",
	]
	assert [item["status"] for item in result["analysis"]["parameters"]] == [
		"within_range",
		"within_range",
		"within_range",
	]
	assert result["analysis"]["overall_score"] == 100.0


def test_report_analysis_ocr_extracts_and_analyzes_image_measurements(monkeypatch) -> None:
	image_buffer = BytesIO()
	Image.new("RGB", (200, 300), "white").save(image_buffer, format="PNG")
	image_data = image_buffer.getvalue()
	seen_images: list[bytes] = []

	def fake_ocr(content: bytes) -> str:
		seen_images.append(content)
		return (
			"pH\nRaw\n7.8\nEnd\n7.5\n"
			"Dissolved Solids (TDS)\nRaw\n580\nEnd\n390\n"
			"Iron (as Fe)\nRaw\n0.18\nEnd\n0.05"
		)

	monkeypatch.setattr(reports_api, "extract_image_in_process", fake_ocr)
	job = _submit_and_wait_for_analysis(
		{"file": ("water-report.png", image_data, "image/png")}
	)
	assert job["status"] == "completed"
	result = job["result"]
	assert seen_images == [image_data]
	assert result["filename"] == "water-report.png"
	assert result["content_type"] == "image/png"
	assert result["page_count"] == 1
	assert [
		(item["parameter"], item["value"])
		for item in result["extracted_parameters"]
	] == [
		("pH", 7.5),
		("TDS", 390.0),
		("Iron", 0.05),
	]
	assert result["analysis"]["overall_score"] == 100.0


def test_report_image_analysis_returns_service_unavailable_when_ocr_is_missing(monkeypatch) -> None:
	image_buffer = BytesIO()
	Image.new("RGB", (200, 300), "white").save(image_buffer, format="JPEG")

	def unavailable_ocr(_: bytes) -> str:
		raise OCRUnavailableError("Tesseract was not found.")

	monkeypatch.setattr(reports_api, "extract_image_in_process", unavailable_ocr)
	job = _submit_and_wait_for_analysis(
		{
			"file": (
				"water-report.jpg",
				image_buffer.getvalue(),
				"image/jpeg",
			)
		}
	)

	assert job["status"] == "failed"
	assert job["error"] == "Tesseract was not found."
	assert job["error_code"] == 503


def test_report_image_analysis_returns_gateway_timeout_when_ocr_times_out(monkeypatch) -> None:
	image_buffer = BytesIO()
	Image.new("RGB", (200, 300), "white").save(image_buffer, format="PNG")

	def timeout_ocr(_: bytes) -> str:
		raise OCRTimeoutError("Tesseract OCR exceeded its configured time limit.")

	monkeypatch.setattr(reports_api, "extract_image_in_process", timeout_ocr)
	job = _submit_and_wait_for_analysis(
		{"file": ("water-report.png", image_buffer.getvalue(), "image/png")}
	)

	assert job["status"] == "failed"
	assert job["error"] == "OCR processing exceeded the configured time limit."
	assert job["error_code"] == 504


def test_report_analysis_returns_service_unavailable_when_ocr_is_missing(monkeypatch) -> None:
	def unavailable_ocr(_: bytes) -> dict[str, object]:
		raise OCRUnavailableError("Tesseract was not found.")

	monkeypatch.setattr(reports_api, "extract_pdf_in_process", unavailable_ocr)
	document = fitz.open()
	document.new_page()
	pdf_data = document.tobytes()
	document.close()

	job = _submit_and_wait_for_analysis(
		{"file": ("scanned-report.pdf", pdf_data, "application/pdf")}
	)

	assert job["status"] == "failed"
	assert job["error"] == "Tesseract was not found."
	assert job["error_code"] == 503


def test_report_analysis_uses_average_from_parameter_range_table() -> None:
	document = fitz.open()
	page = document.new_page()
	page.insert_text(
		(72, 72),
		"Parameter\nUnit\nStandard (Limit)\nMin\nAvg\nMax\nStatus\n"
		"pH\n-\n6.5 - 8.5\n6.9\n7.4\n7.9\nCompliant\n"
		"Turbidity\nNTU\n<= 1.0 (5.0 max)\n0.1\n0.4\n1.8\nMinor exceedance\n"
		"Total Dissolved Solids\nmg/L\n500 (2000 max)\n210\n286\n342\nCompliant",
	)
	pdf_data = document.tobytes()
	document.close()

	job = _submit_and_wait_for_analysis(
		{"file": ("range-report.pdf", pdf_data, "application/pdf")}
	)

	assert job["status"] == "completed"
	result = job["result"]
	assert [(item["parameter"], item["value"]) for item in result["extracted_parameters"]] == [
		("pH", 7.4),
		("Turbidity", 0.4),
		("TDS", 286.0),
	]
	assert [item["status"] for item in result["analysis"]["parameters"]] == [
		"within_range",
		"within_range",
		"within_range",
	]


def test_signed_in_analysis_saves_report_to_mongodb(monkeypatch) -> None:
	user = SimpleNamespace(user_id="owner-id", email="owner@example.com")
	collection = FakeReportsCollection()
	app.dependency_overrides[auth_api.get_optional_user] = lambda: user
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)
	document = fitz.open()
	page = document.new_page()
	page.insert_text((72, 72), "pH: 7.0\nTDS: 320 mg/L\nIron: 0.2 mg/L")
	pdf_data = document.tobytes()
	document.close()

	job = _submit_and_wait_for_analysis(
		{"file": ("water-report.pdf", pdf_data, "application/pdf")}
	)
	assert job["status"] == "completed"
	result = job["result"]
	assert result["saved_to_history"] is True
	assert collection.documents[result["report_id"]]["user_id"] == "owner-id"
	assert collection.documents[result["report_id"]]["analysis"]["overall_score"] == 100.0
	app.dependency_overrides[auth_api.get_optional_user] = lambda: SimpleNamespace(
		user_id="different-owner",
		email="other@example.com",
	)
	assert client.get(f"/api/reports/jobs/{job['job_id']}").status_code == 404


def test_report_history_requires_authentication() -> None:
	response = client.get("/api/reports")

	assert response.status_code == 401


def test_report_history_uses_verified_supabase_user_id(monkeypatch) -> None:
	user_id = "ecceca85-37c0-4ab5-965d-3e3f51e8a511"
	collection = FakeReportsCollection()
	monkeypatch.setattr(auth_api.settings, "supabase_url", "https://auth.example.test")
	monkeypatch.setattr(auth_api.settings, "supabase_key", "public-anon-key")
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)

	class AuthResponse:
		status_code = 200
		is_error = False

		@staticmethod
		def json() -> dict[str, str]:
			return {"id": user_id, "email": "user@example.com"}

	class AuthClient:
		async def __aenter__(self):
			return self

		async def __aexit__(self, *_args: object) -> None:
			_ = _args
			return None

		async def get(self, url: str, headers: dict[str, str]) -> AuthResponse:
			assert url == "https://auth.example.test/auth/v1/user"
			assert headers == {
				"apikey": "public-anon-key",
				"Authorization": "Bearer verified-test-token",
			}
			return AuthResponse()

	monkeypatch.setattr(auth_api.httpx, "AsyncClient", AuthClient)

	response = client.get(
		"/api/reports",
		headers={"Authorization": "Bearer verified-test-token"},
	)

	assert response.status_code == 200
	assert collection.find_filters == [{"user_id": user_id}]


def test_report_history_rejects_invalid_supabase_token(monkeypatch) -> None:
	monkeypatch.setattr(auth_api.settings, "supabase_url", "https://auth.example.test")
	monkeypatch.setattr(auth_api.settings, "supabase_key", "public-anon-key")

	class AuthResponse:
		status_code = 401
		is_error = True

	class AuthClient:
		async def __aenter__(self):
			return self

		async def __aexit__(self, *_args: object) -> None:
			_ = _args
			return None

		async def get(self, url: str, headers: dict[str, str]) -> AuthResponse:
			assert url == "https://auth.example.test/auth/v1/user"
			assert headers["Authorization"] == "Bearer invalid-token"
			return AuthResponse()

	monkeypatch.setattr(auth_api.httpx, "AsyncClient", AuthClient)

	response = client.get(
		"/api/reports",
		headers={"Authorization": "Bearer invalid-token"},
	)

	assert response.status_code == 401
	assert response.json()["detail"] == "Access token is invalid or expired"


def test_report_history_and_detail_are_scoped_to_authenticated_user(monkeypatch) -> None:
	user = SimpleNamespace(user_id="owner-id", email="owner@example.com")
	collection = FakeReportsCollection()
	collection.insert_one(
		{
			"_id": "owned-report",
			"user_id": "owner-id",
			"filename": "mine.pdf",
			"content_type": "application/pdf",
			"size_bytes": 100,
			"page_count": 1,
			"extracted_parameters": [
				{"parameter": "pH", "value": 7.0, "unit": ""},
			],
			"analysis": {
				"parameters": [
					{
						"parameter": "pH",
						"value": 7.0,
						"unit": "",
						"status": "within_range",
						"reference_minimum": 6.5,
						"reference_maximum": 8.5,
						"permissible_minimum": None,
						"permissible_maximum": None,
					}
				],
				"overall_score": None,
				"score_method": "test score method",
				"recommendations": ["Routine retesting."],
			},
			"created_at": datetime.now(timezone.utc),
		}
	)
	collection.insert_one(
		{
			"_id": "other-report",
			"user_id": "different-owner",
			"filename": "other.pdf",
			"content_type": "application/pdf",
			"size_bytes": 100,
			"page_count": 1,
			"extracted_parameters": [],
			"analysis": {},
			"created_at": datetime.now(timezone.utc),
		}
	)
	app.dependency_overrides[auth_api.get_current_user] = lambda: user
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)

	history_response = client.get("/api/reports")
	detail_response = client.get("/api/reports/owned-report")
	other_response = client.get("/api/reports/other-report")

	assert history_response.status_code == 200
	assert [report["report_id"] for report in history_response.json()["reports"]] == [
		"owned-report"
	]
	assert detail_response.status_code == 200
	assert detail_response.json()["filename"] == "mine.pdf"
	assert other_response.status_code == 404


def test_report_history_returns_page_metadata_and_paginates(monkeypatch) -> None:
	user = SimpleNamespace(user_id="owner-id", email="owner@example.com")
	collection = FakeReportsCollection()
	analysis = {
		"parameters": [],
		"overall_score": None,
		"score_method": "test score method",
		"recommendations": [],
	}
	for day in range(1, 4):
		collection.insert_one(
			{
				"_id": f"report-{day}",
				"user_id": user.user_id,
				"filename": f"report-{day}.pdf",
				"page_count": 1,
				"created_at": datetime(2026, 1, day, tzinfo=timezone.utc),
				"analysis": analysis,
			}
		)
	app.dependency_overrides[auth_api.get_current_user] = lambda: user
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)

	response = client.get("/api/reports?page=2&page_size=1")

	assert response.status_code == 200
	payload = response.json()
	assert [report["report_id"] for report in payload["reports"]] == ["report-2"]
	assert payload["page"] == 2
	assert payload["page_size"] == 1
	assert payload["total"] == 3
	assert payload["total_pages"] == 3
	assert payload["has_previous"] is True
	assert payload["has_next"] is True


def test_report_analysis_rejects_pdf_without_supported_measurements() -> None:
	document = fitz.open()
	page = document.new_page()
	page.insert_text((72, 72), "Water quality laboratory report")
	pdf_data = document.tobytes()
	document.close()

	job = _submit_and_wait_for_analysis(
		{"file": ("report.pdf", pdf_data, "application/pdf")}
	)

	assert job["status"] == "failed"
	assert "No supported water-quality measurements" in job["error"]
	assert job["error_code"] == 422


def test_report_analysis_rejects_unreadable_images() -> None:
	response = client.post(
		"/api/reports/analyze",
		files={"file": ("report.png", b"\x89PNG\r\n\x1a\nimage", "image/png")},
	)

	assert response.status_code == 400
	assert response.json()["detail"] == "The uploaded image is not readable"


def test_analysis_rejects_unknown_parameter() -> None:
	response = client.post(
		"/api/analysis/analyze",
		json={"parameters": [{"parameter": "temperature", "value": 10, "unit": "C"}]},
	)

	assert response.status_code == 422


def test_analysis_requires_three_parameters() -> None:
	response = client.post(
		"/api/analysis/analyze",
		json={
			"parameters": [
				{"parameter": "pH", "value": 7.0, "unit": ""},
				{"parameter": "TDS", "value": 320, "unit": "mg/L"},
			]
		},
	)

	assert response.status_code == 422


def test_analysis_endpoint_returns_statuses_and_score_method() -> None:
	response = client.post(
		"/api/analysis/analyze",
		json={
			"parameters": [
				{"parameter": "pH", "value": 7.0, "unit": ""},
				{"parameter": "TDS", "value": 320, "unit": "mg/L"},
				{"parameter": "Iron", "value": 0.2, "unit": "mg/L"},
			]
		},
	)

	assert response.status_code == 200
	assert response.json()["overall_score"] == 100.0
	assert "within_range=100" in response.json()["score_method"]


def test_explanation_endpoint_returns_rule_based_explanation() -> None:
	response = client.post(
		"/api/ai/explain",
		json={
			"analysis": {
				"parameters": [
					{
						"parameter": "pH",
						"value": 9.0,
						"unit": "",
						"status": "outside_range",
						"reference_minimum": 6.5,
						"reference_maximum": 8.5,
						"permissible_minimum": None,
						"permissible_maximum": None,
					}
				],
				"overall_score": None,
				"score_method": "test score method",
				"recommendations": ["Retest the sample."],
			}
		},
	)

	assert response.status_code == 200
	payload = response.json()
	assert payload["language"] == "en"
	assert "Attention needed!" in payload["explanation"]
	assert "pH is elevated / out of range" in payload["explanation"]
	assert "Retest the sample." in payload["explanation"]


def test_delete_report_success(monkeypatch) -> None:
	user_id = "user-abc-123"
	report_id = "report-xyz-789"
	user = SimpleNamespace(user_id=user_id, email="test@example.com")
	collection = FakeReportsCollection()
	collection.documents[report_id] = {
		"_id": report_id,
		"user_id": user_id,
		"filename": "test.pdf",
	}

	app.dependency_overrides[auth_api.get_current_user] = lambda: user
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)

	response = client.delete(f"/api/reports/{report_id}")
	assert response.status_code == 200
	assert response.json() == {"message": "Report deleted successfully"}
	assert report_id not in collection.documents


def test_delete_report_not_found(monkeypatch) -> None:
	user_id = "user-abc-123"
	user = SimpleNamespace(user_id=user_id, email="test@example.com")
	collection = FakeReportsCollection()

	app.dependency_overrides[auth_api.get_current_user] = lambda: user
	monkeypatch.setattr(reports_api, "get_reports_collection", lambda: collection)

	response = client.delete("/api/reports/nonexistent-id")
	assert response.status_code == 404
	assert response.json()["detail"] == "Report not found"
