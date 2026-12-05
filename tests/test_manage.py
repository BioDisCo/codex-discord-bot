"""Channel administration and hot-policy regression tests; no live credentials."""
import asyncio
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, AsyncMock

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import access
import manage


class Access(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name); access.change(self.base,'init')
    def test_exact_channel_and_server(self):
        access.change(self.base,'add',(1,2)); access.change(self.base,'invokers','all')
        self.assertTrue(access.permitted((1,2),123,999,self.base))
        self.assertFalse(access.permitted((3,2),123,999,self.base))
        self.assertFalse(access.permitted((1,3),123,999,self.base))
    def test_live_revocation(self):
        access.change(self.base,'add',(1,2)); self.assertTrue(access.permitted((1,2),999,999,self.base))
        access.change(self.base,'remove',(1,2)); self.assertFalse(access.permitted((1,2),999,999,self.base))
    def test_invoker_switch(self):
        access.change(self.base,'add',(1,2)); self.assertTrue(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'invokers','owner'); self.assertFalse(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'invokers','all'); self.assertTrue(access.permitted((1,2),123,999,self.base))
    def test_default_and_explicit_policy_preservation(self):
        self.assertEqual(access.load(self.base),('all',frozenset()))
        self.assertFalse(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'add',(1,2))
        self.assertTrue(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'invokers','owner')
        access.change(self.base,'init')
        self.assertEqual(access.load(self.base),('owner',frozenset({(1,2)})))
        self.assertFalse(access.permitted((1,2),123,999,self.base))
    def test_invalid_fails_closed(self):
        access.change(self.base,'add',(1,2)); (self.base/'channels.json').write_text('broken')
        self.assertFalse(access.permitted((1,2),999,999,self.base))
        (self.base/'channels.json').unlink(); self.assertFalse(access.permitted((1,2),999,999,self.base))
    def test_url_validation(self):
        self.assertEqual(access.parse_url('https://discord.com/channels/1/2/3'),(1,2))
        for u in ('https://discord.com/channels/@me/1','https://example.com/channels/1/2','https://discord.com/channels/1/0','https://discord.com/channels/1/../../2'):
            with self.assertRaises(ValueError): access.parse_url(u)
    def test_repeated_add_is_idempotent(self):
        access.change(self.base,'add',(1,2)); access.change(self.base,'add',(1,2))
        self.assertEqual(access.load(self.base),('all',frozenset({(1,2)})))


class Enrollment(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name); access.change(self.base,'init')
        p=patch.object(manage,'BASE',self.base); p.start(); self.addCleanup(p.stop)
    def test_verified_add_no_restart_or_login(self):
        with patch.object(manage,'is_verified',return_value=True), patch.object(manage,'run_channel') as run, patch.object(manage,'verify',new_callable=AsyncMock) as verify:
            manage.add_channel((1,2)); run.assert_not_called(); verify.assert_not_awaited()
        self.assertIn((1,2),access.load(self.base)[1])
    def test_reuse_login_and_verify(self):
        status=subprocess.CompletedProcess([],0,'','Logged in using ChatGPT')
        with patch.object(manage,'is_verified',side_effect=[False,True]), patch.object(manage,'run_channel',return_value=status) as run, patch.object(manage,'verify',new_callable=AsyncMock) as verify:
            manage.add_channel((1,2)); run.assert_called_once_with('status',(1,2),capture=True); verify.assert_awaited_once_with((1,2))
        self.assertIn((1,2),access.load(self.base)[1])
    def test_new_login_and_verify(self):
        status=subprocess.CompletedProcess([],1,'Not logged in','')
        with patch.object(manage,'is_verified',side_effect=[False,True]), patch.object(manage,'run_channel',side_effect=[status,subprocess.CompletedProcess([],0,'','')]) as run, patch.object(manage,'verify',new_callable=AsyncMock) as verify, patch.object(manage.sys.stdin,'isatty',return_value=True), patch.object(manage,'verified_path',return_value=self.base/'marker'):
            manage.add_channel((1,2)); self.assertEqual(run.call_count,2); verify.assert_awaited_once_with((1,2))
        self.assertIn((1,2),access.load(self.base)[1])
    def test_failed_verification_never_authorizes(self):
        status=subprocess.CompletedProcess([],0,'Logged in using ChatGPT','')
        with patch.object(manage,'is_verified',return_value=False), patch.object(manage,'run_channel',return_value=status), patch.object(manage,'verify',new_callable=AsyncMock,side_effect=RuntimeError('test failed')):
            with self.assertRaises(RuntimeError): manage.add_channel((1,2))
        self.assertNotIn((1,2),access.load(self.base)[1])
    def test_missing_verification_marker_never_authorizes(self):
        status=subprocess.CompletedProcess([],0,'Logged in using ChatGPT','')
        with patch.object(manage,'is_verified',return_value=False), patch.object(manage,'run_channel',return_value=status), patch.object(manage,'verify',new_callable=AsyncMock):
            with self.assertRaises(RuntimeError): manage.add_channel((1,2))
        self.assertNotIn((1,2),access.load(self.base)[1])


class Routing(unittest.TestCase):
    def load_bot(self, environ=None):
        class Client:
            def __init__(self,**kw): pass
            def event(self,f): return f
        d=types.SimpleNamespace(Intents=types.SimpleNamespace(none=lambda:types.SimpleNamespace()),Client=Client,
            AllowedMentions=types.SimpleNamespace(none=lambda:None),HTTPException=Exception,
            Forbidden=type('Forbidden',(Exception,),{}),NotFound=type('NotFound',(Exception,),{}))
        math=types.SimpleNamespace(send_text=AsyncMock(),send_answer=AsyncMock())
        spec=importlib.util.spec_from_file_location('offline_bot',Path(__file__).resolve().parent.parent/'bridge'/'bot.py')
        b=importlib.util.module_from_spec(spec)
        env={'DISCORD_OWNER_ID':'999','DISCORD_BOT_TOKEN':'offline-test'}
        env.update(environ or {})
        with patch.dict(sys.modules,{'discord':d,'math_render':math,'offline_bot':b}), patch.dict(os.environ,env,clear=True), patch.object(access,'load',return_value=('all',frozenset({(1,2)}))):
            spec.loader.exec_module(b)
            effective=dict(os.environ)
        return b,effective

    def test_public_resource_limits_override_old_names(self):
        b,env=self.load_bot({'CODEX_DISCORD_MAX_ACTIVE':'3','CODEX_DISCORD_MAX_LIVE':'4',
            'CODEX_DISCORD_MEMORY':'8g','CODEX_DISCORD_CPUS':'4','CODEX_DISCORD_IDLE_SECONDS':'60',
            'V6_MAX_ACTIVE':'1','V6_MAX_LIVE':'2','V6_MEMORY':'2g','V6_CPUS':'2','V6_IDLE_SECONDS':'0'})
        self.assertEqual((b.MAX_ACTIVE,b.MAX_LIVE,b.IDLE),(3,4,60))
        self.assertEqual((env['V6_MEMORY'],env['V6_CPUS']),('8g','4'))

    def test_existing_resource_settings_still_work(self):
        b,env=self.load_bot({'V6_MAX_ACTIVE':'2','V6_MAX_LIVE':'4','V6_MEMORY':'6g','V6_CPUS':'3','V6_IDLE_SECONDS':'300'})
        self.assertEqual((b.MAX_ACTIVE,b.MAX_LIVE,b.IDLE),(2,4,300))
        self.assertEqual((env['V6_MEMORY'],env['V6_CPUS']),('6g','3'))

    def test_routing_reads_current_policy_without_reimport(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','all')
            b,_=self.load_bot()
            b.BASE=base
            m=types.SimpleNamespace(guild=types.SimpleNamespace(id=1),channel=types.SimpleNamespace(id=2),author=types.SimpleNamespace(id=123,bot=False),webhook_id=None)
            self.assertTrue(b.allowed(m)); m.channel.id=3; self.assertFalse(b.allowed(m)); m.channel.id=2
            access.change(base,'remove',(1,2)); self.assertFalse(b.allowed(m))
            access.change(base,'add',(1,2)); self.assertTrue(b.allowed(m))
            m.author.bot=True; self.assertFalse(b.allowed(m)); m.author.bot=False; m.webhook_id=42; self.assertFalse(b.allowed(m))


    def message(self, *, uid=123, channel=2, content='<@777> test', mentions=True):
        return types.SimpleNamespace(id=345,guild=types.SimpleNamespace(id=1),
            channel=types.SimpleNamespace(id=channel),
            author=types.SimpleNamespace(id=uid,bot=False), webhook_id=None,
            content=content, mentions=[types.SimpleNamespace(id=777,display_name='Codex')] if mentions else [],
            raw_mentions=[777] if '<@777>' in content else [])

    def test_nonowner_mention_with_member_object(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','all')
            b,_=self.load_bot(); b.BASE=base; b.client.user=types.SimpleNamespace(id=777)
            b.run_job=AsyncMock(); b.is_verified=lambda k: True
            m=self.message()
            self.assertNotEqual(b.client.user,m.mentions[0])
            async def check():
                await b.on_message(m)
                await b.active[(1,2)].task
            asyncio.run(check())
            b.run_job.assert_awaited_once()
            self.assertEqual(b.run_job.await_args.args[1].owner,123)

    def test_legacy_research_alias_and_mention_have_same_job_path(self):
        for content,mentions in (('<@777> Investigate the conjecture',True),('!research Investigate the conjecture',False)):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as temp:
                base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2))
                b,_=self.load_bot(); b.BASE=base; b.client.user=types.SimpleNamespace(id=777)
                b.run_job=AsyncMock(); b.is_verified=lambda k: True
                async def check():
                    m=self.message(content=content,mentions=mentions)
                    await b.on_message(m)
                    j=b.active[(1,2)]
                    self.assertFalse(j.record['research'])
                    await j.task
                    b.run_job.assert_awaited_once_with(m,j)
                asyncio.run(check())

    def test_nonowner_rejected_in_owner_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','owner')
            b,_=self.load_bot(); b.BASE=base; b.client.user=types.SimpleNamespace(id=777)
            b.run_job=AsyncMock(); b.is_verified=lambda k: True
            with self.assertLogs(level='INFO') as logs:
                asyncio.run(b.on_message(self.message()))
            self.assertIn('authorized=False',' '.join(logs.output))
            b.run_job.assert_not_awaited()

    def test_nonowner_settings_and_plain_text(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','all')
            b,_=self.load_bot(); b.BASE=base; b.client.user=types.SimpleNamespace(id=777)
            b.is_verified=lambda k: True; b.read_state=lambda k: {'model':'sol','effort':'medium','math':True}
            b.run_job=AsyncMock(); b.send_text=AsyncMock()
            asyncio.run(b.on_message(self.message(content='!settings',mentions=False)))
            b.send_text.assert_awaited_once()
            self.assertIn('verified: True',b.send_text.await_args.args[1])
            with patch.object(b.logging,'info') as log:
                asyncio.run(b.on_message(self.message(content='@Codex test',mentions=False)))
                log.assert_not_called()
            b.run_job.assert_not_awaited()

    def test_unauthorized_channel_stays_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','all')
            b,_=self.load_bot(); b.BASE=base; b.client.user=types.SimpleNamespace(id=777)
            b.run_job=AsyncMock(); b.is_verified=lambda k: True
            with self.assertLogs(level='INFO') as logs:
                asyncio.run(b.on_message(self.message(channel=3)))
            self.assertIn('allowed_channel=False',' '.join(logs.output))
            b.run_job.assert_not_awaited()


if __name__=='__main__': unittest.main()
