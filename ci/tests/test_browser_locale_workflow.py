"""Select the existing Korean browser route without changing native input or UI gates."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from ci.policy import load_workflow
from ci.paired_live_workflow import without_live_prefix_addendum

ROOT = Path(__file__).resolve().parents[2]
KOREAN_BROWSER_URL = 'http://127.0.0.1:7700/?lang=ko'


class BrowserLocaleWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load_workflow(ROOT / '.github/workflows/msix.yml')
        self.browser = self.workflow['jobs']['browser-e2e']
        matches = [(index, step) for index, step in enumerate(self.browser['steps'])
                   if 'python e2e/run.py' in step.get('run', '').splitlines()]
        self.assertEqual(len(matches), 1)
        self.index, self.runner = matches[0]

    def test_original_browser_entry_selects_the_supported_korean_url_environment(self):
        self.assertEqual(self.runner['env'].get('E2E_URL'), KOREAN_BROWSER_URL)
        self.assertEqual(self.runner['env']['E2E_MODE'], 'browser')
        self.assertEqual(self.runner['env']['E2E_BROWSER'], '${{ matrix.browser }}')
        self.assertEqual([line for line in self.runner['run'].splitlines()
                          if 'python e2e/run.py' in line], ['python e2e/run.py'])
        self.assertNotIn('if', self.runner)
        self.assertNotIn('continue-on-error', self.runner)

    def test_url_is_confined_to_the_browser_runner_step(self):
        self.assertNotIn('E2E_URL', self.workflow.get('env', {}))
        occurrences = []
        for name, job in self.workflow['jobs'].items():
            self.assertNotIn('E2E_URL', job.get('env', {}), name)
            for index, step in enumerate(job['steps']):
                if 'E2E_URL' in step.get('env', {}):
                    occurrences.append((name, index, step['env']['E2E_URL']))
        self.assertEqual(occurrences, [('browser-e2e', self.index, KOREAN_BROWSER_URL)])

    def test_original_session_caller_consumes_the_existing_environment_api(self):
        tree = ast.parse((ROOT / 'e2e/test_editor.py').read_text())
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'Session']
        self.assertEqual(len(calls), 1)
        urls = [keyword.value for keyword in calls[0].keywords if keyword.arg == 'url']
        self.assertEqual(len(urls), 1)
        expected = ast.parse("os.environ.get('E2E_URL', 'http://127.0.0.1:7700')", mode='eval').body
        self.assertEqual(ast.dump(urls[0]), ast.dump(expected))

    def test_exact_configuration_inverse_keeps_the_original_whole_workflow_hash(self):
        before = deepcopy(self.workflow)
        restored = without_live_prefix_addendum(self.workflow)
        self.assertEqual(self.workflow, before)
        self.assertNotIn('E2E_URL', restored['jobs']['browser-e2e']['steps'][self.index]['env'])
        encoded = json.dumps(restored, sort_keys=True, separators=(',', ':')).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),
                         '07cae4466618ff4e7d4afc0e1d2b818c28e14e2f038cf7f94c4f4d7844c5d80e')

    def test_unreviewed_locale_or_scope_cannot_be_erased_by_the_inverse(self):
        mutations = {}
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][self.index]['env']['E2E_URL'] = 'http://127.0.0.1:7700/?lang=en'
        mutations['wrong-url'] = changed
        changed = deepcopy(self.workflow)
        del changed['jobs']['browser-e2e']['steps'][self.index]['env']['E2E_URL']
        mutations['missing-url'] = changed
        changed = deepcopy(self.workflow)
        value = changed['jobs']['browser-e2e']['steps'][self.index]['env'].pop('E2E_URL')
        changed['jobs']['native-e2e']['steps'][0].setdefault('env', {})['E2E_URL'] = value
        mutations['foreign-native-step'] = changed
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][self.index]['env'].pop('E2E_URL')
        changed['jobs']['browser-e2e'].setdefault('env', {})['E2E_URL'] = KOREAN_BROWSER_URL
        mutations['foreign-job-env'] = changed
        changed = deepcopy(self.workflow)
        changed.setdefault('env', {})['E2E_URL'] = KOREAN_BROWSER_URL
        mutations['foreign-global-env'] = changed
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][0].setdefault('env', {})['E2E_URL'] = KOREAN_BROWSER_URL
        mutations['duplicate-url'] = changed
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][self.index]['env']['E2E_LANGUAGE'] = 'ko'
        mutations['extra-env'] = changed
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][self.index]['env']['E2E_OUTPUT'] = 'other-output'
        mutations['other-env-drift'] = changed
        changed = deepcopy(self.workflow)
        changed['jobs']['browser-e2e']['steps'][self.index]['run'] += 'echo changed\n'
        mutations['command-drift'] = changed
        for name, changed in mutations.items():
            with self.subTest(name=name):
                before = deepcopy(changed)
                with self.assertRaises(AssertionError):
                    without_live_prefix_addendum(changed)
                self.assertEqual(changed, before)

    def test_original_raw_guard_rejects_scope_duplicates_order_and_command_drift(self):
        from ci.tests.test_paired_live_prefix_workflow import PairedLivePrefixWorkflowTests
        guard = PairedLivePrefixWorkflowTests('test_removing_the_one_raw_addendum_restores_every_original_workflow_byte')
        raw = (ROOT / '.github/workflows/msix.yml').read_bytes()
        url = b'        E2E_URL: http://127.0.0.1:7700/?lang=ko\n'
        order = b'        E2E_BROWSER: ${{ matrix.browser }}\n        E2E_MODE: browser\n'
        command = b'        trap \'kill "$server" 2>/dev/null || true\' EXIT\n        python e2e/run.py\n'
        self.assertEqual(raw.count(command), 1)
        variants = {
            'missing-url': raw.replace(url, b'', 1),
            'duplicate-url': raw.replace(url, url * 2, 1),
            'env-order': raw.replace(order, b'        E2E_MODE: browser\n        E2E_BROWSER: ${{ matrix.browser }}\n', 1),
            'wrong-url': raw.replace(url, url.replace(b'lang=ko', b'lang=en'), 1),
            'command-drift': raw.replace(command, command.replace(b'python e2e/run.py', b'python e2e/run.py --url unreviewed'), 1),
        }
        foreign = raw.replace(url, b'', 1)
        position = foreign.index(b'  native-e2e:\n') + len(b'  native-e2e:\n')
        variants['foreign-block'] = foreign[:position] + b'    env:\n      E2E_URL: http://127.0.0.1:7700/?lang=ko\n' + foreign[position:]
        for name, value in variants.items():
            with self.subTest(name=name), patch.object(Path, 'read_bytes', return_value=value):
                with self.assertRaises(AssertionError):
                    guard.test_removing_the_one_raw_addendum_restores_every_original_workflow_byte()


if __name__ == '__main__':
    unittest.main()
