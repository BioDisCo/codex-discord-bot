"""Resource lifecycle and local reporting tests (no running containers required)."""
import asyncio
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

import access
import manage
import resources
from recovery import Journal, new
import test_manage


def server(k, last_used=0, *, disconnected=False):
    return types.SimpleNamespace(key=k, last_used=last_used, closed=False,
        proc=types.SimpleNamespace(returncode=1 if disconnected else None),
        reader=Mock(done=Mock(return_value=disconnected)), close=AsyncMock(),
        open=AsyncMock(), load_thread=AsyncMock())


class PoolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b, _ = test_manage.Routing().load_bot()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b.BASE = Path(tmp.name)
        self.b.IDLE = 600
        self.b.MAX_LIVE = 2
        self.a, self.c, self.d = (1, 2), (1, 3), (2, 4)
        self.meta = {'thread': 'old-native-thread', 'model': 'sol', 'effort': 'high'}

    async def test_idle_default_and_explicit_disable(self):
        self.assertEqual(test_manage.Routing().load_bot()[0].IDLE, 600)
        self.assertEqual(test_manage.Routing().load_bot({'CODEX_DISCORD_IDLE_SECONDS':'0'})[0].IDLE, 0)
        self.assertEqual(test_manage.Routing().load_bot({'V6_IDLE_SECONDS':'0'})[0].IDLE, 0)

    async def test_expired_idle_closed_even_if_request_queued(self):
        s = server(self.a, time.monotonic()-601)
        self.b.sessions[self.a] = s
        self.b.active[self.a] = self.b.Job(123)
        await self.b.reap_idle({self.a})
        s.close.assert_awaited_once()
        self.assertNotIn(self.a, self.b.sessions)
        self.assertIn(self.a, self.b.active)

    async def test_active_turn_never_evicted_for_age(self):
        s = server(self.a, time.monotonic()-360000)
        self.b.sessions[self.a] = s
        async with self.b.reserve(self.a):
            await self.b.reap_idle({self.a})
            s.close.assert_not_awaited()
        self.assertNotIn(self.a, self.b.leased)
        self.assertLess(time.monotonic()-s.last_used, 1)

    async def test_least_recently_used_not_queued_job_pin(self):
        self.b.sessions[self.a] = older = server(self.a, time.monotonic()-100)
        self.b.sessions[self.c] = newer = server(self.c, time.monotonic()-20)
        self.b.active[self.a] = self.b.Job(123)
        self.b.active[self.c] = self.b.Job(123)
        replacement = server(self.d)
        with patch.object(self.b, 'ChannelSession', return_value=replacement):
            async with self.b.reserve(self.d):
                got = await self.b.acquire(self.d, self.meta)
                self.assertIs(got, replacement)
        older.close.assert_awaited_once()
        newer.close.assert_not_awaited()
        replacement.load_thread.assert_awaited_once_with('old-native-thread', 'sol', 'high')
        self.assertEqual(set(self.b.sessions), {self.c, self.d})

    async def test_never_evict_leased_channel_for_capacity(self):
        self.b.slots = asyncio.Semaphore(2)
        self.b.sessions[self.a] = older = server(self.a, time.monotonic()-100)
        self.b.sessions[self.c] = newer = server(self.c, time.monotonic()-20)
        with patch.object(self.b, 'ChannelSession', return_value=server(self.d)):
            async with self.b.reserve(self.a):
                async with self.b.reserve(self.d):
                    await self.b.acquire(self.d, self.meta)
        older.close.assert_not_awaited()
        newer.close.assert_awaited_once()

    async def test_revoked_and_disconnected_idle_closed_with_timeout_disabled(self):
        self.b.IDLE = 0
        self.b.sessions = {self.a: server(self.a), self.c: server(self.c, disconnected=True),
                           self.d: server(self.d)}
        a, c, d = (self.b.sessions[k] for k in (self.a,self.c,self.d))
        await self.b.reap_idle({self.c,self.d})
        a.close.assert_awaited_once(); c.close.assert_awaited_once(); d.close.assert_not_awaited()
        self.assertEqual(set(self.b.sessions), {self.d})

    async def test_cancelled_turn_releases_lease(self):
        entered = asyncio.Event()
        async def hold():
            async with self.b.reserve(self.a):
                entered.set()
                await asyncio.Future()
        task = asyncio.create_task(hold())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.b.leased)
        async with self.b.reserve(self.c):
            self.assertEqual(self.b.leased, {self.c})

    async def test_queued_turn_does_not_consume_slot(self):
        entered = asyncio.Event()
        async def queued():
            async with self.b.reserve(self.c):
                entered.set()
        async with self.b.reserve(self.a):
            t = asyncio.create_task(queued())
            await asyncio.sleep(0)
            self.assertEqual(self.b.leased, {self.a})
            self.assertFalse(entered.is_set())
        await t
        self.assertTrue(entered.is_set())
        self.assertFalse(self.b.leased)

    async def test_reopening_after_eviction_uses_saved_thread(self):
        old = server(self.a, time.monotonic()-601)
        self.b.sessions[self.a] = old
        await self.b.reap_idle({self.a})
        new_server = server(self.a)
        with patch.object(self.b,'ChannelSession',return_value=new_server):
            async with self.b.reserve(self.a):
                await self.b.acquire(self.a,self.meta)
        old.close.assert_awaited_once()
        new_server.load_thread.assert_awaited_once_with('old-native-thread','sol','high')

    async def test_failed_idle_cleanup_does_not_abort_others(self):
        a = server(self.a, time.monotonic()-601)
        a.close.side_effect = OSError('private diagnostic')
        c = server(self.c, time.monotonic()-601)
        self.b.sessions = {self.a:a,self.c:c}
        with self.assertLogs(level='WARNING') as logs:
            await self.b.reap_idle({self.a,self.c})
        self.assertNotIn('private diagnostic',' '.join(logs.output))
        c.close.assert_awaited_once()


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        access.change(self.base,'init')
        access.change(self.base,'add',(1,2))
        Journal(self.base).create((1,2),new(100,123))
        # The report must not read or print configuration contents.
        (self.base/'bot.env').write_text('DISCORD_BOT_TOKEN=secret-token-value\n')

    def capture(self, response, disk=False):
        out = io.StringIO()
        with patch.object(resources,'run',side_effect=response) as run, contextlib.redirect_stdout(out):
            resources.report(self.base,{},disk=disk)
        return out.getvalue(), [c.args[0] for c in run.call_args_list]

    def test_running_stats_only_for_matching_containers(self):
        def response(args, env, **kw):
            if args[1]=='info': return str(self.base)
            if args[1:3]==['image','inspect']: return 'v4.36.0'
            if args[1]=='ps': return 'codex-v6-1-2\nunrelated\ncodex-v6-0-1\ncodex-v6-1-2'
            if args[1]=='stats': return 'codex-v6-1-2  5%  200MiB / 2GiB  4'
            self.fail(f'unexpected call: {args}')
        result,calls=self.capture(response)
        self.assertIn('unfinished saved requests: 1',result)
        self.assertIn('Shared Mathlib image: v4.36.0',result)
        self.assertIn('Running channel containers: 1',result)
        self.assertIn('200MiB / 2GiB',result)
        self.assertNotIn('secret-token-value',result)
        self.assertEqual(calls[-1][-1],'codex-v6-1-2')
        self.assertNotIn('unrelated',str(calls))

    def test_no_running_containers_never_queries_all(self):
        result,calls=self.capture(lambda args,env,**kw: '' if args[1]=='ps' else None)
        self.assertIn('Running channel containers: 0',result)
        self.assertFalse(any(c[1]=='stats' for c in calls))

    def test_missing_podman_stats_not_reported_as_zero(self):
        result,_=self.capture(lambda *args,**kwargs: None)
        self.assertIn('Running containers: unavailable',result)
        self.assertNotIn('Running channel containers: 0',result)
        self.assertIn('Shared Mathlib image: unavailable',result)
        self.assertIn('Shared LaTeX toolchain: unavailable',result)

    def test_latex_label_is_not_a_live_compilation_claim(self):
        def response(args, env, **kw):
            if args[1]=='info': return str(self.base)
            if args[1:3]==['image','inspect']:
                return '1' if 'io.codex.discord.latex' in args[4] else 'v4.36.0'
            if args[1]=='ps': return ''
            self.fail(f'unexpected call: {args}')
        result,_=self.capture(response)
        self.assertIn('Shared LaTeX toolchain: installed (image label, not a live PDF check)',result)

    def test_disk_includes_revoked_channels_and_reports_missing_sizes(self):
        def response(args,env,**kw):
            if args[1]=='info': return str(self.base)
            if args[1:3]==['image','inspect']: return 'v4.36.0'
            if args[1]=='ps': return ''
            if args[1:3]==['volume','ls']:
                return 'codex-v6-1-2-state\ncodex-v6-1-2-work\ncodex-v6-2-3-work\nother-volume'
            if args[1:3]==['volume','inspect']:
                if args[-1]=='codex-v6-1-2-state': return None
                return '/fake/'+args[-1]
            if args[0]=='du': return '1048576\t'+args[-1]
            self.fail(f'unexpected call: {args}')
        result,calls=self.capture(response,disk=True)
        self.assertIn('https://discord.com/channels/1/2 (enrolled)  work: 1.0 MiB; state: unavailable',result)
        self.assertIn('https://discord.com/channels/2/3 (not enrolled)',result)
        self.assertNotIn('other-volume',str(calls))
        self.assertNotIn('/fake/',result)

    def test_volume_inspection_validates_names_and_paths(self):
        with patch.object(resources,'run') as run:
            self.assertIsNone(resources.volume_size('../../private',{}))
            run.assert_not_called()
            run.return_value='relative/path'
            self.assertIsNone(resources.volume_size('codex-v6-1-2-work',{}))
            run.assert_called_once()

    def test_failed_subprocess_does_not_emit_private_stderr(self):
        with patch.object(resources.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','secret-token-value')):
            self.assertIsNone(resources.run(['podman','ps'],{}))
        with patch.object(resources.subprocess,'run',side_effect=subprocess.TimeoutExpired([],15)):
            self.assertIsNone(resources.run(['podman','ps'],{}))

    def test_cli_delegates_to_read_only_report(self):
        with patch.object(manage,'BASE',self.base), patch.object(manage,'report') as report:
            manage.main(['resources','--disk'])
            report.assert_called_once_with(self.base,manage.ENV,disk=True)
        self.assertFalse((self.base/'.manage.lock').exists())


if __name__ == '__main__':
    unittest.main()
