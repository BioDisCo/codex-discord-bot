"""Regression tests for large-image dependency reuse and final overlay builds."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('lean_base', ROOT / 'scripts/lean_base.py')
lean_base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lean_base)


def image(id, layers, mathlib=None, latex=None):
    labels = {}
    if mathlib is not None:
        labels['io.codex.discord.mathlib'] = mathlib
    if latex is not None:
        labels['io.codex.discord.latex'] = latex
    return {'Id': id, 'RootFS': {'Layers': layers}, 'Labels': labels}


class DependencyReuse(unittest.TestCase):
    def setUp(self):
        self.version = 'v4.36.0'
        self.base = image('lean', ['os', 'lean'], self.version)
        self.complete = image('latex', ['os', 'lean', 'tex'], self.version, '1')

    def test_completed_candidate_reuses_tex_packages(self):
        self.assertIs(lean_base.select(self.base, self.complete, self.version), self.complete)

    def test_current_production_with_tex_is_preferred(self):
        newer = image('overlay', ['os', 'lean', 'tex', 'extra'], self.version, '1')
        self.assertIs(lean_base.select(self.complete, newer, self.version), self.complete)

    def test_fresh_install_reuses_compatible_lean_candidate(self):
        fresh = image('base', ['os'])
        self.assertIs(lean_base.select(fresh, self.base, self.version), self.base)

    def test_unrelated_candidate_is_not_reused(self):
        unrelated = image('other', ['different', 'lean', 'tex'], self.version, '1')
        self.assertIs(lean_base.select(self.base, unrelated, self.version), self.base)
        self.assertIsNone(lean_base.select(image('base', ['os']), unrelated, self.version))

    def test_wrong_mathlib_version_is_not_reused(self):
        stale = image('old', ['os', 'lean', 'tex'], 'v4.35.0', '1')
        self.assertIs(lean_base.select(self.base, stale, self.version), self.base)
        self.assertIsNone(lean_base.select(stale, None, self.version))

    def test_no_candidate_or_incomplete_candidate(self):
        self.assertIs(lean_base.select(self.base, None, self.version), self.base)
        incomplete = image('partial', ['os', 'lean', 'probe'], self.version)
        self.assertIs(lean_base.select(self.base, incomplete, self.version), self.base)
        self.assertIsNone(lean_base.select(None, self.complete, self.version))


class OverlayBuild(unittest.TestCase):
    def test_single_copy_and_no_intermediate_image_cache(self):
        recipe = (ROOT / 'images/lean/Probe.Containerfile').read_text()
        copies = [line for line in recipe.splitlines() if line.startswith('COPY ')]
        self.assertEqual(len(copies), 1)
        for name in ('entrypoint.sh', 'probe.sh', 'latex-probe.sh', 'isolation-probe.py'):
            self.assertIn(name, copies[0].split())
        script = (ROOT / 'scripts/lean-image.sh').read_text()
        self.assertIn('podman build --layers --pull=never', script)
        self.assertIn('podman build --layers=false --pull=never', script)
        self.assertIn('--build-arg INSTALL_LATEX="$install_latex"', script)
        self.assertNotIn('--squash', script)
        self.assertIn('RUN if [ "$INSTALL_LATEX" = 1 ]; then', recipe)
        self.assertIn('exec /usr/local/bin/codex-discord-lean-probe', script)

    def test_ordinary_bridge_update_still_does_not_build_image(self):
        installer = (ROOT / 'scripts/install-user.sh').read_text()
        self.assertIn('if [[ "$upgrade_image" == yes || $(podman image inspect', installer)
        self.assertIn('index .Labels "io.codex.discord.lean-probe" }}\' "$live_image") != 3', installer)
        self.assertIn('index .Labels "io.codex.discord.latex" }}\' "$live_image") != 1', installer)


if __name__ == '__main__':
    unittest.main()
