"""Run one report-analysis worker and the RQ retry scheduler.

Start additional copies of this process to increase analysis concurrency.
"""

import logging
import os

from rq import Queue, SpawnWorker, Worker

from app.config.settings import settings
from app.services.report_job_service import get_redis_connection


def main() -> None:
	logging.basicConfig(level=logging.INFO)
	connection = get_redis_connection()
	connection.ping()
	queue = Queue(settings.analysis_queue_name, connection=connection)
	worker_class = SpawnWorker if os.name == "nt" else Worker
	worker = worker_class([queue], connection=connection)
	worker.work(with_scheduler=True, logging_level="INFO")


if __name__ == "__main__":
	main()
