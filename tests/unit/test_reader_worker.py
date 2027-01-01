"""The reader's worker process: a file that kills it doesn't stop the next one."""

import os

import pytest

from reader.worker import Worker, WorkerDied


def test_the_worker_is_kept_between_files_and_replaced_when_too_big():
    worker = Worker()
    first = worker.run(os.getpid)
    assert first != os.getpid()
    assert worker.run(os.getpid) == first
    worker.keep_below = -1  # Any size is too big now.
    worker.run(os.getpid)
    assert worker.pool is None
    worker.stop()


def test_a_killed_worker_is_an_error_and_the_next_file_gets_a_new_one():
    worker = Worker()
    with pytest.raises(WorkerDied):
        worker.run(os._exit, 1)
    assert worker.run(abs, -3) == 3
    worker.stop()


def test_an_error_in_a_file_keeps_its_type():
    worker = Worker()
    with pytest.raises(ValueError):
        worker.run(int, "x")
    worker.stop()
