"""Offline regression tests for safe per-channel file export."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, AsyncMock

import artifact_export as a


class Paths(unittest.TestCase):
    def test_absolute(self):
        self.assertEqual(a.parse_path('/workspace/plots/sine.png'), ('plots','sine.png'))
    def test_relative(self):
        self.assertEqual(a.parse_path('sine.png',relative=True),('sine.png',))
        with self.assertRaises(a.ExportError): a.parse_path('sine.png')
    def test_encoded_and_sandbox(self):
        self.assertEqual(a.parse_path('sandbox:/workspace/plot%20%281%29.png'),('plot (1).png',))
    def test_no_outside_paths(self):
        for path in ('/state/auth.json','/etc/passwd','/workspace/../state/auth.json','/workspace/x/../../etc/passwd','/workspace/%2e%2e/etc/passwd','/workspace//etc/passwd','/workspace/x\\y','/workspace/file%00.png','/workspace/.git/config','/workspace/.env','/workspace/keys/private.key','/workspace/auth.json'):
            with self.subTest(path=path), self.assertRaises(a.ExportError): a.parse_path(path,relative=True)
    def test_parse_links_preserve_order(self):
        source='First.\n![Plot](/workspace/sine.png)\n[Download](/workspace/sine.png)\n[Web](https://example.com)\nLast.'
        parts=list(a.artifact_parts(source))
        self.assertEqual(parts,[('text','First.\n'),('artifact',('/workspace/sine.png','Plot')),('text','\n'),('artifact',('/workspace/sine.png','Download')),('text','\n[Web](https://example.com)\nLast.')])
    def test_angle_path_title(self):
        self.assertEqual(list(a.artifact_parts('[Plot](</workspace/a b.png> "title")')),[('artifact',('/workspace/a b.png','Plot'))])
    def test_escaped_link_delimiters(self):
        self.assertEqual(list(a.artifact_parts(r"![Sine]\(/workspace/sine.png)")), [('artifact',('/workspace/sine.png','Sine'))])
    def test_ignore_code_and_external_links(self):
        text='`[file](/workspace/x)`\n```md\n[x](/workspace/y)\n```\n[web](https://example.com/workspace/file.png)'
        self.assertEqual(list(a.artifact_parts(text)),[('text',text)])
    def test_safe_filename(self):
        self.assertEqual(a.safe_filename(('plots','sine (1).png')),'sine__1_.png')


class Files(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.base=Path(self.t.name); self.root=self.base/'workspace'; self.root.mkdir()
        (self.root/'plots').mkdir(); (self.root/'plots'/'sine.png').write_bytes(b'png')
        self.secret=self.base/'auth.json'; self.secret.write_bytes(b'not for export')
    def test_read(self):
        self.assertEqual(a.read_regular(self.root,('plots','sine.png')),b'png')
    def test_missing(self):
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('missing.png',))
    def test_symlink(self):
        (self.root/'leak.png').symlink_to(self.secret)
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('leak.png',))
    def test_symlink_inside_also_blocked(self):
        (self.root/'alias.png').symlink_to(self.root/'plots'/'sine.png')
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('alias.png',))
    def test_symlink_ancestor(self):
        (self.root/'leak').symlink_to(self.base,target_is_directory=True)
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('leak','auth.json'))
    def test_traversal(self):
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('..','auth.json'))
    def test_fifo(self):
        os.mkfifo(self.root/'fifo')
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('fifo',))
    def test_directory(self):
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('plots',))
    def test_size_cap(self):
        with self.assertRaises(a.ExportError): a.read_regular(self.root,('plots','sine.png'),limit=2)
    def test_empty_file(self):
        (self.root/'empty.txt').touch()
        self.assertEqual(a.read_regular(self.root,('empty.txt',)),b'')
    def test_mountpoint_uses_current_channel_only(self):
        fake=types.SimpleNamespace(ENV={'HOME':'/home/codex'},HERE=self.root,keyname=lambda k:'-'.join(map(str,k)))
        with patch.dict(sys.modules,{'appserver':fake}), patch.object(a.subprocess,'run',return_value=subprocess.CompletedProcess([],0,str(self.root)+'\n','')) as run:
            self.assertEqual(a.workspace_root((123,456)),str(self.root))
            args, kwargs=run.call_args
            self.assertEqual(args[0],['podman','volume','inspect','--format','{{.Mountpoint}}','codex-v6-123-456-work'])
            self.assertEqual(kwargs['env'],{'HOME':'/home/codex'})


class Publish(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name); (self.root/'sine.png').write_bytes(b'plot')
        self.events=[]; self.dest=object(); self.key=(123,456)
        self.p=patch.object(a,'workspace_root',return_value=str(self.root)); self.lookup=self.p.start(); self.addCleanup(self.p.stop)
        self.q=patch.object(a,'upload',side_effect=self.upload); self.mock_upload=self.q.start(); self.addCleanup(self.q.stop)
    async def upload(self,destination,filename,data,label):
        self.assertIs(destination,self.dest); self.events.append(('file',filename,data,label))
    async def answer(self,destination,text,math):
        self.assertIs(destination,self.dest); self.events.append(('answer',text,math))
    async def text(self,destination,text):
        self.assertIs(destination,self.dest); self.events.append(('text',text))
    async def send(self,text):
        await a.send_with_artifacts(self.dest,text,True,self.key,send_answer=self.answer,send_text=self.text)
    async def test_plot_upload_once_in_place(self):
        await self.send('Here is the plot.\n![Sine](/workspace/sine.png)\n[Download](/workspace/sine.png)\nNext paragraph.')
        self.assertEqual(self.events,[('answer','Here is the plot.',True),('file','sine.png',b'plot','Sine'),('answer','Next paragraph.',True)])
        self.lookup.assert_called_once_with(self.key)
    async def test_external_link_unchanged(self):
        await self.send('See [paper](https://example.com/paper.pdf)')
        self.assertEqual(self.events,[('answer','See [paper](https://example.com/paper.pdf)',True)])
        self.lookup.assert_not_called()
    async def test_invalid_no_read(self):
        await self.send('[leak](/workspace/../state/auth.json)')
        self.assertIn('Attachment not sent',self.events[0][1]); self.lookup.assert_not_called(); self.mock_upload.assert_not_called()
    async def test_missing_explains_failure(self):
        await self.send('Plot: [file](/workspace/missing.png)')
        self.assertIn('Could not attach',self.events[-1][1]); self.mock_upload.assert_not_called()
    async def test_explicit_retrieval(self):
        await a.send_requested_file(self.dest,self.key,'sine.png',send_text=self.text)
        self.assertEqual(self.events,[('file','sine.png',b'plot','')])
    async def test_explicit_other_workspace_blocked(self):
        await a.send_requested_file(self.dest,self.key,'../other/sine.png',send_text=self.text)
        self.assertIn('Attachment not sent',self.events[0][1]); self.lookup.assert_not_called()
    async def test_file_count_cap(self):
        for i in range(7): (self.root/f'{i}.txt').write_bytes(b'x')
        await self.send('\n'.join(f'[file](/workspace/{i}.txt)' for i in range(7)))
        self.assertEqual(sum(event[0]=='file' for event in self.events),a.MAX_FILES)
        self.assertIn('Attachment limit reached',self.events[-1][1])
    async def test_discord_rejection_has_explanation(self):
        self.mock_upload.side_effect=a.ExportError('Discord rejected the attachment')
        await self.send('Plot [file](/workspace/sine.png)')
        self.assertIn('Discord rejected the attachment',self.events[-1][1])
    async def test_no_argument(self):
        await a.send_requested_file(self.dest,self.key,'',send_text=self.text)
        self.assertIn('Usage',self.events[0][1]); self.lookup.assert_not_called()



if __name__=='__main__': unittest.main()
