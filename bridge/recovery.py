"""Private host-side journal of unfinished turns (never mounted into Codex)."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from appserver import keyname

MAX_RECORD = 640 * 1024
# Seconds before successive recovery attempts. Persist the attempt count
# before starting work so repeated service crashes cannot reset the budget.
RETRY_DELAYS = (5, 15, 45, 120, 300)
KEY = re.compile(r'([0-9]{1,20})-([0-9]{1,20})\.json\Z')


def snowflake(value):
    return type(value) is int and 0 < value < 2**64


def validate(record):
    if not isinstance(record, dict) or set(record) != {'message', 'owner', 'research', 'prompt', 'steer', 'recoveries'}:
        raise ValueError('Invalid pending turn')
    if not snowflake(record['message']) or not snowflake(record['owner']) or type(record['research']) is not bool:
        raise ValueError('Invalid pending turn identity')
    if record['prompt'] is not None and (not isinstance(record['prompt'], str) or len(record['prompt']) > 64000):
        raise ValueError('Invalid pending prompt')
    if type(record['recoveries']) is not int or not 0 <= record['recoveries'] <= len(RETRY_DELAYS):
        raise ValueError('Invalid recovery count')
    steer = record['steer']
    if steer is not None:
        if (not isinstance(steer, dict) or set(steer) != {'message','owner','prompt'}
                or not snowflake(steer['message']) or not snowflake(steer['owner'])
                or not isinstance(steer['prompt'], str) or len(steer['prompt']) > 64000):
            raise ValueError('Invalid pending steering input')
    return record


# Retain the legacy research field for compatibility with saved journals.
# All turns now use adaptive research instructions, independent of this flag.
def new(message, owner, research=False):
    return validate({'message':message, 'owner':owner, 'research':research, 'prompt':None, 'steer':None, 'recoveries':0})


class Journal:
    def __init__(self, base):
        self.root = Path(base) / 'pending-turns'

    @contextlib.contextmanager
    def locked(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Also persist the journal directory itself, including on first use.
        fd = os.open(self.root.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
        with (self.root / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def path(self, key):
        return self.root / (keyname(key) + '.json')

    def read(self, key):
        try:
            with self.path(key).open('rb') as f:
                data = f.read(MAX_RECORD + 1)
        except FileNotFoundError:
            return None
        if len(data) > MAX_RECORD:
            raise ValueError('Pending turn too large')
        return validate(json.loads(data))

    def keys(self):
        for p in sorted(self.root.glob('*.json')):
            m = KEY.fullmatch(p.name)
            if m:
                k = tuple(map(int, m.groups()))
                if all(snowflake(v) for v in k):
                    yield k

    def _sync(self):
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write(self, key, record):
        data = json.dumps(validate(record), ensure_ascii=False).encode('utf-8')
        if len(data) > MAX_RECORD:
            raise ValueError('Pending turn too large')
        fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=self.root)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(tmp, self.path(key))
            self._sync()
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)

    def create(self, key, record):
        with self.locked():
            if self.read(key) is not None:
                return False
            self._write(key, record)
            return True

    def update(self, key, record):
        """Never resurrect a cancelled/revoked turn or overwrite its successor."""
        with self.locked():
            current = self.read(key)
            if current is None or current['message'] != record['message']:
                return False
            self._write(key, record)
            return True

    def remove(self, key, message=None):
        with self.locked():
            if message is not None:
                current = self.read(key)
                if current is None or current['message'] != message:
                    return False
            try:
                self.path(key).unlink()
            except FileNotFoundError:
                return False
            self._sync()
            return True
