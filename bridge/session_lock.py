"""Coordinate interactive login with the Discord bridge on the same host."""
import contextlib
import fcntl
import logging
import time

from appserver import keyname


def _path(base, key):
    return base / 'locks' / (keyname(key) + '.lock')


def try_session_lock(base, key):
    """Keep the returned file open through teardown, including run-channel stop.

    The launcher's own lock only covers one Podman process. A late stop from
    the previous session could otherwise kill the next login container.
    """
    path = _path(base, key)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    lock = path.open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lock.close()
        if isinstance(exc, BlockingIOError):
            return None
        raise
    return lock


def take_release_request(base, key):
    """An idle session can consume a request once, even if the CLI was killed."""
    try:
        _path(base, key).with_suffix('.release').unlink()
    except FileNotFoundError:
        return False
    except OSError:
        # A local filesystem problem must not stop maintenance for other channels.
        logging.warning('Cannot read idle release request for channel %s/%s', *key)
        return False
    return True


@contextlib.contextmanager
def for_reauth(base, key, timeout=15):
    lock = try_session_lock(base, key)
    if lock is None:
        # Ask the bridge's two-second maintenance loop to close an idle
        # session. Never force-stop a container or invalidate a busy login.
        request = _path(base, key).with_suffix('.release')
        request.touch(mode=0o600)
        try:
            deadline = time.monotonic() + timeout
            while lock is None and time.monotonic() < deadline:
                time.sleep(0.2)
                lock = try_session_lock(base, key)
        finally:
            request.unlink(missing_ok=True)
        if lock is None:
            raise RuntimeError('Channel still in use. Retry when it is idle.')
    with lock:
        yield
