"""Single-writer lock and retry pacing shared by the durable local queues."""

import contextlib
from pathlib import Path

# A rejected write can cost model calls on every retry; an outage is caught up within this wait.
MAX_RETRY_SECONDS = 3600


def retry_delay(attempts: int) -> int:
    """Double the wait after every failure up to the cap; callers never give up."""
    return min(MAX_RETRY_SECONDS, 2 ** min(attempts, 30))


@contextlib.contextmanager
def delivery_lock(directory: Path, *, blocking: bool = False):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "delivery.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        acquired = False
        try:
            if __import__("os").name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            acquired = True
        except (OSError, BlockingIOError):
            pass
        try:
            yield acquired
        finally:
            if acquired:
                if __import__("os").name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)
