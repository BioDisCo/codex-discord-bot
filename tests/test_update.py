"""Offline source transfer and image-switch rollback tests."""
import io
import importlib.util
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

ROOT = Path(__file__).resolve().parents[1]

def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

update = module('update_user', 'update-user.py')
lean = module('promote_lean', 'promote-lean.py')


def archive(extra=(), required=True):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as t:
        if required:
            for name in sorted(update.REQUIRED):
                content = b'# test source\n'
                entry = tarfile.TarInfo(name)
                entry.size = len(content)
                t.addfile(entry, io.BytesIO(content))
        for entry, content in extra:
            t.addfile(entry, io.BytesIO(content) if content is not None else None)
    stream.seek(0)
    return stream


class SourceArchive(unittest.TestCase):
    def test_extract_committed_source(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            update.unpack(archive(), p)
            self.assertTrue((p / 'scripts/install-user.sh').is_file())
    def test_no_runtime_config(self):
        with tempfile.TemporaryDirectory() as d:
            entry = tarfile.TarInfo('bot.env')
            entry.size = 6
            update.unpack(archive([(entry, b'secret')]), Path(d))
            self.assertFalse((Path(d) / 'bot.env').exists())
    def test_no_path_traversal_or_links(self):
        for name, kind in [('../secret', tarfile.REGTYPE), ('/tmp/evil', tarfile.REGTYPE), ('bridge/link', tarfile.SYMTYPE), ('bridge/link', tarfile.LNKTYPE)]:
            with self.subTest(name=name, kind=kind), tempfile.TemporaryDirectory() as d:
                entry = tarfile.TarInfo(name)
                entry.type = kind
                entry.linkname = '/tmp/evil'
                with self.assertRaises(ValueError):
                    update.unpack(archive([(entry, b'' if kind == tarfile.REGTYPE else None)]), Path(d))
    def test_incomplete_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                update.unpack(archive(required=False), Path(d))
    def test_limit_rejected(self):
        with tempfile.TemporaryDirectory() as d, patch.object(update, 'MAX_BYTES', 1):
            with self.assertRaises(ValueError):
                update.unpack(archive(), Path(d))
    def test_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            entry = tarfile.TarInfo('access.py')
            with self.assertRaises(ValueError):
                update.unpack(archive([(entry, b'')]), Path(d))


class ImageUpgrade(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dest = Path(self.temp.name)
        self.runtime = self.dest / 'v6'
        self.markers = self.runtime / 'verified'
        self.markers.mkdir(parents=True)
        (self.markers / '1-2.json').write_text('old marker')
        (self.runtime / 'channelctl.py').write_text('old verifier')
        self.backup = self.dest / 'backup-example'
        (self.backup / 'v6').mkdir(parents=True)
        (self.backup / 'v6/channelctl.py').write_text('old verifier')
        self.staged = self.dest / 'source'
        self.staged.mkdir()
        self.source = self.staged / 'channelctl.py'
        self.source.write_text('new verifier')
        for name in ('config.toml', 'run-channel'):
            (self.runtime / name).write_text('old '+name)
            (self.backup / 'v6' / name).write_text('old '+name)
            (self.staged / name).write_text('new '+name)
        self.calls = []
        self.current = 'old'
        self.incomplete = self.dest / '.image-upgrade-incomplete'
        self.patch = patch.object(lean, 'podman', return_value='')
        self.patch.start(); self.addCleanup(self.patch.stop)
    def replace(self, image):
        self.calls.append(image)
        self.current = image
    def inspect(self, image):
        return self.current if image == lean.LIVE else 'new'
    def promote(self, verify):
        lean.promote(self.dest, self.backup, 'candidate', self.source, lambda: [(1,2)], verify,
            replace=self.replace, inspect=self.inspect)
    def test_success_and_preserve_backup(self):
        async def verify(key):
            self.assertEqual(self.current, 'new')
            for name in ('config.toml', 'run-channel'):
                self.assertEqual((self.runtime / name).read_text(), 'new '+name)
            self.assertTrue(self.incomplete.exists())
            self.assertFalse((self.markers / '1-2.json').exists())
            (self.markers / '1-2.json').write_text('new marker')
        self.promote(verify)
        self.assertEqual(self.calls, ['new'])
        self.assertEqual((self.markers / '1-2.json').read_text(), 'new marker')
        self.assertEqual((self.backup / 'verified-before-lean/1-2.json').read_text(), 'old marker')
        self.assertFalse(self.incomplete.exists())
    def test_failure_restores_old_image_and_markers(self):
        async def verify(key):
            (self.markers / '1-2.json').write_text('new marker')
            raise RuntimeError('failed')
        with self.assertRaisesRegex(RuntimeError, 'failed'):
            self.promote(verify)
        self.assertEqual(self.calls, ['new', 'old'])
        self.assertEqual((self.markers / '1-2.json').read_text(), 'old marker')
        self.assertEqual((self.runtime / 'channelctl.py').read_text(), 'old verifier')
        for name in ('config.toml', 'run-channel'):
            self.assertEqual((self.runtime / name).read_text(), 'old '+name)
        self.assertFalse(self.incomplete.exists())
    def test_rollback_failure_leaves_blocker(self):
        original = self.replace
        def fail_old(image):
            if image == 'old':
                raise RuntimeError('rollback failed')
            original(image)
        self.replace = fail_old
        with self.assertRaisesRegex(RuntimeError, 'rollback failed'):
            self.promote(AsyncMock(side_effect=RuntimeError('verification failed')))
        self.assertTrue(self.incomplete.exists())

    def test_partial_runtime_copy_restores_previous_configuration(self):
        original = lean.shutil.copyfile
        # copy2 uses copyfile on rollback, so fail only for the new source file.
        def fail_copy(source, target, *args, **kwargs):
            if source == self.staged / 'run-channel':
                raise OSError('simulated copy failure')
            return original(source, target, *args, **kwargs)
        with patch.object(lean.shutil, 'copyfile', side_effect=fail_copy):
            with self.assertRaisesRegex(OSError, 'simulated copy failure'):
                self.promote(AsyncMock())
        self.assertEqual(self.calls, ['new','old'])
        self.assertEqual((self.markers/'1-2.json').read_text(), 'old marker')
        for name in ('config.toml','run-channel'):
            self.assertEqual((self.runtime/name).read_text(), 'old '+name)
        self.assertFalse(self.incomplete.exists())
