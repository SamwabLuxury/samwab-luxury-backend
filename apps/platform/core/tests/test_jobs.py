"""Jobs that run every few minutes (build E30).

Render's free plan has no scheduler, so a monitor (UptimeRobot, free plan) calls a
secret address every 5 minutes: ``GET /api/v1/jobs/run/<secret>/``. Each call runs
every job the apps registered, inside a time limit, and says what each one did.
"""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from django.core.checks import Error
from django.test import Client, override_settings

from apps.platform.core import checks, jobs

SECRET = "s" * 40
RUN = f"/api/v1/jobs/run/{SECRET}/"


class Clock:
    """A clock the test moves by hand: each job adds the seconds it 'took'."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def only_these_jobs(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Replace the registered jobs with test ones; ``ran`` records the calls."""
    ran: list[str] = []
    monkeypatch.setattr(jobs, "_JOBS", [])
    yield ran


def job(
    ran: list[str],
    name: str,
    counts: dict[str, int],
    clock: Clock | None = None,
    takes: float = 0.0,
    fails: bool = False,
) -> None:
    def run(until: float) -> dict[str, int]:
        ran.append(name)
        if clock is not None:
            clock.now += takes
        if fails:
            raise RuntimeError("the provider did not answer")
        return counts

    jobs.register(name, run)


# ---------- The registry and the runner ----------


def test_jobs_run_in_the_order_they_were_registered(only_these_jobs: list[str]) -> None:
    job(only_these_jobs, "first", {"done": 1})
    job(only_these_jobs, "second", {"done": 2})

    report = jobs.run_all(seconds=20)

    assert only_these_jobs == ["first", "second"]
    assert report == [
        {"job": "first", "status": "done", "counts": {"done": 1}},
        {"job": "second", "status": "done", "counts": {"done": 2}},
    ]


def test_registering_the_same_name_again_replaces_it(only_these_jobs: list[str]) -> None:
    job(only_these_jobs, "first", {"done": 1})
    job(only_these_jobs, "first", {"done": 9})

    assert jobs.run_all(seconds=20) == [{"job": "first", "status": "done", "counts": {"done": 9}}]


def test_each_job_is_told_when_to_stop(only_these_jobs: list[str]) -> None:
    clock = Clock()
    seen: list[float] = []

    def watch(until: float) -> dict[str, int]:
        seen.append(until)
        return {}

    jobs.register("watch", watch)

    jobs.run_all(seconds=20, clock=clock)

    assert seen == [120.0]


def test_jobs_not_started_once_the_time_is_used_up(only_these_jobs: list[str]) -> None:
    clock = Clock()
    job(only_these_jobs, "slow", {"done": 1}, clock, takes=25)
    job(only_these_jobs, "next", {"done": 1}, clock)

    report = jobs.run_all(seconds=20, clock=clock)

    assert only_these_jobs == ["slow"]
    assert report[1] == {"job": "next", "status": "not_started", "counts": {}}


def test_a_failing_job_does_not_stop_the_others(
    only_these_jobs: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    job(only_these_jobs, "broken", {}, fails=True)
    job(only_these_jobs, "fine", {"done": 3})

    with caplog.at_level(logging.ERROR):
        report = jobs.run_all(seconds=20)

    assert report == [
        {"job": "broken", "status": "failed", "counts": {}},
        {"job": "fine", "status": "done", "counts": {"done": 3}},
    ]
    assert "job broken failed" in caplog.text
    assert "the provider did not answer" in caplog.text  # the traceback is logged


def test_what_each_job_did_is_logged(
    only_these_jobs: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    job(only_these_jobs, "first", {"freed": 2})

    with caplog.at_level(logging.INFO, logger="apps.platform.core.jobs"):
        jobs.run_all(seconds=20)

    assert "jobs ran: first done freed=2" in caplog.text


# ---------- The secret address ----------


@override_settings(JOBS_SECRET=SECRET)
def test_the_right_secret_runs_every_job(client: Client, only_these_jobs: list[str]) -> None:
    job(only_these_jobs, "first", {"done": 1})

    response = client.get(RUN)

    assert response.status_code == 200
    assert only_these_jobs == ["first"]
    assert response.json() == {"jobs": [{"job": "first", "status": "done", "counts": {"done": 1}}]}


@override_settings(JOBS_SECRET=SECRET)
@pytest.mark.parametrize("wrong", ["nope", "s" * 39, "s" * 41, "S" * 40])
def test_a_wrong_secret_is_not_found_and_runs_nothing(
    client: Client, only_these_jobs: list[str], wrong: str
) -> None:
    job(only_these_jobs, "first", {"done": 1})

    response = client.get(f"/api/v1/jobs/run/{wrong}/")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"  # the same answer as any unknown address
    assert only_these_jobs == []


@override_settings(JOBS_SECRET="")
def test_without_a_secret_the_address_is_switched_off(
    client: Client, only_these_jobs: list[str]
) -> None:
    job(only_these_jobs, "first", {"done": 1})

    assert client.get("/api/v1/jobs/run/x/").status_code == 404
    assert only_these_jobs == []


@override_settings(JOBS_SECRET=SECRET)
def test_only_get_is_answered(client: Client, only_these_jobs: list[str]) -> None:
    job(only_these_jobs, "first", {"done": 1})

    assert client.post(RUN).status_code == 405
    assert only_these_jobs == []


@override_settings(JOBS_SECRET=SECRET, JOBS_SECONDS=7)
def test_the_time_limit_comes_from_settings(
    client: Client, only_these_jobs: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_run_all(seconds: float) -> list[dict[str, Any]]:
        seen["seconds"] = seconds
        return []

    monkeypatch.setattr(jobs, "run_all", fake_run_all)

    client.get(RUN)

    assert seen == {"seconds": 7}


@override_settings(JOBS_SECRET=SECRET)
def test_the_answer_is_never_cached(client: Client, only_these_jobs: list[str]) -> None:
    assert "no-store" in client.get(RUN)["Cache-Control"]


def test_the_address_is_not_in_the_api_schema(client: Client) -> None:
    schema = client.get("/api/v1/schema/?format=json").json()

    assert not [path for path in schema["paths"] if "jobs" in path]


def test_the_default_time_limit_leaves_room_under_renders_30_seconds() -> None:
    from django.conf import settings

    assert 0 < settings.JOBS_SECONDS <= 20


# ---------- The start-up check on the secret ----------


@override_settings(JOBS_SECRET="short")  # noqa: S106 (made up)
def test_a_short_secret_stops_the_app_starting() -> None:
    [problem] = checks.check_jobs_secret(None)

    assert isinstance(problem, Error)
    assert problem.id == "core.E002"
    assert "at least 32" in problem.msg


@override_settings(JOBS_SECRET="has spaces, long enough for the length rule")  # noqa: S106 (made up)
def test_a_secret_must_be_letters_digits_dash_or_underscore() -> None:
    [problem] = checks.check_jobs_secret(None)

    assert problem.id == "core.E002"


@pytest.mark.parametrize("secret", ["", SECRET, "aB3_-" * 8])
def test_no_secret_or_a_good_one_passes(secret: str) -> None:
    with override_settings(JOBS_SECRET=secret):
        assert checks.check_jobs_secret(None) == []
