"""Verification must be based on actual tool output, not model prose."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
import channelctl


class LeanVerification(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.marker = Path(d.name) / 'verified.json'
        self.marker.write_text('old marker')
        self.server = AsyncMock()
        self.tool_events = []
        self.status = 'completed'
        async def run(prompt, model, effort, event):
            self.assertIn('/usr/local/bin/codex-discord-lean-probe', prompt)
            for k, v in self.tool_events:
                await event(k, v)
            return self.status
        self.server.run.side_effect = run
        for obj, attr, kw in [(channelctl, 'verified_path', {'return_value': self.marker}),
                              (channelctl, 'AppServer', {'return_value': self.server}),
                              (channelctl.subprocess, 'run', {'return_value': subprocess.CompletedProcess([],0,'AUTH_PRESENT\nPASS: private procfs\nPASS: protected state and environment inaccessible\nSANDBOX_PASS\n','')}),
                              (channelctl, 'fingerprint', {'return_value': 'test-fingerprint'})]:
            p = patch.object(obj, attr, **kw)
            p.start(); self.addCleanup(p.stop)
    async def test_real_probe_and_search_sufficient_without_echo(self):
        self.tool_events = [('tool', ('commandExecution','completed',0,True)), ('tool', ('webSearch',None,None,False)), ('message','Done.')]
        await channelctl.verify((1,2))
        self.assertIn('test-fingerprint',self.marker.read_text())
        self.server.close.assert_awaited_once()
    async def test_cleanup_failure_does_not_activate_channel(self):
        self.tool_events = [('tool', ('commandExecution','completed',0,True)), ('tool', ('webSearch',None,None,False))]
        self.server.close.side_effect = OSError('cleanup failed')
        with self.assertRaises(OSError):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())
    async def test_model_claim_cannot_replace_probe(self):
        self.tool_events = [('tool', ('commandExecution','completed',0,False)), ('tool', ('webSearch',None,None,False)), ('message','V6_NATIVE_SHELL_PASS')]
        with self.assertRaisesRegex(RuntimeError,'shell probe=False'):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())
    async def test_nonzero_exit_cannot_pass(self):
        self.tool_events = [('tool', ('commandExecution','failed',1,True)), ('tool', ('webSearch',None,None,False))]
        with self.assertRaisesRegex(RuntimeError,'shell probe=False'):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())
    async def test_native_search_required(self):
        self.tool_events = [('tool', ('commandExecution','completed',0,True))]
        with self.assertRaisesRegex(RuntimeError,'web search=False'):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())
    async def test_failed_turn_cannot_pass(self):
        self.tool_events = [('tool', ('commandExecution','completed',0,True)), ('tool', ('webSearch',None,None,False))]
        self.status = 'failed'
        with self.assertRaisesRegex(RuntimeError,'turn=failed'):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())

    async def test_old_sandbox_probe_cannot_activate_new_runtime(self):
        channelctl.subprocess.run.return_value = subprocess.CompletedProcess([],0,'AUTH_PRESENT\nSANDBOX_PASS\n','')
        with self.assertRaisesRegex(RuntimeError,'Direct sandbox/authentication checks failed'):
            await channelctl.verify((1,2))
        self.assertFalse(self.marker.exists())
        self.server.open.assert_not_awaited()
