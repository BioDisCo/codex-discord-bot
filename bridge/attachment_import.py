"""Import actual Discord attachments into a single, already verified workspace.

No arbitrary URLs, redirects, file extraction, execution, or state-volume access.
Workspace directory components are opened without following symlinks.
"""
import asyncio
import contextlib
import os
import re
import secrets
from urllib.parse import urlsplit

from artifact_export import workspace_root

MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_FILES = 10
CDN = {'cdn.discordapp.com', 'media.discordapp.net'}


class ImportErrorSafe(Exception):
    """Fixed errors safe to disclose; never expose signed CDN URLs."""


def snowflake(n):
    if type(n) is not int or not 0 < n < 2**64:
        raise ImportErrorSafe('invalid attachment identity')
    return str(n)


def attachment_url(url, channel, attachment):
    try:
        if not isinstance(url,str) or len(url)>4096 or any(ord(c)<32 or ord(c)==127 for c in url):
            raise ImportErrorSafe('invalid attachment URL')
        p = urlsplit(url)
        if (p.scheme != 'https' or p.hostname not in CDN or p.username is not None
                or p.password is not None or p.port not in (None, 443) or p.fragment
                or not p.path.startswith('/attachments/' + snowflake(channel) + '/' + snowflake(attachment) + '/')
                or not p.path.rsplit('/',1)[-1]):
            raise ImportErrorSafe('not an originating Discord attachment URL')
    except (ValueError, TypeError, AttributeError):
        raise ImportErrorSafe('invalid attachment URL') from None
    return url


def filename(value):
    name = re.sub(r'[^A-Za-z0-9._-]', '_', str(value)).strip('.') or 'upload'
    stem, ext = os.path.splitext(name)
    return stem[:120] + ext[:24]


def store(root, message, attachment, name, data):
    """Create a fresh file, never overwrite even if the workspace is adversarial."""
    dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    dirs = ('uploads', snowflake(message))
    stem = snowflake(attachment) + '-'
    name = filename(name)
    fd = None
    leaf = None
    try:
        fd = os.open(root, dflags)
        for part in dirs:
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            nxt = os.open(part, dflags, dir_fd=fd)
            os.close(fd); fd = nxt
        candidate = stem + name
        for _ in range(5):
            try:
                out = os.open(candidate, fflags, 0o600, dir_fd=fd)
                leaf = candidate
                break
            except FileExistsError:
                candidate = stem + secrets.token_hex(6) + '-' + name
        else:
            raise ImportErrorSafe('workspace filename collision')
        with os.fdopen(out, 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.fsync(fd)
        result = '/workspace/' + '/'.join((*dirs, leaf))
        leaf = None
        return result
    except OSError:
        raise ImportErrorSafe('workspace upload path is unavailable') from None
    finally:
        if fd is not None:
            if leaf is not None:
                with contextlib.suppress(OSError):
                    os.unlink(leaf, dir_fd=fd)
            os.close(fd)


async def download(url, size):
    # aiohttp is a dependency of discord.py. Import lazily for offline tests.
    import aiohttp
    timeout = aiohttp.ClientTimeout(total=90, connect=15, sock_read=30)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False, auto_decompress=False,
                                     headers={'Accept-Encoding':'identity'}) as session:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                raise ImportErrorSafe('Discord download failed or expired')
            if response.content_length is not None and response.content_length != size:
                raise ImportErrorSafe('attachment size mismatch')
            data = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                if len(data) + len(chunk) > size:
                    raise ImportErrorSafe('attachment exceeds declared size')
                data.extend(chunk)
            if len(data) != size:
                raise ImportErrorSafe('attachment size mismatch')
            return bytes(data)


class Importer:
    """A per-turn import budget. Latest request is imported first."""
    def __init__(self, key, permitted):
        self.key = key
        self.permitted = permitted
        self.count = 0
        self.warned = False
        self.total = 0
        self.root = None

    async def message(self, m):
        if ((getattr(getattr(m,'guild',None),'id',None), getattr(getattr(m,'channel',None),'id',None)) != self.key
                or getattr(m.author,'bot',False) or getattr(m,'webhook_id',None)):
            return []
        rows = []
        for a in getattr(m,'attachments',()):
            if self.count >= MAX_FILES:
                if not self.warned:
                    rows.append({'error':'Additional attachments skipped (10-file turn budget)'})
                    self.warned=True
                break
            self.count += 1
            if not self.permitted():
                raise asyncio.CancelledError
            row = {'name':str(a.filename)[:240]}
            rows.append(row)
            try:
                size = a.size
                if type(size) is not int or not 0 <= size <= MAX_FILE:
                    raise ImportErrorSafe('attachment exceeds 25 MiB or has invalid size')
                if self.total + size > MAX_TOTAL:
                    raise ImportErrorSafe('turn attachment budget exhausted')
                url = attachment_url(a.url,self.key[1],a.id)
                # Count failed downloads too; avoid repeatedly consuming resources.
                self.total += size
                if self.root is None:
                    self.root = await asyncio.to_thread(workspace_root,self.key)
                data = await download(url,size)
                if not self.permitted():
                    raise asyncio.CancelledError
                row['path'] = await asyncio.to_thread(store,self.root,m.id,a.id,a.filename,data)
                row['bytes'] = size
            except ImportErrorSafe as e:
                row['error'] = str(e)
            except Exception:
                row['error'] = 'attachment could not be imported'
        return rows
