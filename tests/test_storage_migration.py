"""Offline migration safety tests; actual Podman/FUSE validation runs on the host."""
import contextlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('storage_migration', ROOT/'scripts/migrate-storage.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class VolumeCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src, self.dst = (Path(self.tmp.name)/name for name in ('src','dst'))
        self.src.mkdir(); self.dst.mkdir()
        (self.src/'synthetic-auth.json').write_text('test-only')
        (self.src/'synthetic-auth.json').chmod(0o600)
        (self.src/'data').mkdir()
        (self.src/'data'/'proof.lean').write_text('example : True := trivial')
    def copy(self):
        return subprocess.run([sys.executable,'-I','-c',m.COPY_CHECK,str(self.src),str(self.dst)],
                              capture_output=True,text=True,timeout=10)
    def test_metadata_content_hardlinks_symlinks(self):
        os.link(self.src/'data'/'proof.lean',self.src/'other.lean')
        (self.src/'link').symlink_to('data/proof.lean')
        (self.src/'external').symlink_to('/nonexistent/target')
        os.setxattr(self.src/'other.lean','user.test',b'value')
        r=self.copy()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual((self.dst/'synthetic-auth.json').stat().st_mode & 0o777,0o600)
        self.assertEqual((self.dst/'other.lean').stat().st_ino,(self.dst/'data'/'proof.lean').stat().st_ino)
        self.assertEqual(os.readlink(self.dst/'external'),'/nonexistent/target')
    def test_nonempty_destination_is_refused(self):
        (self.dst/'existing').write_text('keep')
        self.assertNotEqual(self.copy().returncode,0)
        self.assertEqual((self.dst/'existing').read_text(),'keep')
    def test_fifo_is_refused(self):
        os.mkfifo(self.src/'fifo')
        self.assertNotEqual(self.copy().returncode,0)
        self.assertFalse(any(self.dst.iterdir()))


class MigrationChecks(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.stack=contextlib.ExitStack(); self.addCleanup(self.stack.close)
        for name in ('BASE','CONFIG','RECORD','OLD','NEW'):
            self.stack.enter_context(patch.object(m,name,self.base/name))
        for d in (m.BASE,m.RECORD,m.OLD,m.NEW): d.mkdir()
        self.stack.enter_context(patch.object(m,'graph',return_value=m.NEW))
        self.stack.enter_context(patch.object(m,'shifting',return_value=True))
        self.stack.enter_context(patch.object(m,'image_id',return_value='same-image'))
        self.stack.enter_context(patch.object(m,'volumes',return_value=['state','work']))
        self.stack.enter_context(patch.object(m,'volume_mount'))
    def test_storage_config_explicit_distinct_paths(self):
        cfg=tomllib.loads(m.storage_config(m.NEW,Path('/run/user/1001/containers-fuse')).decode())
        self.assertEqual(cfg['storage']['graphroot'],str(m.NEW))
        self.assertEqual(cfg['storage']['options']['overlay']['mount_program'],'/usr/bin/fuse-overlayfs')
    def test_validate_rejects_wrong_backend(self):
        with patch.object(m,'shifting',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'shifting'): m.validate_new(None,['state'],{})
    def test_validate_rejects_missing_volume(self):
        with self.assertRaisesRegex(RuntimeError,'volume'): m.validate_new(None,['missing'],{})
    def test_validate_rejects_changed_image_id(self):
        with self.assertRaisesRegex(RuntimeError,'Image ID changed'): m.validate_new(None,['state'],{'live':'different'})
    def test_restore_existing_config(self):
        (m.RECORD/'old-storage.conf').write_text('original')
        m.CONFIG.write_text('replacement')
        m.restore_config(True)
        self.assertEqual(m.CONFIG.read_text(),'original')
    def test_restore_absent_config(self):
        m.CONFIG.write_text('replacement')
        m.restore_config(False)
        self.assertFalse(m.CONFIG.exists())
    def test_finalize_refuses_unactivated_store(self):
        m.record_state({'stage':'copying'})
        with patch.object(m,'pod') as pod:
            with self.assertRaisesRegex(RuntimeError,'completed migration'): m.finalize()
            pod.assert_not_called()
    def test_discard_refuses_active_new_store(self):
        m.record_state({'stage':'active'})
        with patch.object(m,'pod') as pod:
            with self.assertRaisesRegex(RuntimeError,'discardable'): m.discard()
            pod.assert_not_called()
    def test_pending_turn_refuses_maintenance(self):
        p=m.BASE/'pending-turns';p.mkdir();(p/'1-2.json').write_text('saved')
        with self.assertRaisesRegex(RuntimeError,'Unfinished'): m.no_pending()


class MigrationTransaction(unittest.TestCase):
    def setUp(self):
        self.stack=contextlib.ExitStack(); self.addCleanup(self.stack.close)
        tmp=self.stack.enter_context(tempfile.TemporaryDirectory()); root=Path(tmp)
        for name in ('BASE','CONFIG','RECORD','OLD','NEW'):
            self.stack.enter_context(patch.object(m,name,root/name))
        for path in (m.BASE,m.OLD): path.mkdir()
        (m.BASE/'channels.json').write_text('{"channels":[]}')
        m.CONFIG.write_text('original config')
        self.stack.enter_context(patch.dict(os.environ,{'XDG_RUNTIME_DIR':'/run/user/1001'}))
        original_is_file=Path.is_file
        self.stack.enter_context(patch.object(Path,'is_file',lambda p: True if str(p)=='/usr/bin/fuse-overlayfs' else original_is_file(p)))
        self.stack.enter_context(patch.object(m.os,'access',return_value=True))
        self.stack.enter_context(patch.object(m.shutil,'disk_usage',return_value=type('Disk',(),{'free':100*1024**3})()))
        def graph(conf=None):
            return m.NEW if conf or 'mount_program' in m.CONFIG.read_text() else m.OLD
        self.stack.enter_context(patch.object(m,'graph',side_effect=graph))
        self.stack.enter_context(patch.object(m,'shifting',side_effect=lambda conf=None: graph(conf)==m.NEW))
        self.stack.enter_context(patch.object(m,'image_id',return_value='same-image'))
        self.stack.enter_context(patch.object(m,'volumes',side_effect=lambda conf=None: []))
        self.stack.enter_context(patch.object(m,'no_containers'))
        self.stack.enter_context(patch.object(m,'service_active',return_value=True))
        self.cmd=self.stack.enter_context(patch.object(m,'command'))
        self.pod=self.stack.enter_context(patch.object(m,'pod'))
        self.probe=self.stack.enter_context(patch.object(m,'probe_lean'))
    def test_failed_probe_keeps_old_config_and_restarts(self):
        self.probe.side_effect=RuntimeError('probe failed')
        with self.assertRaisesRegex(RuntimeError,'probe failed'):
            m.migrate()
        self.assertEqual(m.CONFIG.read_text(),'original config')
        self.assertTrue(m.OLD.is_dir())
        self.assertEqual([x.args[0][-2:] for x in self.cmd.call_args_list],
                         [['stop',m.SERVICE],['start',m.SERVICE]])
    def test_success_switches_only_after_probe(self):
        def check(conf):
            self.assertEqual(m.CONFIG.read_text(),'original config')
            self.assertEqual(m.graph(conf),m.NEW)
        self.probe.side_effect=check
        m.migrate()
        self.assertIn('mount_program',m.CONFIG.read_text())
        self.assertTrue(m.OLD.is_dir())
        self.assertEqual(m.graph(),m.NEW)
    def test_default_store_validation_failure_rolls_back(self):
        original=m.validate_new
        def fail(conf,names,ids):
            if conf is None: raise RuntimeError('default store not switched')
            original(conf,names,ids)
        with patch.object(m,'validate_new',side_effect=fail):
            with self.assertRaisesRegex(RuntimeError,'default store not switched'):
                m.migrate()
        self.assertEqual(m.CONFIG.read_text(),'original config')
        self.assertTrue(m.OLD.is_dir())
        self.assertEqual(self.cmd.call_args_list[-1].args[0][-2:],['start',m.SERVICE])


if __name__=='__main__': unittest.main()
