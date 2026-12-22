"""Offline CLI validation; no host service, Discord connection or sudo required."""
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts' / 'codex-discord'


class CliValidation(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(['bash', str(CLI), *args], capture_output=True,
                              text=True, timeout=5)

    def test_help_requires_no_privileges(self):
        for args in ((), ('help',), ('--help',)):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 0)
                self.assertIn('add URL', result.stdout)
                self.assertIn('reauth URL|--all', result.stdout)
                self.assertIn('restart', result.stdout)
                self.assertIn('resources [--disk]', result.stdout)
                self.assertIn('update ', result.stdout)
                self.assertIn('config ', result.stdout)

    def test_no_arbitrary_command_or_options(self):
        for args in (('bash',), ('exec', '/bin/sh'), ('status', '--help'),
                     ('restart', 'other.service'), ('logs', '--directory=/'),
                     ('list', '--help'), ('--help', 'extra'), ('resources', '/tmp'),
                     ('resources', '--disk', 'extra'), ('update', '/tmp'), ('config', '/tmp')):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 2)

    def test_channel_argument_validation(self):
        for args in (('add',), ('remove',), ('add', '--help'),
                     ('reauth',), ('reauth', '--help'), ('reauth', '--al'),
                     ('reauth', ''), ('reauth', 'URL', '--all'), ('reauth', '--all', 'URL'),
                     ('remove', '-x'), ('add', 'URL', 'extra')):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 2)

    def test_invoker_argument_validation(self):
        for args in (('invokers',), ('invokers', 'invalid'),
                     ('invokers', 'owner', 'extra')):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 2)
