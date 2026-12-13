import ast
import hashlib
import json
import textwrap
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
PUBLIC = '.work/suite-engine-service-init-public/receipt.numeric.json'
IDS = ('engine-service-init', 'engine-service-init-report', 'engine-service-init-upload')
SERVICE_START = '    - name: Observe contained ARM service boundaries without qualifying acceptance\n'


class SealedServiceDiagnosticTailTests(unittest.TestCase):
    def setUp(self):
        from suite.tests import reviewed_normal_workflow as reviewed
        from suite.tests.workflow_scope import suite_workflow_sections
        self.reviewed = reviewed
        self.source = (ROOT / '.github/workflows/office-suite.yml').read_text()
        self.normal = suite_workflow_sections(self.source)[1]
        raw = (ROOT / 'suite/tests/fixtures/writer-server-observer-normal-workflow.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '191eb38642ecdc5d885815cea9567c70cdd49c7950d325403e143db113b62e2c')
        self.golden = json.loads(raw)['normalJobTextSha256']
        self.assertEqual(self.normal.count(SERVICE_START), 1)
        at = self.normal.index(SERVICE_START)
        self.prefix, self.block = self.normal[:at], self.normal[at:]

    def inverse(self):
        function = getattr(self.reviewed, '_without_engine_service_init', None)
        self.assertTrue(callable(function), 'Missing sealed service-init tail inverse')
        return function

    def test_current_actual_workflow_matches_the_immutable_normal_oracle(self):
        try:
            original = self.reviewed.original_normal_oracle_text(self.normal)
        except ValueError:
            original = ''
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(), self.golden)

    def test_canonical_acceptance_reader_reaches_the_same_original_oracle(self):
        from suite.tests.workflow_scope import original_acceptance_source, suite_workflow_sections
        original = suite_workflow_sections(original_acceptance_source(self.source))[1]
        self.assertNotIn('engine-service-init', original)
        self.assertEqual(hashlib.sha256(self.reviewed.original_normal_oracle_text(original).encode()).hexdigest(),
                         self.golden)

    def test_exact_removal_restores_the_legacy_stock_tail_newline_and_seals(self):
        legacy = self.inverse()(self.normal)
        self.assertTrue(self.prefix.endswith('\n\n'))
        self.assertEqual(legacy, self.prefix[:-1])
        self.assertEqual(self.reviewed._without_engine_stock_control(self.normal),
                         self.reviewed._without_engine_stock_control(legacy))
        self.assertEqual(hashlib.sha256(self.reviewed.original_normal_oracle_text(legacy).encode()).hexdigest(),
                         self.golden)

    def test_changed_guard_script_path_timeout_source_report_and_action_are_rejected(self):
        inverse = self.inverse()
        variants = (
            ('attempt', 'github.run_attempt == 1', 'github.run_attempt == 2'),
            ('script', 'python -B suite/e2e/engine_service_init_diagnostic.py',
             'python -B suite/e2e/engine_smoke.py'),
            ('path', PUBLIC, '.work/suite-engine-service-init/private.json'),
            ('timeout', 'timeout-minutes: 11', 'timeout-minutes: 12'),
            ('source', '--source $env:GITHUB_SHA', "--source '0'"),
            ('report', 'diagnostic.validate_report(value)', 'pass'),
            ('action', 'actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02',
             'actions/upload-artifact@v4'))
        for label, before, after in variants:
            with self.subTest(mutation=label):
                changed = self.block.replace(before, after, 1)
                self.assertNotEqual(changed, self.block)
                with self.assertRaises(ValueError):
                    inverse(self.prefix + changed)

    def test_missing_duplicate_reordered_or_misplaced_steps_and_changed_stock_are_rejected(self):
        inverse = self.inverse()
        starts = [self.block.index('    - name: ' + title) for title in (
            'Observe contained ARM service boundaries without qualifying acceptance\n',
            'Validate only the closed ARM service boundary receipt\n',
            'Preserve only the closed ARM service boundary receipt\n')]
        parts = [self.block[starts[i]:starts[i + 1] if i < 2 else None] for i in range(3)]
        variants = (
            self.prefix,
            self.normal + self.block,
            self.prefix + parts[0] + parts[2] + parts[1],
            self.prefix + parts[0] + parts[2],
            self.prefix + '    - name: unreviewed\n      run: exit 0\n' + self.block,
            self.prefix[:-1] + self.block,
            self.prefix.replace('    - name: Preserve only the closed ARM stock diagnostic receipt\n',
                                '    - name: changed stock upload\n', 1) + self.block,
            self.prefix.replace('prepare --fetch-msi', 'prepare --unreviewed', 1) + self.block,
            self.normal + '    - name: extra\n      run: exit 0\n')
        for number, changed in enumerate(variants):
            with self.subTest(mutation=number), self.assertRaises(ValueError):
                inverse(changed)

    def test_unrelated_original_gate_mutation_cannot_cross_the_oracle(self):
        from suite.tests.workflow_scope import original_acceptance_source
        changed = self.source.replace('    timeout-minutes: 150\n', '    timeout-minutes: 151\n', 1)
        self.assertNotEqual(changed, self.source)
        with self.assertRaises(ValueError):
            original_acceptance_source(changed)


class ServiceDiagnosticWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load((ROOT / '.github/workflows/office-suite.yml').read_text())
        self.job = self.workflow['jobs']['windows-suite']
        self.steps = {step.get('id'): step for step in self.job['steps']}

    def test_diagnostic_is_after_original_controls_and_has_a_finite_limit(self):
        positions = {step.get('id'): index for index, step in enumerate(self.job['steps'])}
        self.assertTrue(all(name in positions for name in IDS))
        self.assertLess(positions['engine-stock-control-upload'], positions[IDS[0]])
        self.assertEqual(sorted(positions[name] for name in IDS), [positions[name] for name in IDS])
        self.assertEqual(self.job['timeout-minutes'], 150)
        self.assertLessEqual(self.steps[IDS[0]]['timeout-minutes'], 11)

    def test_execution_requires_the_owned_arm_branch_and_completed_controls(self):
        step = self.steps.get(IDS[0], {})
        guard = step.get('if', '')
        for clause in ("!cancelled()", "github.run_attempt == 1", "github.ref == 'refs/heads/work/opengeul-office-arm64'",
                       "env.OPENGEUL_SUITE_RUN_MODE == 'acceptance'", "matrix.architecture == 'arm64'",
                       "steps.engine-branding-control-report.outcome == 'success'",
                       "steps.engine-stock-control-s.outcome == 'skipped'",
                       "steps.engine-stock-control-collect.outcome == 'success'"):
            self.assertIn(clause, guard)
        self.assertNotIn('continue-on-error', step)
        self.assertIn('--run-service-init-diagnostic --source $env:GITHUB_SHA --run $env:GITHUB_RUN_ID', step.get('run', ''))

    def test_only_a_validated_single_numeric_file_is_published(self):
        report = self.steps.get(IDS[1], {})
        upload = self.steps.get(IDS[2], {})
        self.assertIn('validate_report', report.get('run', ''))
        self.assertIn("steps.engine-service-init-report.outcome == 'success'", upload.get('if', ''))
        self.assertEqual(upload.get('with', {}).get('path'), PUBLIC)
        self.assertEqual(upload.get('with', {}).get('if-no-files-found'), 'error')
        self.assertEqual(upload.get('uses'), 'actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02')
        for step in self.job['steps']:
            if 'upload-artifact' in step.get('uses', ''):
                self.assertNotIn('.work/suite-engine-service-init/', step.get('with', {}).get('path', ''))

    def test_report_reader_receives_an_absolute_public_receipt_path(self):
        script = self.steps[IDS[1]]['run'].split("@'\n", 1)[1].split("\n'@", 1)[0]
        calls = [node for node in ast.walk(ast.parse(textwrap.dedent(script)))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Name)
                 and node.func.value.id == 'diagnostic' and node.func.attr == 'read']
        self.assertEqual(len(calls), 1)
        expression = ast.Expression(calls[0].args[0])
        receipt = eval(compile(expression, '<receipt-path>', 'eval'), {'Path': Path})
        self.assertTrue(receipt.is_absolute())
        self.assertEqual(receipt, ROOT / PUBLIC)


if __name__ == '__main__':
    unittest.main()
