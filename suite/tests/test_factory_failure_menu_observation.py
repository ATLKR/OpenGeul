"""Observe an independent blank GUI without healing a failed engine gate."""
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest

from suite.tests.test_com_wait_workflow import step
from suite.tests import test_full_acceptance_restore
from suite.tests.test_calc_matrix_workflow import run_code
from suite.tests.workflow_scope import normal_suite_source, original_acceptance_source

ROOT = Path(__file__).resolve().parents[1]


def observation_step(name):
    source = normal_suite_source((ROOT.parent / '.github/workflows/office-suite.yml').read_text())
    found = [s for s in re.split(r'^    - name: ', source, flags=re.M)[1:]
        if '\n      id: ' + name + '\n' in s]
    assert len(found) == 1
    return found[0]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_full_acceptance_restore.FullAcceptanceRestoreTests()
        self.flow.setUp()

    def test_failed_factory_still_blocks_acceptance_but_allows_arm_blank_observation(self):
        diagnostic = observation_step('arm-factory-failure-menu-observation')
        outcomes = {'fixtures': 'failure'}
        self.assertFalse(self.flow.selected(step('native-menu-ui'), 'arm64', outcomes=outcomes, success=False))
        self.assertTrue(self.flow.selected(diagnostic, 'arm64', outcomes=outcomes, success=False))
        for architecture in ('x64', 'arm64'):
            for outcome in ('success', 'skipped', 'cancelled'):
                self.assertFalse(self.flow.selected(diagnostic, architecture,
                    outcomes={'fixtures': outcome}, success=False))
        self.assertFalse(self.flow.selected(diagnostic, 'x64', outcomes=outcomes, success=False))
        self.assertFalse(self.flow.selected(diagnostic, 'arm64', outcomes=outcomes, success=False, cancelled=True))
        for required in ('suite-unit-shell', 'source-engine', 'build', 'worker-runtime', 'readiness', 'native31-privacy-prepare'):
            for outcome in ('failure', 'skipped', 'cancelled'):
                self.assertFalse(self.flow.selected(diagnostic, 'arm64',
                    outcomes=outcomes | {required: outcome}, success=False))
        for mode in ('ime-mode-diagnostic', 'focus-diagnostic', 'reader-console-diagnostic', 'unknown'):
            self.assertFalse(self.flow.selected(diagnostic, 'arm64', outcomes=outcomes, success=False, mode=mode))
        for candidate in (step('final-zip-proof'), self.flow.steps[-1]):
            self.assertFalse(self.flow.selected(candidate, 'arm64', outcomes=outcomes, success=False))

    def test_observation_has_separate_outputs_and_preserves_its_failure(self):
        code = run_code(observation_step('arm-factory-failure-menu-observation'))
        self.assertIn('suite/e2e/factory_failure_menu_observation.py', code)
        self.assertIn('--output .work/suite-arm-factory-menu-observation', code)
        self.assertIn('--runtime-format "$env:SUITE_RUNTIME_FORMAT"', code)
        self.assertIn('if ($menuExit -ne 0)', code)
        self.assertIn('verify-suite.py', code)
        self.assertNotIn('continue-on-error', observation_step('arm-factory-failure-menu-observation'))
        upload = observation_step('arm-factory-failure-menu-evidence')
        self.assertIn('name: opengeul-suite-arm-factory-menu-diagnostic-', upload)
        self.assertIn('observation.numeric.json', upload)
        self.assertNotIn('path: .work/suite-native-menu/', upload)

    def test_an_observation_edit_cannot_disappear_from_the_original_oracle(self):
        source = (ROOT.parent / '.github/workflows/office-suite.yml').read_text()
        original_acceptance_source(source)
        block = observation_step('arm-factory-failure-menu-observation')
        mutated = block.replace("steps.fixtures.outcome == 'failure'", "steps.fixtures.outcome != 'success'", 1)
        self.assertNotEqual(block, mutated)
        with self.assertRaises(ValueError):
            original_acceptance_source(source.replace(block, mutated, 1))

    def test_independent_observation_preserves_the_entire_previous_job_prefix(self):
        from suite.tests.reviewed_normal_workflow import _without_factory_failure_menu_observation
        source = normal_suite_source((ROOT.parent / '.github/workflows/office-suite.yml').read_text())
        previous = _without_factory_failure_menu_observation(source)
        self.assertTrue(source.startswith(previous))


class EntryPointTests(unittest.TestCase):
    def load(self):
        file = ROOT / 'e2e/factory_failure_menu_observation.py'
        spec = importlib.util.spec_from_file_location('factory_failure_menu_observation_test', file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def invoke(self, menu_code):
        module = self.load()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); suite = root / 'suite'; suite.mkdir()
            output = root / 'evidence'; calls = []
            def menu(argv):
                calls.append(argv)
                return menu_code
            args = module.argument_parser().parse_args([
                '--suite', str(suite), '--output', str(output), '--architecture', 'arm64',
                '--runtime-format', 'source-built-zip', '--upstream-outcome', 'failure',
                '--run-id', '7', '--run-attempt', '1', '--source-commit', 'a' * 40])
            result = module.run(args, menu_main=menu)
            record = json.loads((output / 'observation.numeric.json').read_bytes())
            self.assertEqual(len(calls), 1)
            argv = calls[0]
            self.assertEqual(argv[-2:], ['--source-qualified-menu', 'arm64'])
            fixtures = Path(argv[argv.index('--fixtures') + 1])
            self.assertTrue(fixtures.is_dir())
            self.assertEqual(list(fixtures.iterdir()), [])
            self.assertEqual(fixtures.parent, output)
            self.assertNotEqual(Path(argv[argv.index('--output') + 1]), output)
            self.assertEqual(record['diagnosticOnly'], 1)
            self.assertEqual(record['acceptanceEligible'], 0)
            self.assertEqual(record['qualification'], 0)
            self.assertEqual(record['upstreamFailurePreserved'], 1)
            self.assertEqual(record['menuExitKnown'], 1)
            self.assertEqual(record['menuExitCode'], menu_code)
            self.assertTrue(all(type(v) is int or isinstance(v, list) for v in record.values()))
            return result

    def test_successful_menu_still_does_not_qualify_failed_factory(self):
        self.assertEqual(self.invoke(0), 0)

    def test_failed_menu_is_not_hidden(self):
        self.assertEqual(self.invoke(1), 1)


if __name__ == '__main__':
    unittest.main()
