"""Stock control reuses the original CLI and closed retirement evidence only."""
import contextlib
import ast
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import yaml

import test_engine_branding_control as fixture
from suite.tests.test_payload import pe

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / 'suite/scripts/engine-stock-control.py'
SOURCE, RUN = fixture.SOURCE, fixture.RUN


class StockControlTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.BrandingControlTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root = self.f.root
        lock = REPO / 'suite/config/runtime.arm64-baseline.lock.json'
        self.f.write(self.root / lock.relative_to(REPO), lock.read_bytes())
        self.msi = self.root / 'authenticated-stock.msi'
        self.f.write(self.msi, b'SYNTHETIC-AUTHENTICATION-BOUNDARY')

    def implementation(self):
        self.assertTrue(SCRIPT.is_file(), 'Missing optional stock diagnostic connector')
        spec = importlib.util.spec_from_file_location('stock_control_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def invoke(self, module, command, *extra):
        output = io.StringIO()
        with patch.object(module, 'ROOT', self.root), patch.object(module.control, 'ROOT', self.root), \
             patch.object(os, 'environ', dict(self.f.env)), contextlib.redirect_stdout(output), \
             contextlib.redirect_stderr(output):
            code = module.main([command, '--source-commit', SOURCE, '--run-id', str(RUN), *extra])
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertNotIn(fixture.PRIVATE, output.getvalue())
        return code

    def bu(self):
        module = self.f.implementation()
        with self.f.authenticated(module): self.assertEqual(self.f.invoke(module, 'prepare'), 0)
        for arm in ('B', 'U'):
            self.f.evidence(arm, failed=True)
            self.assertEqual(self.f.invoke(module, 'returned', '--arm', arm, '--exit-code', '1'), 0)
            self.assertEqual(self.f.invoke(module, 'collect', '--arm', arm), 0)
        self.assertIs(self.f.public_value()['safeToContinue'], False)

    def paths(self, module):
        with patch.object(module, 'ROOT', self.root), patch.object(module.control, 'ROOT', self.root):
            return module.layout(RUN)

    def extraction(self, module, archive, destination, *, architecture):
        self.assertEqual((archive, architecture), (self.msi, 'arm64'))
        runtime = destination.with_name(destination.name + '-runtime')
        for name in ('soffice.exe', 'soffice.bin', 'python.exe'):
            self.f.write(runtime / 'program' / name, pe(0xaa64))
        files = {}
        for name in module.control.prepare.crt_names('arm64'):
            raw = pe(0xaa64, dll=True)
            self.f.write(runtime / 'program' / name, raw)
            files['program/' + name] = dict(source='System64/' + name, size=len(raw),
                sha256=fixture.sha(raw), fileId='SYNTHETIC_' + name, cabinet='#SYNTHETIC')
        self.f.write(runtime / 'opengeul-msi-dependencies.json', dict(schemaVersion=1,
            architecture='arm64', inputMsiSha256=module.baseline.BASELINE_ASSET['sha256'],
            recovery='embedded-arm64-file-ids', files=files))
        return runtime

    @contextlib.contextmanager
    def authenticated(self, module):
        # Only the authenticated external MSI and Windows extraction are doubled.
        with patch.object(module.control.prepare, 'check_asset') as asset, \
             patch.object(module.control.prepare, 'extract_msi',
                side_effect=lambda *a, **k: self.extraction(module, *a, **k)) as extract:
            yield asset, extract

    def prepared(self):
        module = self.implementation(); self.bu()
        with self.authenticated(module) as (asset, extract):
            self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 0)
        expected = json.loads((self.root / module.baseline.BASELINE_SELECTOR).read_bytes())['runtime']
        self.assertEqual(asset.call_count, 2)
        self.assertTrue(all(call.args == (expected, self.msi) for call in asset.call_args_list))
        self.assertEqual(extract.call_count, 1)
        return module, self.paths(module)

    def evidence(self, paths, *, failed=True):
        rows = self.f.cases(paths['adapter'], failed)
        for row in rows:
            self.f.write(paths['evidence'] / ('engine-' + row['module'] + '.json'), row)
        self.f.write(paths['evidence'] / 'engine-failure-summary.json', fixture.smoke.failure_summary(rows))
        return rows

    def public(self, paths):
        return json.loads(paths['public'].read_bytes())

    def test_prepare_reuses_actual_msi_api_and_equal_length_unmodified_adapter(self):
        module, paths = self.prepared()
        value = self.public(paths)
        self.assertTrue(value['setupCompleted']); self.assertTrue(value['buQuiescenceValidated'])
        self.assertTrue(value['diagnosticIncomplete']); self.assertFalse(value['cleanupKnown'])
        b = self.f.adapter('B'); u = self.f.adapter('U'); s = paths['adapter']
        self.assertEqual(len(str(b).encode('utf-16-le')), len(str(s).encode('utf-16-le')))
        self.assertEqual(len(str(u).encode('utf-16-le')), len(str(s).encode('utf-16-le')))
        self.assertEqual(len(str(self.f.control / 'evidence-B').encode('utf-16-le')),
                         len(str(paths['evidence']).encode('utf-16-le')))
        self.assertEqual(self.f.hashes(b / 'worker'), self.f.hashes(s / 'worker'))
        self.assertEqual((b / 'suite-product.json').read_bytes(), (s / 'suite-product.json').read_bytes())
        self.assertEqual(self.f.hashes(paths['normalized']), self.f.hashes(s / 'Office'))
        self.assertFalse((s / 'Office/opengeul-branding.json').exists())
        self.assertEqual(value['entrySha256Words'], module.control.publisher.words(
            fixture.sha((REPO / 'suite/e2e/engine_smoke.py').read_bytes())))

    def test_prepare_rejects_incomplete_bu_before_asset_or_extraction(self):
        module = self.implementation(); self.bu()
        value = self.f.public_value(); value['diagnosticIncomplete'] = True
        self.f.write(self.f.public, value)
        with self.authenticated(module) as (asset, extract):
            self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 1)
        self.assertEqual((asset.call_count, extract.call_count), (0, 0))

    def test_bu_flags_cannot_replace_original_raw_retirement(self):
        module = self.implementation(); self.bu()
        raw = self.f.control / 'evidence-U/engine-writer.json'
        value = json.loads(raw.read_bytes()); value['engineCleanup']['forcedTermination'] = True
        self.f.write(raw, value)
        with self.authenticated(module) as (asset, extract):
            self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 1)
        self.assertEqual((asset.call_count, extract.call_count), (0, 0))

    def test_exact_baseline_and_actual_asset_validation_reject_changed_inputs(self):
        module = self.implementation(); self.bu()
        with patch.object(module.control.prepare, 'extract_msi') as extract:
            self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 1)
        self.assertEqual(extract.call_count, 0)
        # The real check_asset rejects this synthetic short MSI, without Windows.
        lock = self.root / 'suite/config/runtime.arm64-baseline.lock.json'
        value = json.loads(lock.read_bytes()); value['runtime']['version'] = 'different'
        self.f.write(lock, value)
        with self.assertRaises(ValueError): module.baseline.load_baseline(module.baseline.BASELINE_SELECTOR, self.root)

    def test_missing_return_marker_stays_incomplete_with_unknown_cleanup(self):
        module, paths = self.prepared(); self.evidence(paths)
        self.assertEqual(self.invoke(module, 'collect'), 0)
        value = self.public(paths)
        self.assertTrue(value['diagnosticIncomplete']); self.assertFalse(value['cleanupKnown'])
        self.assertFalse(value['controllerReturned']); self.assertFalse(value['ownedQuiescenceVerified'])
        self.assertEqual(value['cases'], [])

    def test_original_six_cases_and_nonforced_retirement_remain_diagnostic(self):
        module, paths = self.prepared(); self.evidence(paths)
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect'), 0)
        value = self.public(paths)
        self.assertEqual(len(value['cases']), 6); self.assertEqual(value['cases'][0]['statusCode'], 2)
        self.assertTrue(value['cleanupKnown']); self.assertTrue(value['ownedQuiescenceVerified'])
        self.assertFalse(value['diagnosticIncomplete'])
        for key in ('acceptanceEligible', 'guiVerified', 'fullEngineQualified',
                    'sourceAuthorityQualified', 'cppOnlyCausalityEstablished'):
            self.assertIs(value[key], False)
        self.assertNotIn(fixture.PRIVATE, paths['public'].read_text())

    def test_stock_pass_still_cannot_qualify_original_source_or_gui(self):
        module, paths = self.prepared(); self.evidence(paths, failed=False)
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '0'), 0)
        self.assertEqual(self.invoke(module, 'collect'), 0)
        value = self.public(paths)
        self.assertTrue(value['ownedQuiescenceVerified']); self.assertEqual(value['exitCode'], 0)
        self.assertIs(value['acceptanceEligible'], False); self.assertIs(value['fullEngineQualified'], False)

    def test_unmodified_original_cli_parses_stock_adapter_and_runs_all_six(self):
        module, paths = self.prepared()
        paths = dict(paths, adapter=paths['adapter'] / '..' / paths['adapter'].name)
        expected_adapter = paths['adapter'].resolve(strict=True)
        rows = self.f.cases(paths['adapter'], failed=True)
        output = io.StringIO()
        with patch.object(module.control.engine, 'run_case', side_effect=rows) as case, \
             patch('sys.argv', ['engine_smoke.py', '--suite', str(paths['adapter']),
                                '--output', str(paths['evidence'])]), contextlib.redirect_stdout(output):
            exit_code = module.control.engine.main()
        self.assertEqual(exit_code, 1)
        self.assertEqual([call.args[2] for call in case.call_args_list], list(module.control.MODULES))
        self.assertTrue(all(call.args[0] == expected_adapter and call.args[4] is False
                            for call in case.call_args_list))
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', str(exit_code)), 0)
        self.assertEqual(self.invoke(module, 'collect'), 0)
        self.assertTrue(self.public(paths)['ownedQuiescenceVerified'])

    def reject_projection(self, mutation):
        module = self.implementation(); self.bu()
        def extract(*args, **kwargs):
            runtime = self.extraction(module, *args, **kwargs)
            if mutation == 'native-pe': self.f.write(runtime / 'program/python.exe', pe(0x8664))
            else:
                path = runtime / 'opengeul-msi-dependencies.json'
                value = json.loads(path.read_bytes())
                if mutation == 'input-binding': value['inputMsiSha256'] = '0' * 64
                else: value['files']['program/foreign.dll'] = {}
                self.f.write(path, value)
            return runtime
        with patch.object(module.control.prepare, 'check_asset'), \
             patch.object(module.control.prepare, 'extract_msi', side_effect=extract):
            self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 1)
        value = self.public(self.paths(module))
        self.assertFalse(value['setupCompleted']); self.assertTrue(value['diagnosticIncomplete'])

    def test_stock_python_must_be_native_arm64(self):
        self.reject_projection('native-pe')

    def test_recovered_crt_must_bind_exact_official_msi(self):
        self.reject_projection('input-binding')

    def test_recovered_crt_family_must_remain_closed(self):
        self.reject_projection('unexpected-crt')

    def test_forced_retirement_never_becomes_known_quiescence(self):
        module, paths = self.prepared(); rows = self.evidence(paths)
        rows[0]['engineCleanup']['forcedTermination'] = True
        self.f.write(paths['evidence'] / 'engine-writer.json', rows[0])
        self.f.write(paths['evidence'] / 'engine-failure-summary.json', fixture.smoke.failure_summary(rows))
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect'), 0)
        value = self.public(paths)
        self.assertTrue(value['diagnosticIncomplete']); self.assertFalse(value['cleanupKnown'])

    def test_after_setup_worker_mutation_prevents_return_marker(self):
        module, paths = self.prepared()
        self.f.write(paths['adapter'] / 'worker/native.py', b'# altered\n')
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 1)
        self.assertFalse(paths['returned'].exists())

    def test_public_boolean_type_mutation_is_not_rewritten_by_return_or_collect(self):
        module, paths = self.prepared()
        value = self.public(paths); value['setupCompleted'] = 1
        self.f.write(paths['public'], value)
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 1)
        self.assertFalse(paths['returned'].exists())
        self.assertEqual(self.invoke(module, 'collect'), 1)
        self.assertIs(type(self.public(paths)['setupCompleted']), int)

    def test_return_domain_and_duplicate_marker_remain_closed(self):
        module, paths = self.prepared()
        for code in ('2', '-1', 'True'):
            self.assertEqual(self.invoke(module, 'returned', '--exit-code', code), 1)
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'returned', '--exit-code', '1'), 1)

    def test_public_closed_schema_rejects_authority_types_identifiers_and_oversize(self):
        module, paths = self.prepared(); value = self.public(paths)
        module.validate_public(fixture.canonical(value), SOURCE, RUN)
        changes = [('acceptanceEligible', True), ('guiVerified', True), ('fullEngineQualified', True),
                   ('cppOnlyCausalityEstablished', True), ('schemaVersion', True), ('pid', 1),
                   ('cleanupKnown', True), ('diagnosticIncomplete', False)]
        for key, replacement in changes:
            with self.subTest(key=key):
                bad = dict(value, **{key: replacement})
                with self.assertRaises(ValueError): module.validate_public(fixture.canonical(bad), SOURCE, RUN)
        with self.assertRaises(ValueError): module.validate_public(b' ' * 32769, SOURCE, RUN)

    def test_real_context_failure_and_unknown_arguments_are_sanitized(self):
        module = self.implementation()
        self.f.env['GITHUB_REPOSITORY'] = fixture.PRIVATE
        self.assertEqual(self.invoke(module, 'prepare', '--msi', str(self.msi)), 1)
        self.assertEqual(self.invoke(module, 'validate', '--unknown', fixture.PRIVATE), 1)

    def test_fetch_is_explicit_fixed_fresh_and_after_completed_bu(self):
        module = self.implementation(); self.bu(); paths = self.paths(module)
        self.msi = paths['control'] / 'inputs/official-arm64.msi'
        calls = []
        def download(asset, destination):
            calls.append(destination)
            self.assertEqual(destination, self.msi)
            self.assertTrue(destination.parent.is_dir()); self.assertFalse(destination.exists())
            self.assertFalse(destination.parent.is_symlink())
            self.assertTrue(self.f.public_value()['ownedQuiescenceVerified'])
            self.assertFalse(self.public(paths)['setupCompleted'])
            self.f.write(destination, b'SYNTHETIC-AUTHENTICATION-BOUNDARY')
            return destination
        with self.authenticated(module), patch.object(module.control.prepare, 'download_locked', side_effect=download):
            self.assertEqual(self.invoke(module, 'prepare', '--fetch-msi'), 0)
        self.assertEqual(calls, [self.msi]); self.assertTrue(self.public(paths)['setupCompleted'])

    def test_local_msi_and_fetch_are_mutually_exclusive(self):
        module = self.implementation()
        with patch.object(module.control.prepare, 'download_locked') as download:
            self.assertEqual(self.invoke(module, 'prepare', '--fetch-msi', '--msi', str(self.msi)), 1)
        self.assertEqual(download.call_count, 0)

    def test_incomplete_bu_rejects_fetch_before_network(self):
        module = self.implementation(); self.bu()
        value = self.f.public_value(); value['diagnosticIncomplete'] = True
        self.f.write(self.f.public, value)
        with patch.object(module.control.prepare, 'download_locked') as download:
            self.assertEqual(self.invoke(module, 'prepare', '--fetch-msi'), 1)
        self.assertEqual(download.call_count, 0)
        self.assertTrue(self.paths(module)['public'].is_file(), 'Missing fetch incomplete receipt')
        self.assertTrue(self.public(self.paths(module))['diagnosticIncomplete'])

    def test_changed_baseline_rejects_fetch_before_network(self):
        module = self.implementation(); self.bu()
        self.f.write(self.root / module.baseline.BASELINE_SELECTOR, b'{}')
        with patch.object(module.control.prepare, 'download_locked') as download:
            self.assertEqual(self.invoke(module, 'prepare', '--fetch-msi'), 1)
        self.assertEqual(download.call_count, 0)

    def test_fetch_rejects_existing_parent_without_network(self):
        module = self.implementation(); self.bu(); paths = self.paths(module)
        self.f.write(paths['control'] / 'inputs/retained', b'preserve')
        with patch.object(module.control.prepare, 'download_locked') as download:
            self.assertEqual(self.invoke(module, 'prepare', '--fetch-msi'), 1)
        self.assertEqual(download.call_count, 0)
        self.assertEqual((paths['control'] / 'inputs/retained').read_bytes(), b'preserve')


class StockWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.source = (REPO / '.github/workflows/office-suite.yml').read_text()
        self.job = yaml.safe_load(self.source)['jobs']['windows-suite']
        self.steps = [s for s in self.job['steps'] if str(s.get('id', '')).startswith('engine-stock-control-')]

    def gate(self, step, **changes):
        values = {'github.ref': 'refs/heads/work/opengeul-office-arm64',
            'env.OPENGEUL_SUITE_RUN_MODE': 'acceptance', 'matrix.architecture': 'arm64',
            'steps.engine-branding-control-report.outcome': 'success',
            'steps.engine-branding-control-collect-u.outcome': 'success',
            'steps.engine-stock-control-setup.outputs.ready': '1',
            'steps.engine-stock-control-setup.outcome': 'success',
            'steps.engine-stock-control-s.outcome': 'success',
            'steps.engine-stock-control-collect.outcome': 'success',
            'steps.engine-stock-control-report.outcome': 'success', 'cancelled': False}
        values.update(changes)
        text = step['if'].replace('cancelled()', repr(values.pop('cancelled')))
        for token in sorted(values, key=len, reverse=True): text = text.replace(token, repr(values[token]))
        tree = ast.parse(text.replace('&&', ' and ').replace('||', ' or ').replace('!', 'not ').strip(), mode='eval')
        def value(node):
            if isinstance(node, ast.Expression): return value(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (str, bool): return node.value
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not): return not value(node.operand)
            if isinstance(node, ast.BoolOp):
                parts = [value(x) for x in node.values]
                if isinstance(node.op, ast.And): return all(parts)
                if isinstance(node.op, ast.Or): return any(parts)
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
                return value(node.left) == value(node.comparators[0])
            raise AssertionError('Unknown workflow gate expression')
        return value(tree)

    def test_five_steps_preserve_original_prefix_jobs_and_budget(self):
        self.assertEqual(len(self.steps), 5, 'Missing exact five-step optional stock tail')
        from suite.tests.reviewed_normal_workflow import _without_engine_stock_control, _without_native_sdk_reuse
        from suite.tests.workflow_scope import suite_workflow_sections
        header, normal = suite_workflow_sections(self.source)
        original = _without_engine_stock_control(normal)
        old = _without_native_sdk_reuse(self.source.replace(normal, original, 1))
        self.assertEqual(hashlib.sha256(old.encode()).hexdigest(),
            '2d6c0f077edcaca6435dfe7f5f7beb9664a7ab52ef0ef9c970d7aab6f72db84e')
        self.assertEqual(self.job['timeout-minutes'], 150)
        self.assertEqual([s.get('timeout-minutes') for s in self.steps], [16, 16, 2, 2, 2])
        section = self.source[self.source.index('    - name: Prepare exact ARM stock engine control\n'):
                              self.source.index('\n  writer-server-observer:')]
        self.assertEqual(section.count('suite/e2e/engine_smoke.py --suite'), 1)
        self.assertIn('prepare --fetch-msi', section)
        self.assertIn('--exit-code $originalExit', section)
        self.assertNotIn('continue-on-error', section)
        self.assertIn("$receipt.diagnosticIncomplete -ceq $false", section)
        self.assertIn("$receipt.ownedQuiescenceVerified -ceq $true", section)

    def test_foreign_scope_cancel_and_incomplete_bu_never_start_stock(self):
        self.assertEqual(len(self.steps), 5)
        setup, run, collect, report, upload = self.steps
        self.assertTrue(self.gate(setup))
        for changes in ({'github.ref': 'refs/heads/main'}, {'matrix.architecture': 'x64'},
                        {'env.OPENGEUL_SUITE_RUN_MODE': 'diagnostic'}, {'cancelled': True},
                        {'steps.engine-branding-control-report.outcome': 'failure'},
                        {'steps.engine-branding-control-collect-u.outcome': 'failure'}):
            self.assertFalse(self.gate(setup, **changes))
        self.assertFalse(self.gate(run, **{'steps.engine-stock-control-setup.outputs.ready': '0'}))
        self.assertFalse(self.gate(run, **{'steps.engine-stock-control-setup.outcome': 'failure',
                                          'steps.engine-stock-control-setup.outputs.ready': '1'}))
        self.assertTrue(self.gate(collect, **{'steps.engine-stock-control-s.outcome': 'failure'}))
        self.assertFalse(self.gate(collect, **{'steps.engine-stock-control-s.outcome': 'cancelled'}))
        self.assertTrue(self.gate(report, **{'steps.engine-stock-control-setup.outcome': 'failure'}))
        self.assertTrue(self.gate(upload))
        self.assertFalse(self.gate(upload, **{'steps.engine-stock-control-report.outcome': 'failure'}))
        for step in self.steps: self.assertFalse(self.gate(step, cancelled=True))
        self.assertEqual(upload['with']['path'], '.work/suite-engine-stock-control-public/receipt.numeric.json')
        self.assertNotIn('*', upload['with']['path'])

    def test_stock_inverse_rejects_missing_duplicate_reorder_scope_extra_and_rehash(self):
        from suite.tests import reviewed_normal_workflow as reviewed
        from suite.tests.workflow_scope import suite_workflow_sections, original_acceptance_source
        inverse = getattr(reviewed, '_without_engine_stock_control', None)
        self.assertTrue(callable(inverse), 'Missing exact stock-tail inverse')
        _, normal = suite_workflow_sections(self.source)
        start = normal.index(reviewed.ENGINE_STOCK_CONTROL_START); block = normal[start:]
        first = block.index('    - name: Run original six-module CLI on the stock ARM control\n')
        third = block.index('    - name: Collect stock ARM control and require owned quiescence\n')
        variants = [normal[:start], normal + block, block + normal[:start],
            normal[:start] + block[:first] + block[third:] + block[first:third],
            normal[:start] + block.replace("matrix.architecture == 'arm64'", "matrix.architecture == 'x64'", 1),
            normal + '    - name: extra\n      run: exit 0\n',
            normal[:start] + block.replace('timeout-minutes: 16', 'timeout-minutes: 17', 1),
            normal[:start] + block.replace('receipt.numeric.json', 'private.log', 1)]
        for changed in variants:
            with self.subTest(), self.assertRaises(ValueError): inverse(changed)
        mutated_block = block.replace('timeout-minutes: 16', 'timeout-minutes: 17', 1)
        changed = self.source.replace(block, mutated_block, 1).replace('runner: windows-2025', 'runner: foreign', 1)
        with patch.object(reviewed, 'ENGINE_STOCK_CONTROL_SHA256', hashlib.sha256(mutated_block.encode()).hexdigest()):
            with self.assertRaises(ValueError): original_acceptance_source(changed)


if __name__ == '__main__':
    unittest.main()
