"""Exact additive factory diagnostics never qualify failed acceptance."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import types
import unittest

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / '.github/workflows/office-suite.yml'
REVIEWED = REPO / 'suite/tests/reviewed_normal_workflow.py'
ORACLE = REPO / 'suite/tests/fixtures/writer-server-observer-normal-workflow.json'
CONTROLLER = REPO / 'suite/e2e/engine_factory_control.py'
START = '    - name: Observe original ARM factory RPC after failed acceptance (diagnostic only)\n'
IDS = ('arm-direct-factory-control', 'arm-direct-factory-control-evidence')
OLD_WORKFLOW_SHA = '28f1174514b559e3a3681ff4fbfa3fa080393388e2a3d3547af4834379a66bb8'
OLD_HELPER_SHA = 'a36932083f45647335bf674bc1d5bc4ddde39b9d9e5c40120cb9a5b88ef0b4d4'
ADAPTER_SHA = 'd1f5d1e6288d7c5cfe1bc6219027f4089059112a734f8e9af46542496ded7f5a'
TAIL_SHA = 'a9cf5f4c741a2aaaace926748440205d80bf563429126ea6e0d635aa8815ef9d'
ORIGINAL_ORACLE_SHA = 'af42f45cd2930ffa6d7f322a7b1e561bd199c1c8374897f33598785d19f5566f'
ORACLE_FIXTURE_SHA = '191eb38642ecdc5d885815cea9567c70cdd49c7950d325403e143db113b62e2c'
WRITER_FILE = '.work/suite-engine-factory-direct/runtime-public/writer-file.numeric.json'
WRITER_LINE = '          ' + WRITER_FILE + '\n'
MODEL_FILE = '.work/suite-engine-factory-direct/runtime-public/writer-model.numeric.json'
MODEL_LINE = '          ' + MODEL_FILE + '\n'
UPLOADS = (
    '.work/suite-engine-factory-direct/runtime-public/binding.numeric.json',
    '.work/suite-engine-factory-direct/runtime-public/receipt.numeric.json',
    '.work/suite-engine-factory-direct-runner-public/runner-start.numeric.json',
    '.work/suite-engine-factory-direct-runner-public/runner-terminal.numeric.json')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def normal(source):
    return source.split('jobs:\n', 1)[1].split('\n  writer-server-observer:', 1)[0]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GetOnly:
    def __init__(self, values):
        self.values = values
        self.names = []

    def get(self, name, default=None):
        self.names.append(name)
        return self.values.get(name, default)

    def __iter__(self):
        raise AssertionError('Environment iteration forbidden')

    def copy(self):
        raise AssertionError('Environment copy forbidden')

    def __repr__(self):
        raise AssertionError('Environment repr forbidden')


class Process:
    def __init__(self, *, code=0, timeouts=0):
        self.code = code
        self.timeouts = timeouts
        self.waits = []
        self.kills = 0

    def wait(self, timeout):
        self.waits.append(timeout)
        if len(self.waits) <= self.timeouts:
            raise subprocess.TimeoutExpired('SYNTHETIC', timeout)
        return self.code

    def kill(self):
        self.kills += 1


class DirectFactoryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.source = WORKFLOW.read_text()
        self.normal = normal(self.source)
        self.at = self.normal.index(START)
        self.prefix, self.tail = self.normal[:self.at], self.normal[self.at:]
        self.reviewed = load(REVIEWED, 'synthetic_factory_workflow_reviewed')

    def runner(self):
        code = self.tail.split("        @'\n", 1)[1].split("        '@ | python -I -B -\n", 1)[0]
        code = textwrap.dedent(code)
        module = types.ModuleType('synthetic_factory_runner')
        exec(compile(code, '<synthetic-factory-runner>', 'exec'), module.__dict__)
        return module, code

    def inverse(self):
        function = getattr(self.reviewed, '_without_direct_factory_control', None)
        self.assertTrue(callable(function), 'Missing exact direct-factory tail inverse')
        return function

    def test_exact_tail_restores_whole_previous_workflow_and_original_oracle(self):
        self.assertEqual(self.tail.count(WRITER_LINE), 1)
        self.assertEqual(self.source.count(MODEL_LINE), 1)
        self.assertIn(WRITER_LINE + MODEL_LINE, self.tail)
        before_model = self.source.replace(MODEL_LINE, '', 1)
        self.assertEqual(sha(before_model.encode()), 'a9a1dcebc814f68c4e8ea8e277d245f171c637db99cdcb84b3ccb544d6801d29')
        before_sdk = self.reviewed._without_native_sdk_reuse(before_model)
        self.assertEqual(sha(before_sdk.encode()), 'e671817e279280db99a60d7f321570da3b2c2eb30f06ea1b7c9e1f4eab759fe1')
        self.assertEqual(sha(before_sdk.replace(WRITER_LINE, '', 1).encode()),
                         '37d48966519843902721d552c534470c7dd63ccc4bfb97841c89561940f885fd')
        self.assertEqual(sha(self.tail.replace(MODEL_LINE, '', 1).replace(WRITER_LINE, '', 1).encode()), TAIL_SHA)
        previous = self.inverse()(self.normal)
        self.assertEqual(previous, self.prefix[:-1])
        restored = self.source.replace(self.normal, previous, 1)
        self.assertEqual(sha(self.reviewed._without_native_sdk_reuse(restored).encode()), OLD_WORKFLOW_SHA)
        self.assertEqual(sha(self.reviewed.original_normal_oracle_text(self.normal).encode()), ORIGINAL_ORACLE_SHA)
        self.assertEqual(sha(ORACLE.read_bytes()), ORACLE_FIXTURE_SHA)
        self.assertEqual(self.reviewed.FACTORY_MENU_OBSERVATION_SHA256,
            '2572ffc3a3c579b8c6eb76e89ce547055b583e54172ccedd491b19a79141cc3b')

    def test_model_receipt_must_be_the_exact_one_new_numeric_path_after_writer_file(self):
        for replacement in ('', MODEL_LINE * 2, MODEL_LINE.replace('public', 'private'),
                            MODEL_LINE.replace('writer-model.numeric.json', '*'),
                            MODEL_LINE.replace('writer-model', 'writer-file')):
            changed = self.normal.replace(MODEL_LINE, replacement, 1)
            with self.subTest(path=replacement), self.assertRaises(ValueError):
                self.inverse()(changed)
        with self.assertRaises(ValueError):
            self.inverse()(self.normal.replace(WRITER_LINE + MODEL_LINE, MODEL_LINE + WRITER_LINE, 1))

    def test_exact_inverse_rejects_scope_source_output_order_and_extra_edits(self):
        inverse = self.inverse()
        first, second = self.tail.split('    - name: Preserve only ARM direct factory numeric receipts\n', 1)
        second = '    - name: Preserve only ARM direct factory numeric receipts\n' + second
        mutations = (
            self.normal.replace(WRITER_LINE, '', 1),
            self.normal.replace(WRITER_LINE, WRITER_LINE * 2, 1),
            self.normal.replace(WRITER_FILE, '.work/suite-engine-factory-direct/runtime-private/'),
            self.normal.replace(WRITER_FILE, '.work/suite-engine-factory-direct/runtime-public/*'),
            self.normal.replace("steps.fixtures.outcome == 'failure'", "steps.fixtures.outcome == 'success'"),
            self.prefix + self.tail.replace('github.run_attempt == 1', 'github.run_attempt == 2', 1),
            self.prefix + self.tail.replace("'--expected-source-commit', source", "'--expected-source-commit', '0'", 1),
            self.prefix + self.tail.replace(UPLOADS[0], '.work/suite-engine-factory-direct/runtime-private/', 1),
            self.prefix + self.tail.replace('timeout-minutes: 12', 'timeout-minutes: 13', 1),
            self.prefix + self.tail.replace('stdout=subprocess.DEVNULL', 'stdout=subprocess.PIPE', 1),
            self.normal + self.tail,
            self.prefix + first,
            self.prefix + second + first,
            self.normal + '    - name: extra\n      run: exit 0\n',
            self.prefix[:-1] + self.tail,
        )
        # The original menu upload uses a YAML list, so alter its fixed first path explicitly.
        mutations += (self.prefix.replace('          .work/suite-arm-factory-menu-observation/observation.numeric.json',
            '          .work/private/', 1) + self.tail,)
        for index, changed in enumerate(mutations):
            self.assertNotEqual(changed, self.normal)
            with self.subTest(mutation=index), self.assertRaises(ValueError):
                inverse(changed)
        menu = self.prefix.index(self.reviewed.FACTORY_MENU_OBSERVATION_START)
        moved = self.prefix[:menu] + self.tail + self.prefix[menu:]
        with self.assertRaises(ValueError):
            inverse(moved)

    def test_unrelated_original_gate_is_preserved_for_the_immutable_oracle(self):
        changed = self.normal.replace('    timeout-minutes: 150\n', '    timeout-minutes: 151\n', 1)
        self.assertNotEqual(changed, self.normal)
        previous = self.inverse()(changed)
        self.assertIn('    timeout-minutes: 151\n', previous)
        self.assertNotEqual(sha(self.reviewed.original_normal_oracle_text(changed).encode()), ORIGINAL_ORACLE_SHA)

    def test_shared_inverse_only_adds_the_exact_reviewed_adapter(self):
        source = REVIEWED.read_text()
        marker = '\n\nDIRECT_FACTORY_CONTROL_START = '
        self.assertEqual(source.count(marker), 1)
        prefix, addition = source.split(marker, 1)
        addition = 'DIRECT_FACTORY_CONTROL_START = ' + addition
        start_model = addition.index('    # Undo only the adjacent Writer model path')
        begin = addition.index('    # The single supplemental path')
        self.assertLess(start_model, begin)
        self.assertEqual(sha(addition[start_model:begin].encode()), '081cef711318f212612eb2638fc8893059f8ed7dd814bc30c30d3cc2f50ba68c')
        addition = addition[:start_model]+addition[begin:]
        begin = start_model
        end = addition.index('    if (not prefix.endswith', begin)
        self.assertEqual(sha(addition[begin:end].encode()), '5372082c2ab6eec0edb9999cbc41cf05b29b21f38e92f80641c454a8336759b6')
        self.assertEqual(sha((addition[:begin]+addition[end:]).encode()), ADAPTER_SHA)
        call = '    normal = _without_direct_factory_control(normal)\n'
        self.assertEqual(prefix.count(call), 1)
        sdk = prefix[prefix.index('EXACT_SDK_VERIFY = '):prefix.index('CURRENT_PILLOW_INSTALL = ')]
        self.assertEqual(sha(sdk.encode()), '818796c49d78728d1979758cfe12ea156b4677ea9f11ca4810f3807847f39c32')
        sdk_call = '    normal = _without_native_sdk_reuse(normal)\n'
        self.assertEqual(prefix.count(sdk_call), 1)
        previous = prefix.replace(sdk, '', 1).replace(sdk_call, '', 1).replace(call, '', 1)
        self.assertEqual(sha(previous.encode()), OLD_HELPER_SHA)

    def test_conditions_require_failure_and_completed_owned_arm_controls(self):
        guard = re.search(r'^      if: "(.*)"$', self.tail, re.M).group(1)
        values = {'github.run_attempt': 1, 'github.repository': 'ATLKR/OpenGeul',
            'github.ref': 'refs/heads/work/opengeul-office-arm64', 'env.OPENGEUL_SUITE_RUN_MODE': 'acceptance',
            'matrix.architecture': 'arm64', 'steps.fixtures.outcome': 'failure',
            'steps.engine-branding-control-setup.outcome': 'success', 'steps.engine-branding-control-setup.outputs.ready': '1',
            'steps.engine-branding-control-collect-b.outputs.safe': '1',
            'steps.engine-branding-control-collect-u.outcome': 'success', 'steps.engine-branding-control-report.outcome': 'success'}
        def selected(changes=None, cancelled=False):
            current = values | (changes or {})
            expression = guard.replace('!cancelled()', repr(not cancelled)).replace(' && ', ' and ')
            for key in sorted(current, key=len, reverse=True):
                expression = expression.replace(key, repr(current[key]))
            tree = ast.parse(expression, mode='eval')
            self.assertTrue(all(isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Compare, ast.Eq, ast.Constant, ast.Load)) for node in ast.walk(tree)))
            return eval(compile(tree, '<synthetic-condition>', 'eval'), {'__builtins__': {}}, {})
        self.assertTrue(selected())
        self.assertFalse(selected(cancelled=True))
        for key, value in values.items():
            bad = 2 if type(value) is int else ('x64' if key == 'matrix.architecture' else 'SYNTHETIC_OTHER')
            with self.subTest(field=key):
                self.assertFalse(selected({key: bad}))
        for outcome in ('success', 'skipped', 'cancelled'):
            self.assertFalse(selected({'steps.fixtures.outcome': outcome}))

    def invoke(self, process, *, spawn_failure=False, values=None):
        runner, _ = self.runner()
        observed = GetOnly(values or {'GITHUB_SHA': 'a' * 40, 'GITHUB_RUN_ID': '17', 'GITHUB_RUN_ATTEMPT': '1',
            'PATH': 'SYNTHETIC_PATH', 'SystemRoot': 'SYNTHETIC_WINDOWS', 'SYNTHETIC_SECRET': 'SYNTHETIC_SENTINEL'})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / '.work').mkdir()
            calls = []
            def popen(argv, **kwargs):
                calls.append((argv, kwargs))
                self.assertFalse((root / '.work/suite-engine-factory-direct').exists())
                self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
                self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
                self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
                self.assertIs(kwargs['close_fds'], True)
                self.assertNotIn('SYNTHETIC_SECRET', kwargs['env'])
                if spawn_failure:
                    class NoFormat(Exception):
                        def __str__(self):
                            raise AssertionError('Exception formatting forbidden')
                        def __repr__(self):
                            raise AssertionError('Exception repr forbidden')
                    raise NoFormat()
                return process
            exit_code = runner.run(root, observed, popen)
            public = root / '.work/suite-engine-factory-direct-runner-public'
            start = json.loads((public / 'runner-start.numeric.json').read_bytes())
            terminal = json.loads((public / 'runner-terminal.numeric.json').read_bytes())
            for row in (start, terminal):
                self.assertTrue(all(type(value) is int or type(value) is list and all(type(item) is int for item in value) for value in row.values()))
                self.assertEqual((row['qualification'], row['acceptanceEligible'], row['authority'], row['mainCauseObserved']), (0, 0, 0, 0))
                self.assertEqual((row['controllerObservationCompletedKnown'], row['controllerObservationCompleted']), (0, 0))
            self.assertNotIn('SYNTHETIC_SECRET', observed.names)
            return exit_code, terminal, calls

    def test_numeric_runner_preserves_exit_without_main_cause_or_qualification(self):
        for code in (0, 1):
            with self.subTest(exit_code=code):
                process = Process(code=code)
                result, row, calls = self.invoke(process)
                self.assertEqual(result, int(code != 0))
                self.assertEqual((row['controllerExitKnown'], row['controllerExitCode'], row['directChildExitProved']), (1, code, 1))
                self.assertEqual(process.waits, [660])
                self.assertEqual(len(calls), 1)
                argv = calls[0][0]
                self.assertEqual(argv[1:4], ['-I', '-B', 'suite/e2e/engine_factory_control.py'])
                self.assertEqual(argv[argv.index('--expected-source-commit') + 1], 'a' * 40)
                self.assertEqual(argv[argv.index('--output-root') + 1], '.work/suite-engine-factory-direct')

    def test_timeout_retirement_is_bounded_and_unknown_exit_stays_unknown(self):
        for timeouts in (1, 2):
            with self.subTest(timeouts=timeouts):
                process = Process(code=1, timeouts=timeouts)
                result, row, _ = self.invoke(process)
                self.assertEqual(result, 1)
                self.assertEqual(process.waits, [660, 3])
                self.assertEqual(process.kills, 1)
                self.assertEqual((row['timedOut'], row['terminationRequested'], row['terminationReturned']), (1, 1, 1))
                self.assertEqual(row['controllerExitKnown'], int(timeouts == 1))
                self.assertEqual(row['directChildExitProved'], int(timeouts == 1))

    def test_early_failure_and_bad_identity_leave_numeric_terminal_without_launch(self):
        result, row, calls = self.invoke(Process(), spawn_failure=True)
        self.assertEqual((result, row['errorCode'], row['controllerExitKnown']), (1, 2, 0))
        self.assertEqual(len(calls), 1)
        result, row, calls = self.invoke(Process(), values={'GITHUB_SHA': 'not-a-commit', 'GITHUB_RUN_ID': '17', 'GITHUB_RUN_ATTEMPT': '1'})
        self.assertEqual((result, row['errorCode'], row['controllerExitKnown']), (1, 1, 0))
        self.assertEqual(calls, [])

    def test_literal_public_upload_and_child_io_never_publish_private_data(self):
        upload = self.tail.split('      id: arm-direct-factory-control-evidence\n', 1)[1]
        actual = upload.split('        path: |\n', 1)[1].split('        retention-days:', 1)[0]
        self.assertEqual(tuple(line.strip() for line in actual.splitlines()),
                         (*UPLOADS[:2], WRITER_FILE, MODEL_FILE, *UPLOADS[2:]))
        self.assertNotIn('*', actual)
        self.assertNotIn('runtime-private', upload)
        self.assertNotIn('include-hidden-files', upload)
        self.assertNotIn('continue-on-error', self.tail)
        self.assertNotIn('permissions:', self.tail)
        runner, code = self.runner()
        self.assertNotIn('communicate', code)
        self.assertNotIn('subprocess.PIPE', code)
        self.assertFalse(any(isinstance(node, ast.With) and any(isinstance(item.context_expr, ast.Call) and getattr(item.context_expr.func, 'attr', '') == 'Popen' for item in node.items) for node in ast.walk(ast.parse(code))))
        self.assertTrue(all('TOKEN' not in name and 'PASSWORD' not in name and 'SECRET' not in name for name in runner.ENV_NAMES))

    def test_workflow_cli_matches_current_controller_source_and_fixed_root(self):
        source = CONTROLLER.read_text()
        tree = ast.parse(source)
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        flags = {node.args[0].value for node in ast.walk(main) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'add_argument' and node.args and isinstance(node.args[0], ast.Constant)}
        self.assertTrue({'--run-direct-factory-diagnostic', '--expected-source-commit', '--run', '--output-root'} <= flags)
        self.assertIn("require(OUTPUT_ROOT==ROOT/'.work/suite-engine-factory-direct',15)", source)
        self.assertIn('if ARMED is not True:return 1', source)
        self.assertIn('CASE_SECONDS=30', source)
        self.assertIn('RESERVE_SECONDS=3', source)
        self.assertIn('TOTAL_SECONDS=600', source)


if __name__ == '__main__':
    unittest.main()
