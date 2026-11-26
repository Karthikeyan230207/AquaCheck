from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
import logging
from threading import BoundedSemaphore, RLock
from typing import Literal
from uuid import uuid4

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Retry, Worker, get_current_job
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.config.settings import settings
from app.schemas.report import ReportAnalysisResponse


logger = logging.getLogger(__name__)
JobStatus = Literal["queued", "processing", "completed", "failed"]
JOB_RETENTION_SECONDS = 60 * 60
FAILED_JOB_RETENTION_SECONDS = 24 * 60 * 60
RETRY_INTERVALS_SECONDS = [5, 30, 90]

_in_memory_jobs: dict[str, tuple[AnalysisJobSnapshot, str | None]] = {}
_in_memory_jobs_lock = RLock()


class AnalysisJobCapacityError(RuntimeError):
	"""Raised when the durable report queue has reached its configured limit."""


class AnalysisJobError(Exception):
	def __init__(
		self,
		status_code: int,
		detail: str,
		*,
		retryable: bool = False,
	) -> None:
		super().__init__(detail)
		self.status_code = status_code
		self.detail = detail
		self.retryable = retryable


@dataclass(frozen=True)
class AnalysisJobSnapshot:
	job_id: str
	status: JobStatus
	result: ReportAnalysisResponse | None = None
	error: str | None = None
	error_code: int | None = None


# This only limits simultaneous API enqueue operations. Analysis capacity is
# controlled by the number of independently scaled RQ worker processes.
_slots = BoundedSemaphore(settings.max_concurrent_uploads)


@lru_cache(maxsize=1)
def get_redis_connection() -> Redis:
	if not settings.redis_url:
		raise RuntimeError("REDIS_URL is required for report analysis jobs.")
	return Redis.from_url(
		settings.redis_url,
		decode_responses=False,
		socket_connect_timeout=5,
		socket_timeout=5,
		health_check_interval=30,
	)


def get_analysis_queue(connection: Redis | None = None) -> Queue:
	return Queue(
		settings.analysis_queue_name,
		connection=connection or get_redis_connection(),
		default_timeout=settings.analysis_job_timeout_seconds,
	)


def _execute_analysis_job(
	worker_module: str,
	worker_name: str,
	arguments: tuple[object, ...],
) -> dict[str, object]:
	"""RQ entry point; return a compact result envelope and retry transient errors."""
	job = get_current_job()
	try:
		worker = getattr(import_module(worker_module), worker_name)
		result = worker(*arguments)
	except AnalysisJobError as error:
		if error.retryable:
			if job is not None:
				job.meta.update(error=error.detail, error_code=error.status_code)
				job.save_meta()
			raise
		return {
			"state": "failed",
			"error": error.detail,
			"error_code": error.status_code,
		}
	return {
		"state": "completed",
		"result": result.model_dump(mode="json")
		if isinstance(result, ReportAnalysisResponse)
		else result,
	}


def submit_analysis_job(
	owner_id: str | None,
	worker: Callable[..., ReportAnalysisResponse],
	*arguments: object,
	job_id: str | None = None,
) -> AnalysisJobSnapshot:
	if not _slots.acquire(blocking=False):
		raise AnalysisJobCapacityError("The report analysis queue is busy.")

	try:
		resolved_job_id = job_id or str(uuid4())
		try:
			connection = get_redis_connection()
			queue = get_analysis_queue(connection)
		except (RedisError, RuntimeError, ValueError):
			return _submit_in_memory_job(
				resolved_job_id,
				owner_id,
				worker,
				*arguments,
			)
		try:
			worker_count = Worker.count(connection=connection, queue=queue)
		except RedisError as error:
			logger.warning(
				"Redis worker check failed; processing report in process (%s)",
				type(error).__name__,
			)
			return _submit_in_memory_job(
				resolved_job_id,
				owner_id,
				worker,
				*arguments,
			)
		if worker_count == 0:
			logger.warning("No report-analysis worker is registered; processing report in process")
			return _submit_in_memory_job(
				resolved_job_id,
				owner_id,
				worker,
				*arguments,
			)
		try:
			queued_job_count = queue.count
		except RedisError as error:
			logger.warning(
				"Redis queue check failed; processing report in process (%s)",
				type(error).__name__,
			)
			return _submit_in_memory_job(
				resolved_job_id,
				owner_id,
				worker,
				*arguments,
			)
		if queued_job_count >= settings.max_queued_analysis_jobs:
			raise AnalysisJobCapacityError("The report analysis queue is full.")

		job = queue.enqueue_call(
			func=_execute_analysis_job,
			args=(worker.__module__, worker.__name__, arguments),
			job_id=resolved_job_id,
			meta={"owner_id": owner_id},
			retry=Retry(max=len(RETRY_INTERVALS_SECONDS), interval=RETRY_INTERVALS_SECONDS),
			result_ttl=JOB_RETENTION_SECONDS,
			failure_ttl=FAILED_JOB_RETENTION_SECONDS,
			timeout=settings.analysis_job_timeout_seconds,
		)
		return _snapshot(job, refresh=False)
	except AnalysisJobCapacityError:
		raise
	except (RedisError, NoSuchJobError, ValueError) as error:
		logger.exception("Could not enqueue report analysis")
		raise RuntimeError("The report analysis queue is unavailable.") from error
	finally:
		_slots.release()


def _submit_in_memory_job(
	job_id: str,
	owner_id: str | None,
	worker: Callable[..., ReportAnalysisResponse],
	*arguments: object,
) -> AnalysisJobSnapshot:
	try:
		result = worker(*arguments)
	except AnalysisJobError as error:
		snapshot = AnalysisJobSnapshot(
			job_id=job_id,
			status="failed",
			error=error.detail,
			error_code=error.status_code,
		)
	except Exception as error:
		logger.exception("In-process report analysis failed (job_id=%s)", job_id)
		snapshot = AnalysisJobSnapshot(
			job_id=job_id,
			status="failed",
			error="Analysis could not be completed. Please try again.",
			error_code=500,
		)
	else:
		snapshot = AnalysisJobSnapshot(
			job_id=job_id,
			status="completed",
			result=result,
		)

	with _in_memory_jobs_lock:
		_in_memory_jobs[job_id] = (snapshot, owner_id)
	return snapshot


def _snapshot(job: Job, *, refresh: bool = True) -> AnalysisJobSnapshot:
	if refresh:
		job.refresh()
	status_value = job.get_status(refresh=False)
	status_name = getattr(status_value, "value", str(status_value))
	meta = job.meta or {}

	if status_name in {"queued", "deferred", "scheduled"}:
		return AnalysisJobSnapshot(job_id=job.id, status="queued")
	if status_name == "started":
		return AnalysisJobSnapshot(job_id=job.id, status="processing")
	if status_name == "finished":
		value = job.return_value(refresh=False)
		if isinstance(value, dict) and value.get("state") == "failed":
			return AnalysisJobSnapshot(
				job_id=job.id,
				status="failed",
				error=str(value.get("error") or "The report could not be analyzed."),
				error_code=int(value.get("error_code") or 422),
			)
		if isinstance(value, dict) and value.get("state") == "completed":
			try:
				result = ReportAnalysisResponse.model_validate(value.get("result"))
			except Exception:
				logger.exception("Report analysis job returned an invalid result (job_id=%s)", job.id)
				return AnalysisJobSnapshot(
					job_id=job.id,
					status="failed",
					error="Analysis could not be completed. Please try again.",
					error_code=500,
				)
			return AnalysisJobSnapshot(job_id=job.id, status="completed", result=result)
		return AnalysisJobSnapshot(
			job_id=job.id,
			status="failed",
			error="Analysis could not be completed. Please try again.",
			error_code=500,
		)
	if status_name == "failed":
		return AnalysisJobSnapshot(
			job_id=job.id,
			status="failed",
			error=str(meta.get("error") or "Analysis could not be completed after retries. Please try again."),
			error_code=int(meta.get("error_code") or 500),
		)
	return AnalysisJobSnapshot(
		job_id=job.id,
		status="failed",
		error="Analysis was stopped before it could finish. Please try again.",
		error_code=500,
	)


def get_analysis_job(
	job_id: str,
	owner_id: str | None,
) -> AnalysisJobSnapshot | None:
	with _in_memory_jobs_lock:
		in_memory_job = _in_memory_jobs.get(job_id)
	if in_memory_job is not None:
		snapshot, stored_owner_id = in_memory_job
		return snapshot if stored_owner_id == owner_id else None

	try:
		job = Job.fetch(job_id, connection=get_redis_connection())
	except NoSuchJobError:
		return None
	except (RedisError, ValueError) as error:
		logger.exception("Could not fetch report analysis job (job_id=%s)", job_id)
		raise RuntimeError("The report analysis queue is unavailable.") from error
	if job.meta.get("owner_id") != owner_id:
		return None
	return _snapshot(job)
