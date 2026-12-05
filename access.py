#!/usr/bin/env python3
"""Local-only administration of the Discord bridge's explicit channel allowlist."""
import json
import os
import pathlib
import re
import tempfile
import fcntl

BASE = pathlib.Path(__file__).resolve().parent
FILE = 'channels.json'
URL = re.compile(r'https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/channels/([0-9]{1,20})/([0-9]{1,20})(?:/[0-9]{1,20})?/?')


def snowflake(value):
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,20}', str(value)):
        raise ValueError('Expected a numeric Discord ID')
    number = int(value)
    if not 0 < number < 2**64:
        raise ValueError('Discord ID out of range')
    return number


def parse_url(value):
    m = URL.fullmatch(value.strip())
    if not m:
        raise ValueError('Expected a Discord server channel URL: https://discord.com/channels/SERVER_ID/CHANNEL_ID')
    return tuple(snowflake(x) for x in m.groups())


def validate(data):
    if not isinstance(data, dict) or set(data) != {'invokers', 'channels'}:
        raise ValueError('Invalid channel configuration')
    if data['invokers'] not in ('owner', 'all') or not isinstance(data['channels'], list):
        raise ValueError('Invalid channel configuration')
    channels = set()
    for row in data['channels']:
        if not isinstance(row, dict) or set(row) != {'guild', 'channel'}:
            raise ValueError('Invalid channel entry')
        channels.add((snowflake(row['guild']), snowflake(row['channel'])))
    return data['invokers'], frozenset(channels)


def load(base=BASE, require=True):
    try:
        return validate(json.loads((base / FILE).read_text()))
    except FileNotFoundError:
        if require:
            raise
        # Fresh configuration: enrollment is explicit, invocation is collaborative.
        return 'all', frozenset()


def current(base=BASE):
    """Fail closed when the live policy is missing or invalid."""
    try:
        return load(base)
    except (OSError, ValueError, TypeError, KeyError):
        return 'owner', frozenset()


def permitted(key, uid, owner, base=BASE):
    invokers, channels = current(base)
    return key in channels and (uid == owner or invokers == 'all')


def save(base, invokers, channels):
    data = {'invokers': invokers, 'channels': [{'guild': str(g), 'channel': str(c)} for g, c in sorted(channels)]}
    validate(data)
    fd, tmp = tempfile.mkstemp(prefix='.channels-', dir=base)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, base / FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)



def change(base, action, value=None):
    """Atomic read-modify-write for CLI; no Discord credentials are parsed."""
    with open(base / '.channels.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        invokers, channels = load(base, require=action != 'init')
        channels = set(channels)
        if action == 'add':
            channels.add(value)
        elif action == 'remove':
            channels.discard(value)
        elif action == 'invokers':
            invokers = value
        elif action != 'init':
            raise ValueError('Unknown configuration operation')
        save(base, invokers, channels)
        return invokers, frozenset(channels)
