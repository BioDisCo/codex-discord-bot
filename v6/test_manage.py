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
        access.change(self.base,'add',(1,2)); self.assertFalse(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'invokers','all'); self.assertTrue(access.permitted((1,2),123,999,self.base))
        access.change(self.base,'invokers','owner'); self.assertFalse(access.permitted((1,2),123,999,self.base))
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
        self.assertEqual(access.load(self.base),('owner',frozenset({(1,2)})))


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
    def test_archive_legacy_only(self):
        for name in ('bot.py','run-codex','bot.env','channels.json.keep','unrelated.lean'):
            (self.base/name).write_text('placeholder')
        (self.base/'v6').mkdir(); manage.archive_legacy()
        backups=list(self.base.glob('legacy-*')); self.assertEqual(len(backups),1)
        self.assertTrue((backups[0]/'bot.py').is_file()); self.assertTrue((backups[0]/'run-codex').is_file())
        for name in ('bot.env','channels.json','channels.json.keep','unrelated.lean','v6'):
            self.assertTrue((self.base/name).exists())


class Routing(unittest.TestCase):
    def test_routing_reads_current_policy_without_reimport(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp); access.change(base,'init'); access.change(base,'add',(1,2)); access.change(base,'invokers','all')
            class Client:
                def __init__(self,**kw): pass
                def event(self,f): return f
            d=types.SimpleNamespace(Intents=types.SimpleNamespace(none=lambda:types.SimpleNamespace()),Client=Client,
                AllowedMentions=types.SimpleNamespace(none=lambda:None),HTTPException=Exception)
            math=types.SimpleNamespace(send_text=AsyncMock(),send_answer=AsyncMock())
            spec=importlib.util.spec_from_file_location('offline_bot',Path(__file__).with_name('bot.py'))
            b=importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules,{'discord':d,'math_render':math,'offline_bot':b}), patch.dict(os.environ,{'DISCORD_OWNER_ID':'999','DISCORD_BOT_TOKEN':'offline-test'}), patch.object(access,'load',return_value=('all',frozenset({(1,2)}))):
                spec.loader.exec_module(b)
            b.BASE=base
            m=types.SimpleNamespace(guild=types.SimpleNamespace(id=1),channel=types.SimpleNamespace(id=2),author=types.SimpleNamespace(id=123,bot=False),webhook_id=None)
            self.assertTrue(b.allowed(m)); m.channel.id=3; self.assertFalse(b.allowed(m)); m.channel.id=2
            access.change(base,'remove',(1,2)); self.assertFalse(b.allowed(m))
            access.change(base,'add',(1,2)); self.assertTrue(b.allowed(m))
            m.author.bot=True; self.assertFalse(b.allowed(m)); m.author.bot=False; m.webhook_id=42; self.assertFalse(b.allowed(m))


if __name__=='__main__': unittest.main()
