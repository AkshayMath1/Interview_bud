"""Reads files in a process of their own, so their memory can be given back.

Docling keeps what it used: after one 42-page scan the reader held 5.6 GB, and the next big
file ran Docker out of memory and killed the service. The worker stays between files (its
models take a while to load) and is replaced once it has grown too big. If a file still
uses up the memory, only the worker dies: the caller gets an error, and the next file a new
worker.
"""

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

KEEP_BELOW_BYTES = 2_500_000_000  # Docling's models alone take about 2 GB.


class WorkerDied(Exception):
    """The worker was killed while reading, almost always for using too much memory."""


def memory_used() -> int:
    """This process's memory in bytes; 0 where Linux's /proc isn't there to ask."""
    try:
        status = Path("/proc/self/status").read_text()
    except OSError:
        return 0
    return next(int(x.split()[1]) * 1024 for x in status.splitlines() if x.startswith("VmRSS"))


def _job(function, args):
    return function(*args), memory_used()


class Worker:
    """Runs one function at a time; the caller holds the lock."""

    def __init__(self, keep_below: int = KEEP_BELOW_BYTES) -> None:
        self.keep_below = keep_below
        self.pool: ProcessPoolExecutor | None = None

    def run(self, function, *args):
        if self.pool is None:
            # "spawn" starts clean; a copy of this process would copy its threads' locks.
            context = multiprocessing.get_context("spawn")
            self.pool = ProcessPoolExecutor(max_workers=1, mp_context=context)
        try:
            result, used = self.pool.submit(_job, function, args).result()
        except BrokenProcessPool as error:
            self.stop()
            raise WorkerDied from error
        if used > self.keep_below:
            self.stop()
        return result

    def stop(self) -> None:
        if self.pool:
            self.pool.shutdown()
        self.pool = None
