"""Synthetic entry-contract controls; authentication doubles grant no Full receipt."""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / 'suite/scripts/engine-branding-control.py'
SOURCE = 'a' * 40
RUN = 123
PRIVATE = 'SYNTHETIC_PRIVATE_BRANDING_CONTROL'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('branding_control_fixture_smoke', REPO / 'suite/e2e/engine_smoke.py')
publisher = load('branding_control_fixture_publisher', REPO / 'suite/scripts/publish-engine-failure-summary.py')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class BrandingControlTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = dict(GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Windows',
            GITHUB_REPOSITORY='ATLKR/OpenGeul', GITHUB_JOB='windows-suite', GITHUB_SHA=SOURCE,
            GITHUB_RUN_ID=str(RUN), GITHUB_RUN_ATTEMPT='1')
        self.unbranded = self.root / '.work/office-suite/source-engine-runtime'
        label = f'{RUN}-arm64-1 휴대용 검증'
        self.branded = self.root / '.work/suite-portable' / label / 'OpenGeul Office 복구 검증'
        self.portable = self.root / '.work/suite-portable' / (label + '.receipt.json')
        self.control = self.root / '.work/suite-engine-branding-control'
        self.public = self.root / '.work/suite-engine-branding-control-public/receipt.numeric.json'
        self.runtime = dict(format='source-built-zip', fixtureMarker='SYNTHETIC-AUTH-DOUBLE-ONLY')
        self.proof = dict(sourcePin=dict(coreCommit='b' * 40))
        self.write(self.root / 'suite/config/runtime.arm64.lock.json',
                   dict(architecture='arm64', runtime=self.runtime))
        for name, data in {'program/soffice.exe': b'SYNTHETIC', 'program/soffice.bin': b'SYNTHETIC',
                           'program/python.exe': b'SYNTHETIC', 'program/bootstrap.ini': b'original',
                           'opengeul-source-build.json': canonical(self.proof)}.items():
            self.write(self.unbranded / name, data)
        shutil.copytree(self.unbranded, self.branded / 'Office')
        self.write(self.branded / 'Office/program/bootstrap.ini', b'branded')
        original = self.hashes(self.unbranded)
        branding = dict(inputTreeSha256=sha(canonical(original)),
            modifiedFiles={'program/bootstrap.ini': dict(beforeSha256=original['program/bootstrap.ini'],
                                                        sha256=sha(b'branded'))})
        self.write(self.branded / 'runtime-branding.json', branding)
        self.write(self.branded / 'Office/opengeul-branding.json', branding)
        self.write(self.branded / 'suite-provenance.json',
                   dict(sourceCommit=SOURCE, architecture='arm64', runtime=self.runtime))
        self.write(self.branded / 'suite-product.json', dict(schemaVersion=1, modules={
            name: dict(factory=factory) for name, factory in smoke.FACTORIES.items()}))
        for name in ('native.py', 'native_windows.py', 'session.py'):
            self.write(self.branded / 'worker' / name, b'# synthetic worker\n')
        self.write(self.branded / 'suite-inventory.json', dict(schemaVersion=1, architecture='arm64', files={}))
        archive = self.branded / 'Sources/OpenGeul-Office-source.zip'
        archive.parent.mkdir(parents=True)
        with zipfile.ZipFile(archive, 'w') as zipped:
            zipped.writestr('suite/e2e/engine_smoke.py', (REPO / 'suite/e2e/engine_smoke.py').read_bytes())
        self.write(self.portable, dict(schemaVersion=1, kind='portable-package-file-check',
            sourceCommit=SOURCE, architecture='arm64', repairedRoot=str(self.branded),
            passed=True, archiveInventoryMatched=True, relocationVerified=True,
            sameVersionCoexistenceVerified=True, corruptionDetected=True, repairVerified=True,
            updateVerified=False, guiVerified=False, existingHwpPreserved=dict(passed=True)))
        self.first = self.root / '.work/suite-engine/engine-failure-summary.json'
        self.set_first(True)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical(value) if isinstance(value, (dict, list)) else value)

    def hashes(self, root):
        return {p.relative_to(root).as_posix(): sha(p.read_bytes()) for p in sorted(root.rglob('*')) if p.is_file()}

    def cases(self, adapter, failed=True):
        rows = []
        for index, module in enumerate(smoke.FILES):
            bad = failed and module == 'writer'
            member = dict(pid=10 + index, creationTime=100 + index, handleValue=200 + index,
                image=str(adapter / 'Office/program/soffice.bin'), alive=True, waitResult=258,
                exitCode=259, exitCodeHex='0x00000103', getExitCodeProcessResult=True)
            final = dict(member, alive=False, waitResult=0, exitCode=0, exitCodeHex='0x00000000')
            errors = [dict(stage=stage, type='com.sun.star.lang.DisposedException', message=PRIVATE)
                      for stage in ('fixture desktop lifetime release', 'desktop termination')] if bad else []
            cleanup = dict(schemaVersion=1, kind='owned-engine-job-cleanup', expectedEngineImage=member['image'],
                gracefulQualified=not bad, forcedTermination=False, jobEmptyVerified=True,
                launcherExitCode=0, finalJobPids=[], initialMembers=[member], finalMembers=[final],
                errors=errors, snapshots=[dict(phase='fixture-before-first-load', members=[member]),
                    dict(phase='before-desktop-termination', members=[member]),
                    dict(phase='graceful', members=[final])])
            row = dict(module=module, status='failed' if bad else 'passed', fixture=PRIVATE,
                       failureStage='load-factory' if bad else None, finalizationFailures=[], engineCleanup=cleanup)
            if bad:
                row.update(error=dict(type='com.sun.star.lang.DisposedException', message=PRIVATE, traceback=PRIVATE),
                           cleanupErrors=[PRIVATE] * len(errors))
            rows.append(row)
        return rows

    def set_first(self, failed):
        raw = canonical(smoke.failure_summary(self.cases(self.branded, failed)))
        self.write(self.first, raw)
        binding = publisher.binding(self.env, 'arm64', 1, raw)
        self.write(self.root / '.work/suite-engine-summary-first/binding.numeric.json', binding)

    def implementation(self):
        self.assertTrue(SCRIPT.is_file(), 'Missing bounded branding control entrypoint')
        return load('engine_branding_control_under_test', SCRIPT)

    @contextlib.contextmanager
    def authenticated(self, module):
        # Partial fixture objects are intentionally rejected without these boundary doubles.
        with patch.object(module.prepare, 'validate_source_build_receipt', return_value=self.proof) as receipt, \
             patch.object(module.prepare, 'validate_source_build_runtime') as runtime, \
             patch.object(module.payload, 'verify_payload') as payload:
            yield receipt, runtime, payload

    def invoke(self, module, command, *extra):
        output = io.StringIO()
        with patch.object(module, 'ROOT', self.root), patch.object(os, 'environ', dict(self.env)), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = module.main([command, '--run-id', str(RUN), '--source-commit', SOURCE, *extra])
        self.assertNotIn(PRIVATE, output.getvalue())
        self.assertNotIn(str(self.root), output.getvalue())
        return code

    def adapter(self, arm):
        return self.control / (arm + '000 휴대용 검증')

    def evidence(self, arm, *, failed):
        rows = self.cases(self.adapter(arm), failed)
        output = self.control / ('evidence-' + arm)
        for row in rows:
            self.write(output / ('engine-' + row['module'] + '.json'), row)
        self.write(output / 'engine-failure-summary.json', smoke.failure_summary(rows))
        return rows

    def public_value(self):
        return json.loads(self.public.read_bytes())

    def factory_evidence(self, arm):
        rows = self.evidence(arm, failed=True)
        cleanup = rows[0]['engineCleanup']
        cleanup['fixtureDesktopLifetime'] = dict(schemaVersion=1,
            kind='owned-generated-fixture-desktop-lifetime', scope='explicit-run-case-fixture',
            registration='returned', removal='raised', active=False, callbackFault=False,
            unexpectedTermination=False, omittedEvents=0, events=[])
        cleanup['factoryLoadFailure'] = dict(schemaVersion=1, rpcBoundaryCode=1, selectionCode=1,
            acceptanceEligible=False, stateReadsAtomic=False, pid=10, creationTime=100,
            handleValue=200, apiCode=3, waitBefore=258, exitApiSucceeded=True, exitCode=0, waitAfter=258)
        self.write_factory_evidence(arm, rows)
        return rows

    def write_factory_evidence(self, arm, rows):
        output = self.control / ('evidence-' + arm)
        for row in rows:
            self.write(output / ('engine-' + row['module'] + '.json'), row)
        self.write(output / 'engine-failure-summary.json', smoke.failure_summary(rows))

    def collected_factory(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.factory_evidence('B')
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        value = self.public_value()
        self.assertEqual(value['schemaVersion'], 2, 'Factory RPC observations need their own closed report version')
        self.assertIn('factoryLoadFailure', value['bCases'][0])
        return module, value

    def expected_factory(self, **changes):
        # Hand-derived: Wait258/exit0/Wait258 is sequential evidence, not atomic death.
        value = dict(observationCode=3, rpcBoundaryCode=1, selectionCode=1, ownerGenerationMatched=1,
            apiCode=3, waitBeforeKnown=1, waitBefore=258, exitApiSucceededCode=2,
            exitCodeKnown=1, exitCode=0, waitAfterKnown=1, waitAfter=258,
            stateReadsAtomic=0, acceptanceEligible=0)
        return dict(value, **changes)

    def test_factory_rpc_numbers_survive_b_and_u_without_owner_identifiers_or_atomic_death_claim(self):
        module, value = self.collected_factory()
        self.assertEqual(value['bCases'][0]['factoryLoadFailure'], self.expected_factory())
        self.assertEqual(value['bCases'][0]['statusCode'], 2)
        self.assertIs(value['safeToContinue'], True)
        self.factory_evidence('U')
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'U', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'U'), 0)
        value = self.public_value()
        self.assertEqual(value['uCases'][0]['factoryLoadFailure'], self.expected_factory())
        self.assertIs(value['diagnosticIncomplete'], False)
        self.assertIs(value['acceptanceEligible'], False)
        for cases in (value['bCases'], value['uCases']):
            for case in cases:
                packet = case['factoryLoadFailure']
                self.assertTrue(all(type(number) is int for number in packet.values()))
                self.assertFalse({'pid', 'hwnd', 'creationTime', 'handleValue', 'message', 'image'} & set(packet))
        self.assertNotIn(PRIVATE, self.public.read_text())
        self.assertEqual(self.invoke(module, 'validate'), 0)

    def test_factory_missing_null_unselected_and_incomplete_reads_preserve_distinct_unknown_states(self):
        module = self.implementation()
        rows = self.factory_evidence('B')
        summary = publisher.validate_bytes(canonical(smoke.failure_summary(rows)))
        original = summary['cases'][0]['cleanup']['originalEngine']
        packet = original['factoryLoadFailure']
        empty = dict(observationCode=0, rpcBoundaryCode=0, selectionCode=0, ownerGenerationMatched=0,
            apiCode=0, waitBeforeKnown=0, waitBefore=0, exitApiSucceededCode=0,
            exitCodeKnown=0, exitCode=0, waitAfterKnown=0, waitAfter=0,
            stateReadsAtomic=0, acceptanceEligible=0)
        variations = [(None, empty),
            ({key: value for key, value in original.items() if key != 'factoryLoadFailure'}, dict(empty, observationCode=1)),
            (dict(original, factoryLoadFailure=None), dict(empty, observationCode=2))]
        for selection in (0, 2):
            raw = dict(packet, selectionCode=selection, pid=None, creationTime=None, handleValue=None,
                apiCode=0, waitBefore=None, exitApiSucceeded=None, exitCode=None, waitAfter=None)
            variations.append((dict(original, factoryLoadFailure=raw), dict(empty,
                observationCode=3, rpcBoundaryCode=1, selectionCode=selection)))
        for raw, expected in (
            (dict(packet, apiCode=0, waitBefore=None, exitApiSucceeded=None, exitCode=None, waitAfter=None),
             dict(empty, observationCode=3, rpcBoundaryCode=1, selectionCode=1, ownerGenerationMatched=1)),
            (dict(packet, apiCode=1, waitBefore=0xffffffff, exitApiSucceeded=None, exitCode=None, waitAfter=None),
             dict(empty, observationCode=3, rpcBoundaryCode=1, selectionCode=1, ownerGenerationMatched=1,
                  apiCode=1, waitBeforeKnown=1, waitBefore=0xffffffff)),
            (dict(packet, apiCode=2, exitApiSucceeded=False, exitCode=None, waitAfter=None),
             self.expected_factory(apiCode=2, exitApiSucceededCode=1, exitCodeKnown=0, waitAfterKnown=0, waitAfter=0)),
            (dict(packet, waitAfter=None), self.expected_factory(waitAfterKnown=0, waitAfter=0)),
            (dict(packet, waitBefore=0, waitAfter=0), self.expected_factory(waitBefore=0, waitAfter=0))):
            variations.append((dict(original, factoryLoadFailure=raw), expected))
        for index, (owner, expected) in enumerate(variations):
            with self.subTest(observation=index):
                candidate = copy.deepcopy(summary); candidate['cases'][0]['cleanup']['originalEngine'] = owner
                publisher.validate_bytes(canonical(candidate))
                projected = module.numeric_cases(candidate)[0]
                self.assertIn('factoryLoadFailure', projected)
                self.assertEqual(projected['factoryLoadFailure'], expected)

    def test_factory_foreign_owner_is_rejected_before_collection_can_enable_u(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        rows = self.factory_evidence('B')
        summary = smoke.failure_summary(rows)
        summary['cases'][0]['cleanup']['originalEngine']['factoryLoadFailure']['creationTime'] += 1
        self.write(self.control / 'evidence-B/engine-failure-summary.json', summary)
        with self.assertRaises(ValueError): publisher.validate_bytes(canonical(summary))
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        value = self.public_value()
        self.assertIs(value['safeToContinue'], False)
        self.assertIs(value['diagnosticIncomplete'], True)
        self.assertEqual(value['bCases'], [])

    def test_schema2_factory_packet_rejects_legacy_shape_identifiers_types_and_false_knownness(self):
        module, value = self.collected_factory()
        legacy = copy.deepcopy(value); legacy['schemaVersion'] = 1
        for case in legacy['bCases']: del case['factoryLoadFailure']
        with self.assertRaises(ValueError): module.validate_public(canonical(legacy), SOURCE, RUN)
        mutations = ({'observationCode': 0}, {'ownerGenerationMatched': 0}, {'stateReadsAtomic': 1},
            {'acceptanceEligible': 1}, {'pid': 10}, {'waitBeforeKnown': True}, {'waitBeforeKnown': 0},
            {'waitBefore': -1}, {'waitAfter': 2**32}, {'exitApiSucceededCode': 0}, {'exitCodeKnown': 0})
        for change in mutations:
            with self.subTest(fields=tuple(change)):
                candidate = copy.deepcopy(value); candidate['bCases'][0]['factoryLoadFailure'].update(change)
                with self.assertRaises(ValueError): module.validate_public(canonical(candidate), SOURCE, RUN)
        for name in ('acceptanceEligible', 'fullEngineQualified', 'guiVerified', 'sourceAuthorityQualified'):
            candidate = copy.deepcopy(value); candidate[name] = True
            with self.assertRaises(ValueError): module.validate_public(canonical(candidate), SOURCE, RUN)
        with self.assertRaises(ValueError): module.validate_public(canonical(value) + b' ' * 32768, SOURCE, RUN)

    def test_factory_observation_never_relaxes_forced_termination_guard(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        rows = self.factory_evidence('B')
        rows[0]['engineCleanup']['forcedTermination'] = True
        self.write_factory_evidence('B', rows)
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        value = self.public_value()
        self.assertEqual(value['schemaVersion'], 2)
        self.assertEqual(value['bCases'][0]['factoryLoadFailure'], self.expected_factory())
        self.assertIs(value['safeToContinue'], False)
        self.assertIs(value['ownedQuiescenceVerified'], False)
        self.assertIs(value['diagnosticIncomplete'], True)

    def test_real_prepare_entry_copies_bound_adapters_without_execution(self):
        module = self.implementation()
        before = self.hashes(self.unbranded), self.hashes(self.branded)
        with self.authenticated(module) as guards:
            self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.assertTrue(all(guard.called for guard in guards))
        self.assertEqual(self.hashes(self.unbranded), self.hashes(self.adapter('U') / 'Office'))
        self.assertEqual(self.hashes(self.branded / 'Office'), self.hashes(self.adapter('B') / 'Office'))
        self.assertEqual(before, (self.hashes(self.unbranded), self.hashes(self.branded)))
        self.assertEqual(len(str(self.adapter('B'))), len(str(self.adapter('U'))))
        value = self.public_value()
        self.assertIs(value['setupCompleted'], True)
        self.assertIs(value['diagnosticIncomplete'], True)
        self.assertIs(value['acceptanceEligible'], False)
        self.assertIs(value['bControllerReturned'], False)

    def test_non_target_summary_skips_without_authentication_or_adapters(self):
        module = self.implementation(); self.set_first(False)
        with self.authenticated(module) as guards:
            self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.assertFalse(any(guard.called for guard in guards))
        self.assertFalse(self.control.exists())
        self.assertIs(self.public_value()['applicable'], False)

    def test_real_authentication_rejects_partial_fixture_before_copy(self):
        module = self.implementation()
        self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_wrong_declared_summary_binding_is_rejected(self):
        module = self.implementation()
        path = self.root / '.work/suite-engine-summary-first/binding.numeric.json'
        value = json.loads(path.read_bytes()); value['runId'] += 1; self.write(path, value)
        with self.authenticated(module):
            self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_boolean_binding_alias_is_not_an_exact_declared_integer(self):
        module = self.implementation()
        path = self.root / '.work/suite-engine-summary-first/binding.numeric.json'
        value = json.loads(path.read_bytes()); value['summaryValidated'] = True; self.write(path, value)
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_unbranded_tamper_and_extra_branded_file_reject_before_copy(self):
        module = self.implementation()
        self.write(self.unbranded / 'program/soffice.bin', b'TAMPER')
        with self.authenticated(module):
            self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_unapproved_branded_extra_rejects_even_with_authentication_double(self):
        module = self.implementation()
        self.write(self.branded / 'Office/program/extra.dll', b'EXTRA')
        with self.authenticated(module):
            self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_hardlinked_input_is_rejected(self):
        module = self.implementation()
        os.link(self.unbranded / 'program/soffice.bin', self.root / 'external-link')
        with self.authenticated(module):
            self.assertEqual(self.invoke(module, 'prepare'), 1)
        self.assertFalse(self.adapter('B').exists())

    def test_missing_return_never_authorizes_u_or_claims_cleanup(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        value = self.public_value()
        self.assertIs(value['safeToContinue'], False)
        self.assertIs(value['ownedQuiescenceVerified'], False)
        self.assertIs(value['diagnosticIncomplete'], True)

    def test_original_six_case_results_and_real_members_allow_b_then_u(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.evidence('B', failed=True)
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        self.assertIs(self.public_value()['safeToContinue'], True)
        self.evidence('U', failed=False)
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'U', '--exit-code', '0'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'U'), 0)
        value = self.public_value()
        self.assertIs(value['diagnosticIncomplete'], False)
        self.assertIs(value['ownedQuiescenceVerified'], True)
        self.assertIs(value['acceptanceEligible'], False)
        self.assertEqual(value['bCases'][0]['statusCode'], 2)
        self.assertEqual(value['uCases'][0]['statusCode'], 1)
        self.assertNotIn(PRIVATE, self.public.read_text())
        self.assertEqual(self.invoke(module, 'validate'), 0)

    def test_changed_final_generation_or_live_member_blocks_u(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        rows = self.evidence('B', failed=True)
        rows[0]['engineCleanup']['finalMembers'][0]['creationTime'] += 1
        self.write(self.control / 'evidence-B/engine-writer.json', rows[0])
        self.write(self.control / 'evidence-B/engine-failure-summary.json', smoke.failure_summary(rows))
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        self.assertIs(self.public_value()['safeToContinue'], False)
        self.assertIs(self.public_value()['diagnosticIncomplete'], True)

    def test_adapter_mutation_is_not_reclassified_as_control_success(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.evidence('B', failed=True)
        self.write(self.adapter('B') / 'Office/program/bootstrap.ini', b'MUTATED')
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'B', '--exit-code', '1'), 0)
        self.assertEqual(self.invoke(module, 'collect', '--arm', 'B'), 0)
        self.assertIs(self.public_value()['safeToContinue'], False)

    def test_u_return_is_rejected_before_b_proves_quiescence(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.assertEqual(self.invoke(module, 'returned', '--arm', 'U', '--exit-code', '0'), 1)
        self.assertIs(self.public_value()['uControllerReturned'], False)

    def test_synthetic_environment_replaces_mapping_without_read_copy_or_iteration(self):
        module = self.implementation()
        touched = []
        class UnreadEnvironment(dict):
            def forbidden(self, *args, **kwargs):
                touched.append(1)
                raise AssertionError('Original environment must remain unread')
            copy = __iter__ = keys = items = values = __getitem__ = get = forbidden
        with self.authenticated(module), patch.object(os, 'environ', UnreadEnvironment()):
            self.assertEqual(self.invoke(module, 'prepare'), 0)
        self.assertEqual(touched, [])

    def test_public_receipt_cannot_claim_quiescence_without_six_original_cases(self):
        module = self.implementation()
        with self.authenticated(module): self.assertEqual(self.invoke(module, 'prepare'), 0)
        value = self.public_value()
        value.update(safeToContinue=True, bControllerReturned=True, bExitCode=1,
                     bSummaryValidated=True, bQuiescent=True)
        with self.assertRaises(ValueError): module.validate_public(canonical(value), SOURCE, RUN)
        value = self.public_value(); value['ownedQuiescenceVerified'] = True
        with self.assertRaises(ValueError): module.validate_public(canonical(value), SOURCE, RUN)

    def test_public_source_words_require_exact_integers(self):
        module = self.implementation()
        source = '00000001' + 'a' * 32
        value = module.base(source, RUN); value['sourceCommitWords'][0] = True
        with self.assertRaises(ValueError): module.validate_public(canonical(value), source, RUN)

    def test_workflow_appends_only_original_cli_controls_after_normal_gates(self):
        workflow = (REPO / '.github/workflows/office-suite.yml').read_text()
        from suite.tests.reviewed_normal_workflow import _without_engine_stock_control
        from suite.tests.workflow_scope import suite_workflow_sections
        _, normal = suite_workflow_sections(workflow)
        if 'engine-stock-control' in normal:
            workflow = workflow.replace(normal, _without_engine_stock_control(normal), 1)
        self.assertIn('    - name: Prepare exact ARM engine branding controls', workflow)
        start = workflow.index('    - name: Prepare exact ARM engine branding controls')
        end = workflow.index('\n  writer-server-observer:', start)
        section = workflow[start:end]
        self.assertLess(workflow.index('    - name: Preserve only the closed bundled Clang numeric observation'), start)
        for name in ('engine-branding-control-setup', 'engine-branding-control-b',
                     'engine-branding-control-collect-b', 'engine-branding-control-u',
                     'engine-branding-control-collect-u', 'engine-branding-control-report'):
            self.assertIn('id: ' + name, section)
        self.assertEqual(section.count('suite/e2e/engine_smoke.py --suite'), 2)
        self.assertEqual(section.count('timeout-minutes: 16'), 3)
        self.assertIn("steps.fixtures.outcome == 'failure'", section)
        self.assertIn("steps.engine-summary-first-validation.outcome == 'success'", section)
        self.assertIn("steps.engine-branding-control-collect-b.outputs.safe == '1'", section)
        self.assertIn('engine-branding-control-public/receipt.numeric.json', section)
        self.assertNotIn('continue-on-error', section)
        self.assertNotIn('runtime_override', section)

    def test_reviewed_control_tail_restores_the_independent_original_oracle(self):
        from suite.tests import reviewed_normal_workflow as reviewed
        from suite.tests.workflow_scope import suite_workflow_sections
        normalizer = getattr(reviewed, '_without_engine_branding_control', None)
        self.assertTrue(callable(normalizer), 'Missing exact reviewed control-tail normalizer')
        workflow = (REPO / '.github/workflows/office-suite.yml').read_text()
        _, normal = suite_workflow_sections(workflow)
        original = reviewed.original_normal_oracle_text(normalizer(normal))
        self.assertEqual(sha(original.encode()), 'af42f45cd2930ffa6d7f322a7b1e561bd199c1c8374897f33598785d19f5566f')

    def test_control_tail_mutations_missing_duplicate_moved_and_scope_changes_reject(self):
        from suite.tests import reviewed_normal_workflow as reviewed
        from suite.tests.workflow_scope import suite_workflow_sections
        normalizer = getattr(reviewed, '_without_engine_branding_control', None)
        self.assertTrue(callable(normalizer), 'Missing exact reviewed control-tail normalizer')
        _, normal = suite_workflow_sections((REPO / '.github/workflows/office-suite.yml').read_text())
        start = normal.index('    - name: Prepare exact ARM engine branding controls\n')
        block = normal[start:]
        second = block.index('    - name: Run original six-module CLI on the branded ARM control\n')
        third = block.index('    - name: Collect branded ARM control and require owned quiescence\n')
        variants = [normal[:start], normal + block, block + normal[:start],
            normal[:start] + block[:second] + block[third:],
            normal[:start] + block.replace('timeout-minutes: 16', 'timeout-minutes: 17', 1),
            normal[:start] + block.replace("steps.fixtures.outcome == 'failure'", "steps.fixtures.outcome != 'cancelled'", 1),
            normal.replace('path: .work/suite-engine-branding-control-public/receipt.numeric.json',
                           'path: .work/suite-engine-branding-control/evidence-B', 1)]
        for index, value in enumerate(variants):
            with self.subTest(index=index), self.assertRaises(ValueError): normalizer(value)


if __name__ == '__main__':
    unittest.main()
