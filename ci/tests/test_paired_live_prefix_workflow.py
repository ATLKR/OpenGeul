"""One exact failure-only numeric prefix addendum; no original gate changes."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ci'))
from policy import audit, load_workflow
from test_paired_print_workflow import SCOPE

FAILURE = 'always() && !cancelled() && ' + SCOPE + " && steps.paired-print.outcome == 'failure'"
ADMIT = FAILURE + " && steps.paired-failure-admit.outcome == 'success'"
UPLOAD = ADMIT + " && steps.paired-live-admit.outcome == 'success'"


def permits(expression, values, *, cancelled=False):
    source = expression.replace('always()', 'True').replace('!cancelled()', repr(not cancelled))
    for key in sorted(values, key=len, reverse=True):
        source = source.replace(key, repr(values[key]))
    source = re.sub(r'\bfalse\b', 'False', source.replace('&&', ' and '))
    source = re.sub(r'\btrue\b', 'True', source)
    def read(node):
        if isinstance(node, ast.Expression): return read(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (bool, str): return node.value
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And): return all(read(item) for item in node.values)
        if isinstance(node, ast.Compare) and len(node.ops) == len(node.comparators) == 1 and isinstance(node.ops[0], ast.Eq):
            return read(node.left) == read(node.comparators[0])
        raise AssertionError('Unreviewed condition grammar')
    return read(ast.parse(source, mode='eval'))


class PairedLivePrefixWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load_workflow(ROOT / '.github/workflows/msix.yml')
        self.steps = self.workflow['jobs']['virtual-print']['steps']

    def test_exact_two_steps_are_appended_after_existing_failure_admission_and_single_file(self):
        self.assertEqual([step.get('id') for step in self.steps[-4:]],
            ['paired-failure-admit', 'paired-failure-evidence', 'paired-live-admit', 'paired-live-evidence'])
        admit, upload = self.steps[-2:]
        self.assertEqual(set(admit), {'name', 'id', 'if', 'shell', 'run'})
        self.assertEqual(admit['if'], ADMIT)
        self.assertEqual(admit['shell'], 'pwsh')
        self.assertEqual(admit['run'], 'python e2e/paired_print_live_prefix.py --expected-source $env:GITHUB_SHA --expected-run $env:GITHUB_RUN_ID --expected-attempt $env:GITHUB_RUN_ATTEMPT')
        self.assertEqual(set(upload), {'name', 'id', 'if', 'uses', 'with'})
        self.assertEqual(upload['if'], UPLOAD)
        self.assertEqual(upload['uses'], 'actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02')
        self.assertEqual(upload['with'], {
            'name': 'opengeul-paired-print-live-prefix-windows-2025-${{ github.run_id }}-${{ github.run_attempt }}',
            'path': 'paired-print-live-prefix.numeric.json', 'retention-days': '1',
            'if-no-files-found': 'error', 'compression-level': '9'})
        self.assertTrue(audit(self.workflow, workflow_path='.github/workflows/msix.yml'))

    def test_only_failed_owned_draft_win25_after_both_admissions_can_upload(self):
        byid = {step['id']: step for step in self.steps if 'id' in step}
        self.assertIn('paired-live-admit', byid)
        self.assertIn('paired-live-evidence', byid)
        values = {'github.repository': 'ATLKR/OpenGeul', 'github.event.repository.private': False,
            'github.event_name': 'pull_request', 'github.event.pull_request.draft': True,
            'github.event.pull_request.head.repo.full_name': 'ATLKR/OpenGeul',
            'github.event.pull_request.head.ref': 'work/opengeul-office-arm64', 'matrix.os': 'windows-2025',
            'steps.paired-print.outcome': 'failure', 'steps.paired-failure-admit.outcome': 'success',
            'steps.paired-live-admit.outcome': 'success'}
        rejected = [('github.repository', 'other/OpenGeul'), ('github.event.repository.private', True),
            ('github.event_name', 'push'), ('github.event_name', 'workflow_dispatch'),
            ('github.event.pull_request.draft', False), ('github.event.pull_request.head.repo.full_name', 'fork/OpenGeul'),
            ('github.event.pull_request.head.ref', 'main'), ('matrix.os', 'windows-2022'), ('matrix.os', 'windows-11-arm'),
            ('steps.paired-print.outcome', 'success'), ('steps.paired-print.outcome', 'skipped'),
            ('steps.paired-failure-admit.outcome', 'failure'), ('steps.paired-failure-admit.outcome', 'skipped')]
        for identity in ('paired-live-admit', 'paired-live-evidence'):
            condition = byid[identity]['if']
            self.assertTrue(permits(condition, values))
            self.assertFalse(permits(condition, values, cancelled=True))
            for key, value in rejected:
                with self.subTest(identity=identity, field=key):
                    self.assertFalse(permits(condition, values | {key: value}))
        for outcome in ('failure', 'skipped'):
            self.assertFalse(permits(byid['paired-live-evidence']['if'],
                values | {'steps.paired-live-admit.outcome': outcome}))

    def test_exact_inverse_preserves_complete_current_preimage_and_does_not_mutate_input(self):
        from paired_live_workflow import without_live_prefix_addendum
        before = deepcopy(self.workflow)
        restored = without_live_prefix_addendum(self.workflow)
        self.assertEqual(before, self.workflow)
        encoded = json.dumps(restored, sort_keys=True, separators=(',', ':')).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),
            '07cae4466618ff4e7d4afc0e1d2b818c28e14e2f038cf7f94c4f4d7844c5d80e')
        self.assertEqual([step['id'] for step in restored['jobs']['virtual-print']['steps'][-2:]],
            ['paired-failure-admit', 'paired-failure-evidence'])

    def test_removing_the_one_raw_addendum_restores_every_original_workflow_byte(self):
        raw = (ROOT / '.github/workflows/msix.yml').read_bytes()
        browser_env = (b'      env:\n'
            b'        E2E_BROWSER: ${{ matrix.browser }}\n'
            b'        E2E_MODE: browser\n'
            b'        E2E_URL: http://127.0.0.1:7700/?lang=ko\n'
            b'        E2E_FIXTURES: ${{ github.workspace }}/inputs/e2e-fixtures\n'
            b'        E2E_OUTPUT: ${{ github.workspace }}/evidence\n')
        url = b'        E2E_URL: http://127.0.0.1:7700/?lang=ko\n'
        self.assertEqual(raw.count(browser_env), 1)
        self.assertEqual(raw.count(url), 1)
        raw = raw.replace(browser_env, browser_env.replace(url, b'', 1), 1)
        start = raw.index('    - name: 실패한 비교의 제한된 실시간 숫자 prefix만 독립 재검증\n'.encode())
        end = raw.index(b'    if: github.event.repository.private == false\n  virtual-print-arm64:', start)
        block = raw[start:end]
        self.assertEqual(raw.count(block), 1)
        self.assertEqual(hashlib.sha256(raw[:start] + raw[end:]).hexdigest(),
            '5deed433be1ea3832decad22f3db33889e50f30cc862d6e62a86353bf3e12ff2')

    def test_inverse_rejects_missing_duplicate_scope_path_extra_key_and_unrelated_drift(self):
        from paired_live_workflow import without_live_prefix_addendum
        for kind in ('missing-admit', 'missing-upload', 'missing-both', 'duplicate', 'reorder',
                     'loose-admit', 'loose-upload', 'path', 'multiline-path', 'run', 'extra-env',
                     'extra-job', 'original-step'):
            changed = deepcopy(self.workflow)
            steps = changed['jobs']['virtual-print']['steps']
            if kind == 'missing-admit': del steps[-2]
            elif kind == 'missing-upload': steps.pop()
            elif kind == 'missing-both': del steps[-2:]
            elif kind == 'duplicate': steps.append(deepcopy(steps[-1]))
            elif kind == 'reorder': steps[-2], steps[-1] = steps[-1], steps[-2]
            elif kind == 'loose-admit': steps[-2]['if'] = FAILURE
            elif kind == 'loose-upload': steps[-1]['if'] = ADMIT
            elif kind == 'path': steps[-1]['with']['path'] = 'paired-private-attempts/'
            elif kind == 'multiline-path': steps[-1]['with']['path'] += '\npaired-private-attempts/'
            elif kind == 'run': steps[-2]['run'] += ' --unreviewed'
            elif kind == 'extra-env': steps[-2]['env'] = {'UNREVIEWED': 'synthetic'}
            elif kind == 'extra-job': changed['jobs']['unreviewed'] = deepcopy(changed['jobs']['virtual-print'])
            else: next(step for step in steps if step.get('id') == 'normal-print')['run'] += ' --unreviewed'
            with self.subTest(kind=kind), self.assertRaises(AssertionError):
                without_live_prefix_addendum(changed)


if __name__ == '__main__': unittest.main()
