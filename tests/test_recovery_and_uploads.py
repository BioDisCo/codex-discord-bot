"""Offline recovery, crash and attachment tests; no account or CDN access."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

import access
import appserver
import attachment_import as uploads
from recovery import Journal, RETRY_DELAYS, new
from test_appserver import FAKE
import test_manage


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.k = (1, 2)
        self.journal = Journal(self.base)

    def test_persistent_reservation_and_private_permissions(self):
        record = new(100, 123, True)
        self.assertTrue(self.journal.create(self.k, record))
        self.assertFalse(self.journal.create(self.k, new(101, 124)))
        record['prompt'] = 'saved prompt'
        record['recoveries'] = 1
        self.assertTrue(self.journal.update(self.k, record))
        self.assertEqual(Journal(self.base).read(self.k), record)
        self.assertEqual(list(self.journal.keys()), [self.k])
        self.assertEqual(self.journal.path(self.k).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.journal.root.stat().st_mode & 0o777, 0o700)

    def test_cancelled_turn_cannot_be_resurrected(self):
        record = new(100, 123)
        self.journal.create(self.k, record)
        self.assertTrue(self.journal.remove(self.k, 100))
        self.assertFalse(self.journal.update(self.k, record))
        self.assertTrue(self.journal.create(self.k, new(101, 123)))
        self.assertFalse(self.journal.remove(self.k, 100))
        self.assertFalse(self.journal.update(self.k, record))
        self.assertEqual(self.journal.read(self.k)['message'], 101)

    def test_separate_channels_and_servers(self):
        for k, msg in [((1,2),100), ((1,3),101), ((2,2),102)]:
            self.journal.create(k, new(msg, 123))
        self.journal.remove((1,2))
        self.assertEqual(self.journal.read((1,3))['message'], 101)
        self.assertEqual(self.journal.read((2,2))['message'], 102)
        self.assertEqual(set(self.journal.keys()), {(1,3),(2,2)})

    def test_invalid_record_rejected(self):
        record = new(100, 123)
        record['recoveries'] = len(RETRY_DELAYS) + 1
        with self.assertRaises(ValueError):
            self.journal.create(self.k, record)
        self.assertIsNone(self.journal.read(self.k))

    def test_bad_filenames_not_enumerated(self):
        self.journal.create(self.k, new(100, 123))
        (self.journal.root/'0-1.json').write_text('{}')
        (self.journal.root/'oops.json').write_text('{}')
        self.assertEqual(list(self.journal.keys()), [self.k])


class CrashTransport(unittest.IsolatedAsyncioTestCase):
    async def test_real_child_process_death(self):
        # A real child accepts a turn then is killed; the existing verified
        # app-server client must report a disconnect instead of hanging.
        code = FAKE.replace("send({'id':i,'result':{'turn':{'id':turn}}})",
                            "send({'id':i,'result':{'turn':{'id':turn}}}); __import__('os').kill(__import__('os').getpid(), 9)")
        s = appserver.AppServer((1,2), runner=[sys.executable,'-u','-c',code])
        try:
            await s.open()
            await s.load_thread()
            with self.assertRaises(appserver.RpcError):
                await asyncio.wait_for(s.run('test','sol','medium',AsyncMock()), 3)
            await s.proc.wait()
            self.assertEqual(s.proc.returncode, -signal.SIGKILL)
        finally:
            await s.close()


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        access.change(self.base,'init')
        access.change(self.base,'add',(1,2))
        self.b, _ = test_manage.Routing().load_bot()
        self.b.BASE = self.base
        self.b.is_verified = lambda k: True
        self.b.RETRY_DELAYS = (0,0,0,0,0)
        self.b.clear_stale = AsyncMock()
        self.b.retire = AsyncMock()
        self.b.send_text = AsyncMock()
        self.k = (1,2)
        self.m = test_manage.Routing().message()
        self.m.id = 345
        self.record = new(self.m.id,self.m.author.id, True)
        self.b.journal().create(self.k,self.record)
        self.channel = self.m.channel
        self.channel.guild = self.m.guild
        self.channel.guild.fetch_member = AsyncMock(return_value=self.m.author)
        self.channel.fetch_message = AsyncMock(return_value=self.m)
        self.channel.permissions_for = lambda _: types.SimpleNamespace(view_channel=True,manage_threads=False)
        self.b.client.fetch_channel = AsyncMock(return_value=self.channel)
        self.j = self.b.Job(self.record['owner'], record=self.record)

    async def test_process_crash_retried_in_same_channel(self):
        invocations = []
        async def run(m,j,**kwargs):
            invocations.append((m.id, kwargs.get('recovering',False)))
            if len(invocations)==1:
                raise appserver.RpcError('disconnected')
            self.assertEqual(self.b.journal().read(self.k)['recoveries'],1)
            self.b.journal().remove(self.k,j.record['message'])
        self.b.run_job = run
        await self.b.run_reliably(self.k,self.j,self.m)
        self.assertEqual(invocations,[(345,False),(345,True)])
        self.b.retire.assert_awaited_once_with(self.k)
        self.b.clear_stale.assert_awaited_once_with(self.k)
        self.assertIsNone(self.b.journal().read(self.k))

    async def test_budget_persists_across_restart(self):
        self.record['recoveries']=4
        self.b.journal().update(self.k,self.record)
        self.b.run_job=AsyncMock(side_effect=appserver.RpcError('crash'))
        self.b.restore_jobs()
        await self.b.active[self.k].task
        self.b.run_job.assert_awaited_once()
        self.assertEqual(self.b.journal().read(self.k)['recoveries'],5)
        await asyncio.sleep(0)
        self.b.restore_jobs()
        self.assertNotIn(self.k,self.b.active)
        self.b.run_job.assert_awaited_once()

    async def test_cancel_during_backoff(self):
        self.b.RETRY_DELAYS=(3600,)*5
        self.b.run_job=AsyncMock(side_effect=appserver.RpcError('crash'))
        j=self.b.schedule(self.k,self.record,self.m)
        for _ in range(10):
            await asyncio.sleep(0)
            if j.phase.startswith('retrying'): break
        self.assertTrue(j.phase.startswith('retrying'))
        self.b.client.user=types.SimpleNamespace(id=777)
        await self.b.on_message(test_manage.Routing().message(content='!stop',mentions=False))
        with self.assertRaises(asyncio.CancelledError): await j.task
        self.assertIsNone(self.b.journal().read(self.k))
        self.b.restore_jobs()
        self.assertNotIn(self.k,self.b.active)
        self.b.run_job.assert_awaited_once()

    async def test_revocation_prevents_recovery(self):
        access.change(self.base,'remove',self.k)
        self.b.run_job=AsyncMock()
        self.b.restore_jobs()
        self.assertNotIn(self.k,self.b.active)
        self.assertIsNone(self.b.journal().read(self.k))
        self.b.run_job.assert_not_awaited()

    async def test_wrong_channel_returned_never_replayed(self):
        self.b.client.fetch_channel.return_value=types.SimpleNamespace(id=9,guild=self.m.guild)
        self.b.run_job=AsyncMock()
        await self.b.run_reliably(self.k,self.j,recovering=True)
        self.b.run_job.assert_not_awaited()
        self.assertIsNone(self.b.journal().read(self.k))

    async def test_requester_lost_discord_permission(self):
        self.channel.permissions_for=lambda _: types.SimpleNamespace(view_channel=False)
        self.b.run_job=AsyncMock()
        await self.b.run_reliably(self.k,self.j,recovering=True)
        self.b.run_job.assert_not_awaited()
        self.assertIsNone(self.b.journal().read(self.k))

    async def test_unverified_workspace_never_replayed(self):
        self.b.is_verified=lambda _: False
        self.b.run_job=AsyncMock()
        self.b.restore_jobs()
        self.assertNotIn(self.k,self.b.active)
        self.assertIsNotNone(self.b.journal().read(self.k))
        self.b.run_job.assert_not_awaited()

    async def test_maintenance_preserves_retry_during_reauth_but_honors_revocation(self):
        self.b.active[self.k] = self.j
        self.b.is_verified = lambda _: False
        for revoked in (False, True):
            if revoked:
                access.change(self.base, 'remove', self.k)
            self.j.task = asyncio.create_task(asyncio.Event().wait())
            with patch.object(asyncio, 'sleep', side_effect=[None, asyncio.CancelledError]):
                with self.assertRaises(asyncio.CancelledError):
                    await self.b.maintenance()
            with self.assertRaises(asyncio.CancelledError):
                await self.j.task
            self.assertEqual(self.b.journal().read(self.k), None if revoked else self.record)

    async def test_explicit_resume_resets_budget(self):
        self.record['recoveries']=5
        self.b.journal().update(self.k,self.record)
        self.b.run_job=AsyncMock()
        self.b.client.user=types.SimpleNamespace(id=777)
        await self.b.on_message(test_manage.Routing().message(content='!resume',mentions=False))
        j=self.b.active[self.k]
        self.assertEqual(j.record['recoveries'],0)
        await j.task
        self.assertEqual(self.b.journal().read(self.k)['recoveries'],1)

    async def test_recovery_reuses_saved_prompt_and_thread(self):
        self.record['prompt']='Original request and /workspace/uploads/paper.pdf'
        self.record['steer']={'message':346,'owner':123,'prompt':'Check lemma 3'}
        self.b.journal().update(self.k,self.record)
        meta={'thread':'existing-thread','last_message':345,'model':'sol','effort':'medium','math':True}
        self.b.read_state=lambda _: dict(meta)
        self.b.checkpoint_meta=lambda k,m: None
        self.b.prompt_for=AsyncMock()
        server=types.SimpleNamespace(thread='existing-thread')
        async def native(text,model,effort,event,accepted):
            self.assertIn(self.record['prompt'],text)
            self.assertIn('Check lemma 3',text)
            self.assertIn('Continue the interrupted request',text)
            self.assertTrue(text.startswith(self.b.TOOLCHAIN_HINT))
            self.assertIn('/usr/local/bin/lean --version',text)
            await accepted()
            return 'completed'
        server.run=AsyncMock(side_effect=native)
        self.b.acquire=AsyncMock(return_value=server)
        await self.b.run_job(self.m,self.j,recovering=True)
        self.b.acquire.assert_awaited_once_with(self.k,meta)
        self.b.prompt_for.assert_not_awaited()
        self.assertIsNone(self.b.journal().read(self.k))

    async def test_normal_mention_recovers_without_research_flag(self):
        self.record['research']=False
        self.b.journal().update(self.k,self.record)
        self.b.run_job=AsyncMock()
        await self.b.run_reliably(self.k,self.j,recovering=True)
        self.b.run_job.assert_awaited_once_with(self.m,self.j,recovering=True)

    async def test_failed_native_turn_keeps_journal(self):
        meta={'thread':'existing-thread','last_message':345,'model':'sol','effort':'medium','math':True}
        self.b.read_state=lambda _: dict(meta)
        self.b.checkpoint_meta=lambda k,m: None
        self.b.prompt_for=AsyncMock(return_value='request')
        self.b.acquire=AsyncMock(return_value=types.SimpleNamespace(thread='existing-thread',run=AsyncMock(return_value='failed')))
        with self.assertRaises(appserver.RpcError): await self.b.run_job(self.m,self.j)
        self.assertEqual(self.b.journal().read(self.k)['prompt'],'request')
        native=self.b.acquire.return_value.run
        self.assertTrue(native.await_args.args[0].startswith(self.b.TOOLCHAIN_HINT))


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.k=(1,2)
        self.url='https://cdn.discordapp.com/attachments/2/50/paper.pdf?ex=example&hm=signed'
        self.a=types.SimpleNamespace(id=50,filename='paper.pdf',url=self.url,size=3)
        self.m=test_manage.Routing().message()
        self.m.attachments=[self.a]
        self.download=AsyncMock(return_value=b'PDF')
        self.stack=[patch.object(uploads,'download',self.download),patch.object(uploads,'workspace_root',return_value=str(self.root))]
        for p in self.stack:
            p.start(); self.addCleanup(p.stop)

    async def test_download_saved_only_in_own_workspace(self):
        rows=await uploads.Importer(self.k,lambda:True).message(self.m)
        self.assertEqual(rows,[{'name':'paper.pdf','path':'/workspace/uploads/345/50-paper.pdf','bytes':3}])
        self.assertEqual((self.root/'uploads/345/50-paper.pdf').read_bytes(),b'PDF')
        self.assertNotIn('signed',json.dumps(rows))

    async def test_reject_cross_channel_and_webhook(self):
        self.m.channel.id=3
        importer=uploads.Importer(self.k,lambda:True)
        self.assertEqual(await importer.message(self.m),[])
        self.m.channel.id=2; self.m.webhook_id=99
        self.assertEqual(await importer.message(self.m),[])
        self.download.assert_not_awaited()

    async def test_reject_untrusted_urls(self):
        for url in ('http://cdn.discordapp.com/attachments/2/50/x',
                    'https://example.com/attachments/2/50/x',
                    'https://cdn.discordapp.com@127.0.0.1/attachments/2/50/x',
                    'https://cdn.discordapp.com/attachments/3/50/x',
                    'https://cdn.discordapp.com/attachments/2/51/x',
                    'https://cdn.discordapp.com:444/attachments/2/50/x'):
            self.a.url=url
            self.assertIn('error',(await uploads.Importer(self.k,lambda:True).message(self.m))[0])
        self.download.assert_not_awaited()

    async def test_size_limits(self):
        self.a.size=uploads.MAX_FILE+1
        self.assertIn('error',(await uploads.Importer(self.k,lambda:True).message(self.m))[0])
        self.download.assert_not_awaited()

    async def test_cancel_before_write(self):
        checks=iter([True,False])
        with self.assertRaises(asyncio.CancelledError):
            await uploads.Importer(self.k,lambda:next(checks)).message(self.m)
        self.assertEqual(list(self.root.iterdir()),[])

    async def test_symlink_directory_rejected(self):
        target=self.root/'target'; target.mkdir()
        (self.root/'uploads').symlink_to(target,target_is_directory=True)
        rows=await uploads.Importer(self.k,lambda:True).message(self.m)
        self.assertIn('error',rows[0]); self.assertEqual(list(target.iterdir()),[])

    async def test_sanitized_filename_and_no_overwrite(self):
        path=uploads.store(self.root,345,50,'../../evil.txt',b'first')
        other=uploads.store(self.root,345,50,'../../evil.txt',b'second')
        self.assertNotEqual(path,other)
        self.assertEqual((self.root/path.removeprefix('/workspace/')).read_bytes(),b'first')
        self.assertEqual((self.root/other.removeprefix('/workspace/')).read_bytes(),b'second')
        self.assertNotIn('/../',path)

    async def test_file_symlink_not_overwritten(self):
        folder=self.root/'uploads/345'; folder.mkdir(parents=True)
        secret=self.root/'other'; secret.write_bytes(b'unchanged')
        (folder/'50-paper.pdf').symlink_to(secret)
        rows=await uploads.Importer(self.k,lambda:True).message(self.m)
        self.assertNotEqual(rows[0]['path'],'/workspace/uploads/345/50-paper.pdf')
        self.assertEqual(secret.read_bytes(),b'unchanged')

    async def test_mentions_and_legacy_alias_use_same_adaptive_prompt(self):
        b,_=test_manage.Routing().load_bot()
        b.can_use=lambda *a:True; b.is_verified=lambda _:True
        b.client.user=types.SimpleNamespace(id=777)
        intros=[]
        for content in ('<@777> What is 2+2?', '<@777> Investigate the conjecture', '!research Investigate the conjecture'):
            m=test_manage.Routing().message(content=content)
            m.author.display_name='Reader'; m.attachments=[]
            async def history(**kwargs):
                if False: yield None
            m.channel.history=history
            text=await b.prompt_for(m,{'last_message':0})
            intro,rows=text.split('\n',1)
            intros.append(intro)
            self.assertEqual(json.loads(rows)[-1]['text'],content)
        self.assertEqual(intros[0],intros[1])
        self.assertEqual(intros[1],intros[2])
        self.assertIn('Answer simple questions directly',intros[0])
        self.assertIn('post meaningful interim findings while continuing the work',intros[0])

    async def test_prompt_includes_earlier_referenced_upload(self):
        b,_=test_manage.Routing().load_bot(); b.can_use=lambda *a:True; b.is_verified=lambda _:True
        b.client.user=types.SimpleNamespace(id=777)
        earlier=self.m; earlier.id=100
        earlier.content='paper attached'; earlier.author.display_name='Reader'
        m=test_manage.Routing().message(); m.id=345; m.author.display_name='Reader'; m.attachments=[]
        m.reference=types.SimpleNamespace(message_id=100,channel_id=2,guild_id=1)
        m.channel.fetch_message=AsyncMock(return_value=earlier)
        async def history(**kwargs):
            if False: yield None
        m.channel.history=history
        text=await b.prompt_for(m,{'last_message':200})
        self.assertIn('/workspace/uploads/100/50-paper.pdf',text)
        self.assertIn('[Referenced message]',text)
        self.assertNotIn('hm=signed',text)


if __name__=='__main__': unittest.main()
