"""Reauthentication with real policy, journal and lock files, without OAuth."""
import asyncio
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, call, patch

import access
import appserver
import manage
from recovery import Journal, new
import session_lock
import test_manage


class Reauth(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(manage, 'BASE', self.base))
        stack.enter_context(patch.object(appserver, 'HERE', self.base / 'v6'))
        stack.enter_context(patch.object(appserver, 'fingerprint', return_value='current'))
        self.tty = stack.enter_context(patch.object(manage.sys.stdin, 'isatty', return_value=True))
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.login = stack.enter_context(patch.object(manage, 'run_channel',
            return_value=subprocess.CompletedProcess([], 0)))
        self.verify = stack.enter_context(patch.object(manage, 'verify', side_effect=self.mark))
        self.a, self.b = (1, 2), (3, 4)
        access.change(self.base, 'init')
        access.change(self.base, 'invokers', 'owner')
        for key in (self.b, self.a):
            access.change(self.base, 'add', key)
            self.mark(key)

    def mark(self, key):
        appserver.atomic_json(appserver.verified_path(key), {'verified': True, 'fingerprint': 'current'})

    def test_force_verified_login_preserves_policy_thread_and_saved_request(self):
        policy = self.base / 'channels.json'
        meta = appserver.state_path(self.a)
        appserver.atomic_json(meta, {'thread': 'same-thread', 'last_message': 123})
        journal = Journal(self.base)
        journal.create(self.a, new(123, 456))
        untouched = [policy, meta, journal.path(self.a), appserver.verified_path(self.b)]
        before = [p.read_bytes() for p in untouched]

        def login(action, key):
            self.assertEqual((action, key), ('login', self.a))
            self.assertFalse(appserver.is_verified(key))
            self.assertIsNone(session_lock.try_session_lock(self.base, key))
            return subprocess.CompletedProcess([], 0)
        self.login.side_effect = login
        manage.main(['reauth', manage.url(self.a) + '/123'])
        self.login.assert_called_once_with('login', self.a)
        self.verify.assert_awaited_once_with(self.a)
        self.assertTrue(appserver.is_verified(self.a))
        self.assertIn('!resume', self.out.getvalue())
        self.assertEqual(before, [p.read_bytes() for p in untouched])
        with session_lock.for_reauth(self.base, self.a, timeout=0):
            pass

    def test_all_continues_and_reports_only_failures(self):
        appserver.verified_path(self.b).unlink()
        self.login.side_effect = [subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]
        with self.assertRaises(RuntimeError) as error:
            manage.main(['reauth', '--all'])
        self.assertEqual(self.login.call_args_list, [call('login', self.a), call('login', self.b)])
        self.verify.assert_awaited_once_with(self.b)
        self.assertFalse(appserver.is_verified(self.a))
        self.assertTrue(appserver.is_verified(self.b))
        self.assertIn('codex-discord reauth ' + manage.url(self.a), str(error.exception))
        self.assertNotIn(manage.url(self.b), str(error.exception))
        self.assertEqual(access.load(self.base), ('owner', {self.a, self.b}))

    def test_verification_fails_closed_without_private_diagnostics(self):
        self.verify.side_effect = subprocess.CalledProcessError(1, ['secret'], stderr='secret')
        with self.assertRaises(RuntimeError) as error:
            manage.main(['reauth', manage.url(self.a)])
        self.assertIn('Live verification failed', self.err.getvalue())
        self.assertNotIn('secret', str(error.exception) + self.err.getvalue() + self.out.getvalue())
        self.assertFalse(appserver.is_verified(self.a))
        self.assertIn(self.a, access.load(self.base)[1])

    def test_missing_marker_is_a_failure(self):
        self.verify.side_effect = None
        with self.assertRaises(RuntimeError):
            manage.main(['reauth', manage.url(self.a)])
        self.assertFalse(appserver.is_verified(self.a))

    def test_bad_arguments_unknown_channel_and_noninteractive_are_harmless(self):
        for args in ([], ['--al'], ['--all', manage.url(self.a)], [manage.url(self.a), '--all']):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                manage.main(['reauth', *args])
        for target in ('malformed', manage.url((3, 2))):
            with self.assertRaises(ValueError):
                manage.main(['reauth', target])
        self.tty.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'interactive'):
            manage.main(['reauth', '--all'])
        self.assertTrue(appserver.is_verified(self.a))
        self.assertTrue(appserver.is_verified(self.b))
        self.login.assert_not_called()
        self.verify.assert_not_awaited()

    def test_empty_policy_does_nothing(self):
        for key in (self.a, self.b):
            access.change(self.base, 'remove', key)
        manage.main(['reauth', '--all'])
        self.login.assert_not_called()
        self.assertIn('No authorized channels', self.out.getvalue())

    def test_busy_channel_keeps_verification_and_login(self):
        with session_lock.try_session_lock(self.base, self.a), \
                patch.object(session_lock.time, 'monotonic', side_effect=[0, 60]):
            with self.assertRaises(RuntimeError):
                manage.main(['reauth', manage.url(self.a)])
        self.assertTrue(appserver.is_verified(self.a))
        self.assertFalse(session_lock.take_release_request(self.base, self.a))
        self.login.assert_not_called()
        self.assertIn('idle', self.err.getvalue())

    def test_interruption_releases_lock_and_leaves_remaining_channels_alone(self):
        self.login.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            manage.main(['reauth', '--all'])
        self.login.assert_called_once_with('login', self.a)
        self.assertFalse(appserver.is_verified(self.a))
        self.assertTrue(appserver.is_verified(self.b))
        with session_lock.for_reauth(self.base, self.a, timeout=0):
            pass


class LiveBridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bot, _ = test_manage.Routing().load_bot()
        self.bot.BASE = self.base
        self.bot.IDLE = 0
        self.bot.is_verified = lambda key: True
        self.key = (1, 2)

    async def test_idle_release_waits_for_turn_and_close(self):
        b, k = self.bot, self.key
        session = b.ChannelSession(k)
        with patch.object(appserver.AppServer, 'open', new_callable=AsyncMock):
            await session.open()
        b.sessions[k] = session
        other = (3, 4)
        b.sessions[other] = AsyncMock()

        async def close():
            self.assertIsNone(session_lock.try_session_lock(self.base, k))

        def login():
            with session_lock.for_reauth(self.base, k, timeout=4):
                self.assertNotIn(k, b.sessions)

        with patch.object(b, 'healthy', return_value=True), \
                patch.object(appserver.AppServer, 'close', side_effect=close) as closed:
            async with b.reserve(k):
                worker = asyncio.create_task(asyncio.to_thread(login))
                for _ in range(100):
                    if list((self.base / 'locks').glob('*.release')):
                        break
                    await asyncio.sleep(0.01)
                await b.reap_idle({k, other})
                closed.assert_not_awaited()
            await b.reap_idle({k, other})
            await worker
            closed.assert_awaited_once()
            b.sessions[other].close.assert_not_awaited()

    async def test_cannot_launch_during_login_or_after_failed_verification(self):
        b, k = self.bot, self.key
        with patch.object(appserver.AppServer, 'open', new_callable=AsyncMock) as opened:
            with session_lock.for_reauth(self.base, k), self.assertRaises(appserver.RpcError):
                await b.acquire(k, {})
            b.is_verified = lambda _: False
            with self.assertRaises(appserver.RpcError):
                await b.acquire(k, {})
            opened.assert_not_awaited()
        self.assertFalse(b.sessions)
        with session_lock.for_reauth(self.base, k, timeout=0):
            pass
