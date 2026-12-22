"""Build E63: Gunicorn's workers give memory back, and restart if they still hold too much."""

import runpy
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from configurations import gunicorn_hooks


@dataclass
class FakeWorker:
    alive: bool = True
    pid: int = 7


def readings(monkeypatch: pytest.MonkeyPatch, *values: int) -> list[str]:
    calls: list[str] = []
    queue = list(values)
    monkeypatch.setattr(gunicorn_hooks, "memory_mb", lambda: queue.pop(0))
    monkeypatch.setattr(gunicorn_hooks, "give_back_memory", lambda: calls.append("trim"))
    return calls


def test_a_small_worker_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = readings(monkeypatch, 95)
    worker = FakeWorker()

    gunicorn_hooks.after_request(worker)

    assert calls == [] and worker.alive


def test_a_grown_worker_gives_memory_back_and_keeps_going(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = readings(monkeypatch, 210, 100)
    worker = FakeWorker()

    gunicorn_hooks.after_request(worker)

    assert calls == ["trim"] and worker.alive


def test_a_worker_still_too_large_is_replaced_after_its_request(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = readings(monkeypatch, 260, 240)
    worker = FakeWorker()

    gunicorn_hooks.after_request(worker)

    assert calls == ["trim"]
    assert worker.alive is False
    assert "holds 240 MB" in caplog.text


@pytest.mark.skipif(sys.platform != "linux", reason="Render runs Linux; Windows has no /proc")
def test_the_real_readings_work_on_linux() -> None:
    assert gunicorn_hooks.memory_mb() > 0
    gunicorn_hooks.give_back_memory()  # no error, as on Render


def test_elsewhere_the_readings_never_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    # On a Windows or Mac machine there is no /proc and no malloc_trim: nothing happens.
    monkeypatch.setattr(gunicorn_hooks, "_libc", None)
    monkeypatch.setattr("builtins.open", lambda *args, **kwargs: (_ for _ in ()).throw(OSError()))
    assert gunicorn_hooks.memory_mb() == 0
    gunicorn_hooks.give_back_memory()
    worker = FakeWorker()
    gunicorn_hooks.after_request(worker)
    assert worker.alive


def test_two_workers_at_the_limit_fit_the_live_server() -> None:
    main_process = 60
    assert 2 * gunicorn_hooks.RESTART_ABOVE_MB + main_process < 512
    assert gunicorn_hooks.TRIM_ABOVE_MB < gunicorn_hooks.RESTART_ABOVE_MB


def test_gunicorn_reads_the_hook_from_the_project_root(monkeypatch: pytest.MonkeyPatch) -> None:
    config = runpy.run_path(str(Path(__file__).resolve().parents[4] / "gunicorn.conf.py"))
    calls = readings(monkeypatch, 300, 300)
    worker = FakeWorker()

    config["post_request"](worker, None, {}, None)

    assert calls == ["trim"] and worker.alive is False
    assert config["max_requests"] == 1000
    assert "workers" not in config  # still WEB_CONCURRENCY
