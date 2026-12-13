"""Run isolated history cases against the same prepared IME source used by both builds."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import patch_composition


class SelectedCompositionTests(unittest.TestCase):
    def test_prepared_handlers_preserve_the_selection_and_history(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Prepared IME source tests require Node')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            engine = source / 'third_party/rhwp/rhwp-studio/src/engine'
            engine.mkdir(parents=True)
            entry = engine / 'input-handler-text.ts'
            shutil.copyfile(ROOT / 'tests/fixtures/rhwp-0.9.2-input-handler-text.ts', entry)
            (source / '.opengeul-overlay.json').write_text('{}\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                patch_composition.patch(source)
            normalized = entry.read_text(encoding='utf-8').encode('utf-8')
            self.assertEqual(hashlib.sha256(normalized).hexdigest(), patch_composition.OUTPUT_SHA256)
            child_env = {'PATH': str(Path(node).parent)}
            if sys.platform == 'win32':
                child_env['SystemRoot'] = os.environ['SystemRoot']
            result = subprocess.run(
                [node, str(ROOT / 'tests/ime-selected-composition-cases.mjs'),
                 str(entry), str(engine / 'opengeul-composition-final.ts')],
                cwd=source, env=child_env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False)
            self.assertIn(result.returncode, (0, 1))
            self.assertEqual(json.loads(result.stdout), {'cases': 138, 'failedCase': 0})
            self.assertEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
