from types import SimpleNamespace

from app import worker as worker_module


def test_windows_worker_uses_simple_worker_without_forked_scheduler(monkeypatch) -> None:
	connection = SimpleNamespace(ping=lambda: None)
	calls: dict[str, object] = {}

	class FakeQueue:
		def __init__(self, name: str, connection) -> None:
			calls["queue_name"] = name
			calls["queue_connection"] = connection

	class FakeWorker:
		def __init__(self, queues, connection) -> None:
			calls["queues"] = queues
			calls["connection"] = connection

		def work(self, **kwargs) -> None:
			calls["work_options"] = kwargs

	class UnexpectedWorker:
		def __init__(self, *_args, **_kwargs) -> None:
			raise AssertionError("Windows must not select the fork-based worker")

	monkeypatch.setattr(worker_module, "os", SimpleNamespace(name="nt"))
	monkeypatch.setattr(worker_module, "get_redis_connection", lambda: connection)
	monkeypatch.setattr(worker_module, "Queue", FakeQueue)
	monkeypatch.setattr(worker_module, "SimpleWorker", FakeWorker)
	monkeypatch.setattr(worker_module, "Worker", UnexpectedWorker)

	worker_module.main()

	assert calls["queue_name"] == worker_module.settings.analysis_queue_name
	assert calls["queue_connection"] is connection
	assert len(calls["queues"]) == 1
	assert calls["connection"] is connection
	assert calls["work_options"] == {
		"with_scheduler": False,
		"logging_level": "INFO",
	}
