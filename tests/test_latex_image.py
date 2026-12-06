"""Check the narrow TeX runtime exception and image upgrade integration.

The actual PDF compilation runs in the disposable Podman/Bubblewrap probe,
not on the installer host, which need not have TeX Live installed.
"""
import hashlib
from pathlib import Path
import subprocess
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LatexImage(unittest.TestCase):
    def test_only_new_filesystem_permission_is_read_only_tex_data(self):
        config = (ROOT / 'bridge/config.toml').read_text()
        original = config.replace(
            '# Debian TeX Live keeps generated formats and file databases here.\n'
            '# This exposes only image-local read-only data, not the rest of /var.\n'
            '"/var/lib/texmf" = "read"\n', '')
        digest = hashlib.sha256(original.encode()).hexdigest()
        self.assertEqual(digest, 'c85b49c865047b5bc801bcfca783d658421b7cc5f813eab77a07bf964cdc039e')
        fs = tomllib.loads(config)['permissions']['discord-research']['filesystem']
        self.assertEqual(fs['/var/lib/texmf'], 'read')
        self.assertNotIn('/var', fs)
        self.assertNotIn('/state', fs)
        installer = (ROOT / 'scripts/install-user.sh').read_text()
        self.assertIn(digest, installer)
        self.assertIn(hashlib.sha256((ROOT / 'bridge/run-channel').read_bytes()).hexdigest(), installer)

    def test_image_overlay_and_install_gate(self):
        recipe = (ROOT / 'images/lean/Probe.Containerfile').read_text()
        self.assertIn('FROM ${BASE_IMAGE}', recipe)
        self.assertIn('io.codex.discord.latex="1"', recipe)
        self.assertIn('latexmk biber poppler-utils', recipe)
        self.assertIn('install -m 755 /tmp/codex-discord-probes/latex-probe.sh /usr/local/bin/codex-discord-latex-probe', recipe)
        installer = (ROOT / 'scripts/install-user.sh').read_text()
        self.assertIn('index .Labels "io.codex.discord.latex"', installer)

    def test_pdf_probe_precedes_native_success_marker(self):
        probe = (ROOT / 'images/lean/probe.sh').read_text()
        self.assertLess(probe.index('/usr/local/bin/codex-discord-latex-probe'),
                        probe.index('V6_NATIVE_SHELL_PASS'))
        for name in ('probe.sh', 'latex-probe.sh'):
            subprocess.run(['sh', '-n', str(ROOT / 'images/lean' / name)], check=True)


if __name__ == '__main__':
    unittest.main()
