import threading

import pytest

from yt_transcript_dl.jobs import JobBusy, JobKind, JobManager, JobStatus


def _wait(manager: JobManager, timeout: float = 5) -> None:
    done = threading.Event()
    # A job already finished before we attached is fine; poll the status instead.
    for _ in range(int(timeout * 50)):
        job = manager.current
        if job is not None and not job.is_active:
            return
        done.wait(0.02)
    raise AssertionError("job did not finish in time")


def test_job_runs_and_reports_its_message():
    manager = JobManager()
    manager.submit(JobKind.DOWNLOAD, "test", lambda ctx: "all good")
    _wait(manager)

    job = manager.current
    assert job.status == JobStatus.DONE
    assert job.message == "all good"


def test_second_job_is_refused_while_one_is_active():
    manager = JobManager()
    release = threading.Event()
    manager.submit(JobKind.WATCH, "cycle", lambda ctx: release.wait(5) and "done")

    # This is the guarantee the UI relies on: no download during a watcher cycle.
    with pytest.raises(JobBusy) as excinfo:
        manager.submit(JobKind.DOWNLOAD, "url", lambda ctx: "never runs")

    assert excinfo.value.current.kind == JobKind.WATCH
    release.set()
    _wait(manager)


def test_slot_frees_up_after_a_job_finishes():
    manager = JobManager()
    manager.submit(JobKind.WATCH, "cycle", lambda ctx: "done")
    _wait(manager)

    manager.submit(JobKind.DOWNLOAD, "url", lambda ctx: "second")
    _wait(manager)
    assert manager.current.message == "second"


def test_failing_job_reports_error_and_frees_the_slot():
    manager = JobManager()

    def boom(ctx):
        raise RuntimeError("kaboom")

    manager.submit(JobKind.DOWNLOAD, "url", boom)
    _wait(manager)

    assert manager.current.status == JobStatus.ERROR
    assert "kaboom" in manager.current.message
    assert not manager.is_busy()


def test_stop_request_cancels_a_sleeping_job():
    manager = JobManager()
    started = threading.Event()

    def slow(ctx):
        started.set()
        ctx.sleep(30)
        return "should not reach here"

    job = manager.submit(JobKind.DOWNLOAD, "url", slow)
    assert started.wait(5)
    assert manager.request_stop(job.id) is True
    _wait(manager)

    assert manager.current.status == JobStatus.STOPPED


def test_stop_is_ignored_when_nothing_is_running():
    assert JobManager().request_stop() is False


def test_answering_a_prompt_resumes_the_job():
    manager = JobManager()
    manager.submit(
        JobKind.DOWNLOAD, "url",
        lambda ctx: f"got {ctx.ask({'kind': 'limit', 'total': 5})['count']}",
    )

    for _ in range(250):
        job = manager.current
        if job and job.status == JobStatus.AWAITING_INPUT:
            break
        threading.Event().wait(0.02)
    else:
        raise AssertionError("job never asked")

    assert manager.answer({"count": 3}) is True
    _wait(manager)
    assert manager.current.message == "got 3"


def test_stopping_a_prompted_job_cancels_the_ask():
    manager = JobManager()

    def asker(ctx):
        answer = ctx.ask({"kind": "limit", "total": 5})
        return "cancelled" if answer is None else "answered"

    job = manager.submit(JobKind.DOWNLOAD, "url", asker)
    for _ in range(250):
        current = manager.current
        if current and current.status == JobStatus.AWAITING_INPUT:
            break
        threading.Event().wait(0.02)

    manager.request_stop(job.id)
    _wait(manager)
    assert manager.current.message == "cancelled"


def test_log_entries_are_buffered_and_published():
    manager = JobManager()
    listener = manager.subscribe()
    manager.log("hello", level="warn")

    event = listener.get(timeout=2)
    assert event["type"] == "log"
    assert event["entry"]["text"] == "hello"
    assert event["entry"]["level"] == "warn"
    assert manager.recent_log()[-1]["text"] == "hello"
