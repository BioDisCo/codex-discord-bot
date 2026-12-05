"""Export explicitly referenced files from the current channel's workspace.

No exec in the authenticated container, no state-volume reads, no symlinks,
no arbitrary host paths. File bytes are read through a pinned directory FD.
"""
import asyncio
import io
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import unquote

MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024
MAX_FILES = 5
MAX_PATH = 1024

# Skip fenced/inline code. Match conventional Markdown links, optional angle
# brackets around destinations, and optional titles. Encode spaces/parentheses
# in destinations or surround the destination with angle brackets.
_LINK = re.compile(
    r"(?P<code>`+)(?:(?!\1)[\s\S])*?(?:\1(?!`)|\Z)"
    r"|(?P<link>!?\[(?P<label>[^\]\r\n]{0,300})\]\\?\([ \t]*"
    r"(?P<dest><[^<>\r\n]{1,2048}>|[^\s()<>\\]{1,2048})"
    r"(?:[ \t]+(?:\"[^\"\r\n]*\"|'[^'\r\n]*'))?[ \t]*\\?\))"
)


class ExportError(Exception):
    """Fixed, non-sensitive failure reason safe to show in a channel."""


def workspace_link(dest):
    return dest.startswith(('/workspace/', 'sandbox:/workspace/'))


def parse_path(raw, *, relative=False):
    if not isinstance(raw, str) or not raw or len(raw) > MAX_PATH * 3:
        raise ExportError('invalid workspace path')
    try:
        raw = unquote(raw, errors='strict')
    except UnicodeError:
        raise ExportError('invalid workspace path') from None
    if raw.startswith('sandbox:/workspace/'):
        raw = raw[len('sandbox:'):]
    if raw.startswith('/workspace/'):
        raw = raw[len('/workspace/'):]
    elif not relative or raw.startswith('/'):
        raise ExportError('only files in /workspace can be attached')
    if not raw or len(raw) > MAX_PATH or '\\' in raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ExportError('invalid workspace path')
    parts = tuple(raw.split('/'))
    try:
        invalid = any(not p or p.startswith('.') or len(os.fsencode(p)) > 255 for p in parts)
    except UnicodeError:
        raise ExportError('invalid workspace path') from None
    if invalid:
        raise ExportError('hidden paths and path traversal are not allowed')
    # Defense in depth for conventional secret filenames. This is not a DLP
    # guarantee: arbitrary research files may still contain sensitive data.
    if parts[-1].casefold() in {'auth.json', 'bot.env', 'credentials.json', 'id_rsa', 'id_ed25519', 'id_ecdsa'} or parts[-1].casefold().endswith(('.pem', '.key', '.p12', '.pfx')):
        raise ExportError('credential-like files are not allowed')
    return parts


def artifact_parts(text):
    """Keep original order and external links; recognize local file links only."""
    pos = 0
    for m in _LINK.finditer(text):
        if m.group('code') is not None:
            continue
        dest = m.group('dest')
        if dest.startswith('<') and dest.endswith('>'):
            dest = dest[1:-1]
        if not workspace_link(dest):
            continue
        if m.start() > pos:
            yield 'text', text[pos:m.start()]
        yield 'artifact', (dest, m.group('label'))
        pos = m.end()
    if pos < len(text):
        yield 'text', text[pos:]


def workspace_root(key):
    # Import the original app-server's allowlisted environment and validated
    # channel key. Do not inherit the Discord token or execute model text.
    from appserver import ENV, HERE, keyname
    name = 'codex-v6-' + keyname(key) + '-work'
    try:
        p = subprocess.run(['podman', 'volume', 'inspect', '--format', '{{.Mountpoint}}', name],
                           cwd=HERE, env=ENV, capture_output=True, text=True, timeout=15, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ExportError('channel workspace is unavailable') from None
    root = p.stdout.strip()
    if not root or '\n' in root or not Path(root).is_absolute():
        raise ExportError('channel workspace is unavailable')
    return root


def read_regular(root, parts, limit=MAX_FILE):
    """Read a bounded regular file, never following symlinks at any level."""
    # Reject invalid direct callers as well as validated Markdown paths.
    if not parts or any(not p or p in ('.', '..') or '/' in p or '\\' in p for p in parts):
        raise ExportError('invalid workspace path')
    if limit <= 0 or limit > MAX_FILE:
        raise ExportError('attachment budget exhausted')
    dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fflags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    dfd = None
    fd = None
    try:
        dfd = os.open(root, dflags)
        for part in parts[:-1]:
            nxt = os.open(part, dflags, dir_fd=dfd)
            os.close(dfd)
            dfd = nxt
        fd = os.open(parts[-1], fflags, dir_fd=dfd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ExportError('not a regular file')
        if before.st_size > limit:
            raise ExportError('file exceeds attachment size limit')
        with os.fdopen(fd, 'rb') as f:
            fd = None
            data = f.read(limit + 1)
            after = os.fstat(f.fileno())
        if len(data) > limit:
            raise ExportError('file exceeds attachment size limit')
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or len(data) != after.st_size:
            raise ExportError('file changed while being read; try again')
        return data
    except OSError:
        raise ExportError('file missing, unreadable or a symlink') from None
    finally:
        if fd is not None:
            os.close(fd)
        if dfd is not None:
            os.close(dfd)


def safe_filename(parts):
    name = re.sub(r'[^A-Za-z0-9._-]', '_', parts[-1]).strip('.')
    if not name:
        return 'artifact'
    if len(name) > 180:
        stem, ext = os.path.splitext(name)
        name = stem[:150] + ext[:25]
    return name


async def upload(destination, filename, data, label):
    import discord
    # No model-controlled mentions or other message destinations.
    with io.BytesIO(data) as stream:
        file = discord.File(stream, filename=filename, description=label[:256] or None)
        try:
            await destination.send(file=file, allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True)
        except discord.HTTPException:
            raise ExportError('Discord rejected the attachment; check Attach Files permission and size') from None
        finally:
            file.close()


async def send_with_artifacts(destination, text, math_enabled, key, *, send_answer, send_text):
    """Attach files at the first link, preserving prose/math and deduplicating links."""
    prose = ''
    seen = set()
    attempts = 0
    budget = MAX_TOTAL
    root = None
    for kind, value in artifact_parts(text):
        if kind == 'text':
            prose += value
            continue
        raw, label = value
        try:
            parts = parse_path(raw)
        except ExportError as exc:
            prose += '\n*Attachment not sent: ' + str(exc) + '.*\n'
            continue
        if parts in seen:
            continue
        seen.add(parts)
        if attempts >= MAX_FILES or budget <= 0:
            prose += '\n*Attachment limit reached; request the file with `!files`.*\n'
            continue
        attempts += 1
        if prose.strip():
            await send_answer(destination, prose.strip(), math_enabled)
        prose = ''
        try:
            if root is None:
                root = await asyncio.to_thread(workspace_root, key)
            data = await asyncio.to_thread(read_regular, root, parts, min(MAX_FILE, budget))
            budget -= len(data)
            await upload(destination, safe_filename(parts), data, label)
        except ExportError as exc:
            await send_text(destination, f'*Could not attach `{safe_filename(parts)}`: {exc}.*')
    if prose.strip():
        await send_answer(destination, prose.strip(), math_enabled)


async def send_requested_file(destination, key, arg, *, send_text):
    """An explicit !files request is restricted to that discussion's workspace."""
    if not arg:
        await send_text(destination, 'Usage: `!files sine.png` or `!files /workspace/plots/sine.png`.')
        return
    try:
        parts = parse_path(arg, relative=True)
        root = await asyncio.to_thread(workspace_root, key)
        data = await asyncio.to_thread(read_regular, root, parts, MAX_FILE)
        await upload(destination, safe_filename(parts), data, '')
    except ExportError as exc:
        await send_text(destination, f'*Attachment not sent: {exc}.*')
