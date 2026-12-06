"""Synthetic procfs tests; real namespace checks happen on the deployment host."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('isolation_probe', ROOT/'images/lean/isolation-probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProcfsChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc = Path(self.tmp.name)
        self.pid = self.proc/'1'
        (self.pid/'fd').mkdir(parents=True)
        (self.pid/'environ').write_bytes(b'PATH=/usr/bin\0')
        self.namespaces = {'/proc/self/ns/pid': 'pid:[20]', '/proc/self': '2', str(self.pid/'ns/pid'): 'pid:[20]'}
        self.accessible = set()
        self.links = set()
        self.env = {}
        def link(path):
            value = self.namespaces.get(str(path))
            if value is None:
                raise FileNotFoundError
            return value
        for obj, attr, options in [
            (probe, 'Path', {'side_effect':lambda p: self.proc if p=='/proc' else Path(p)}),
            (probe.os, 'getuid', {'return_value':1001}),
            (probe.os, 'getpid', {'return_value':2}),
            (probe.os, 'readlink', {'side_effect':link}),
            (probe.os, 'access', {'side_effect':lambda p,mode: str(p) in self.accessible}),
            (probe.os.path, 'lexists', {'side_effect':lambda p: str(p) in self.links}),
            (probe.os, 'environ', {'new':self.env}),
        ]:
            ctx = patch.object(obj, attr, **options)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_inner_pid_one_environment_is_allowed(self):
        probe.check('pid:[10]')

    def test_same_pid_namespace_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'outer PID namespace'):
            probe.check('pid:[20]')

    def test_mismatched_procfs_is_rejected(self):
        self.namespaces['/proc/self'] = '8'
        with self.assertRaisesRegex(RuntimeError,'procfs is not local'):
            probe.check('pid:[10]')

    def test_missing_procfs_fails_closed(self):
        del self.namespaces['/proc/self/ns/pid']
        with self.assertRaises(FileNotFoundError):
            probe.check('pid:[10]')

    def test_outer_process_is_rejected(self):
        self.namespaces[str(self.pid/'ns/pid')] = 'pid:[10]'
        with self.assertRaisesRegex(RuntimeError,'outside the inner PID namespace'):
            probe.check('pid:[10]')

    def test_direct_credentials_are_rejected(self):
        self.accessible.add('/state/auth.json')
        with self.assertRaisesRegex(RuntimeError,'protected file accessible'):
            probe.check('pid:[10]')

    def test_procfs_path_to_credentials_is_rejected(self):
        self.accessible.add(str(self.pid/'root/state/auth.json'))
        with self.assertRaisesRegex(RuntimeError,'through procfs'):
            probe.check('pid:[10]')

    def test_outer_env_is_rejected(self):
        (self.pid/'environ').write_bytes(b'PATH=/usr/bin\0CODEX_OUTER_PROBE=outer-only\0')
        with self.assertRaisesRegex(RuntimeError,'protected process environment'):
            probe.check('pid:[10]')

    def test_outer_descriptor_is_rejected(self):
        fd = self.pid/'fd/7'
        fd.touch()
        self.namespaces[str(fd)] = '/state/v6-canary'
        with self.assertRaisesRegex(RuntimeError,'outer state descriptor'):
            probe.check('pid:[10]')

    def test_socket_is_rejected_even_without_read_permission(self):
        self.links.add('/run/podman/podman.sock')
        with self.assertRaisesRegex(RuntimeError,'host resource exposed'):
            probe.check('pid:[10]')

    def test_inherited_sensitive_environment_is_rejected(self):
        self.env['OPENAI_API_KEY'] = 'synthetic'
        with self.assertRaisesRegex(RuntimeError,'protected environment key'):
            probe.check('pid:[10]')
