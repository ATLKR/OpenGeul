"""Portable regressions for one failed factory RPC's retained process reads."""
import ast
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load('factory_failure_producer', ROOT / 'suite/e2e/engine_smoke.py')
publisher = load('factory_failure_publisher', ROOT / 'suite/scripts/publish-engine-failure-summary.py')


class NativeApi:
    def __init__(self, waits=(258, 258), code=259, exit_ok=True, raised_at=None):
        self.waits, self.code, self.exit_ok = iter(waits), code, exit_ok
        self.raised_at, self.calls = raised_at, []

    def wait_for(self, handle, timeout):
        self.calls.append(('wait', handle, timeout))
        if len(self.calls) == self.raised_at:
            raise PoisonError()
        return next(self.waits)

    def get_exit(self, handle, pointer):
        self.calls.append(('exit', handle))
        if len(self.calls) == self.raised_at:
            raise PoisonError()
        pointer._obj.value = self.code
        return self.exit_ok

    def job_pids(self, *args):
        raise AssertionError('No new census')

    def open_owned(self, *args):
        raise AssertionError('No new process handle')


class PoisonError(Exception):
    def __str__(self):
        raise AssertionError('No diagnostic exception text')


def fixture(api=None):
    engine = smoke.Engine(Path('/SYNTHETIC-suite'))
    member = dict(pid=42, creationTime=123, handleValue=99,
                  image=engine.cleanup_evidence['expectedEngineImage'], alive=True,
                  waitResult=258, exitCode=259, getExitCodeProcessResult=True)
    engine.cleanup_evidence['initialMembers'] = [member]
    engine.cleanup_evidence['snapshots'] = [dict(phase='fixture-before-first-load', members=[member])]
    engine.cleanup_evidence['fixtureDesktopLifetime'] = dict(
        schemaVersion=1, kind='owned-generated-fixture-desktop-lifetime',
        scope='explicit-run-case-fixture', registration='returned', removal='not-attempted',
        active=True, events=[], omittedEvents=0, callbackFault=False, unexpectedTermination=False)
    api = api or NativeApi()
    engine._job_witness = types.SimpleNamespace(api=api, members={42: (99, {
        key: member[key] for key in ('pid', 'creationTime', 'image')})})
    engine.process = types.SimpleNamespace(handle=777)  # The launcher must never be sampled.
    engine.prop = lambda name, value: (name, value)
    return engine, api


def call_failure(engine, url=None, primary=None):
    primary = primary or RuntimeError('SYNTHETIC-primary')
    engine.desktop = types.SimpleNamespace(loadComponentFromURL=mock.Mock(side_effect=primary))
    dispatch = types.SimpleNamespace(make_interaction_handler=lambda: object())
    with mock.patch.dict(sys.modules, {'dispatch': dispatch}):
        try:
            engine.load(url or smoke.FACTORIES['writer'])
        except BaseException as exc:
            if exc is not primary:
                raise AssertionError('The primary exception changed') from None
        else:
            raise AssertionError('The original RPC failure was lost')
    return engine.cleanup_evidence.get('factoryLoadFailure')


def summary(engine):
    rows = [dict(module=module, status='failed' if module == 'writer' else 'passed',
                 failureStage='load-factory', error=dict(type='DisposedException'),
                 engineCleanup=engine.cleanup_evidence if module == 'writer' else {})
            for module in smoke.FILES]
    return smoke.failure_summary(rows)


class FactoryFailureSnapshotTests(unittest.TestCase):
    def test_alive_exited_and_sequential_transition_are_retained_without_inference(self):
        for waits, code in (((258, 258), 259), ((0, 0), 0), ((258, 0), 0), ((258, 258), 0)):
            with self.subTest(waits=waits, code=code):
                engine, api = fixture(NativeApi(waits, code))
                value = call_failure(engine)
                self.assertIsInstance(value, dict)
                self.assertEqual((value['waitBefore'], value['exitCode'], value['waitAfter']),
                                 (waits[0], code, waits[1]))
                self.assertEqual(api.calls, [('wait', 99, 0), ('exit', 99), ('wait', 99, 0)])
                self.assertEqual((value['selectionCode'], value['apiCode'], value['rpcBoundaryCode']), (1, 3, 1))
                self.assertIs(value['stateReadsAtomic'], False)
                self.assertIs(value['acceptanceEligible'], False)
                self.assertEqual((value['pid'], value['creationTime'], value['handleValue']), (42, 123, 99))

    def test_missing_or_changed_retained_handle_never_reopens_or_uses_launcher(self):
        for damage in ('no-witness', 'no-handle', 'handle', 'birth', 'image', 'duplicate'):
            engine, api = fixture()
            if damage == 'no-witness': engine._job_witness = None
            elif damage == 'no-handle': engine._job_witness.members.clear()
            elif damage == 'handle': engine._job_witness.members[42] = (100, engine._job_witness.members[42][1])
            elif damage == 'birth': engine._job_witness.members[42][1]['creationTime'] += 1
            elif damage == 'image': engine._job_witness.members[42][1]['image'] += '-other'
            else: engine.cleanup_evidence['initialMembers'].append(dict(engine.cleanup_evidence['initialMembers'][0], pid=43))
            with self.subTest(damage=damage):
                value = call_failure(engine)
                self.assertIsInstance(value, dict)
                self.assertNotEqual(value['selectionCode'], 1)
                self.assertEqual(value['apiCode'], 0)
                self.assertEqual(api.calls, [])
                self.assertTrue(all(value[k] is None for k in ('pid', 'creationTime', 'handleValue',
                    'waitBefore', 'exitApiSucceeded', 'exitCode', 'waitAfter')))

    def test_descriptor_failure_and_saved_load_failure_are_not_factory_rpc_evidence(self):
        engine, api = fixture()
        primary = RuntimeError('SYNTHETIC-descriptor')
        engine.prop = mock.Mock(side_effect=primary)
        call_failure(engine, primary=primary)
        self.assertNotIn('factoryLoadFailure', engine.cleanup_evidence)
        self.assertFalse(engine.desktop.loadComponentFromURL.called)
        self.assertEqual(api.calls, [])
        engine, api = fixture()
        call_failure(engine, 'file:///SYNTHETIC-owned-fixture.docx')
        self.assertNotIn('factoryLoadFailure', engine.cleanup_evidence)
        self.assertEqual(api.calls, [])

    def test_desktop_method_lookup_failure_is_not_a_called_rpc(self):
        engine, api = fixture()
        primary = RuntimeError('SYNTHETIC-method-lookup')
        looked_up = []
        class Desktop:
            @property
            def loadComponentFromURL(self):
                looked_up.append(1)
                raise primary
        engine.desktop = Desktop()
        dispatch = types.SimpleNamespace(make_interaction_handler=lambda: object())
        with mock.patch.dict(sys.modules, {'dispatch': dispatch}), self.assertRaises(RuntimeError) as caught:
            engine.load(smoke.FACTORIES['writer'])
        self.assertIs(caught.exception, primary)
        self.assertEqual(looked_up, [1])
        self.assertNotIn('factoryLoadFailure', engine.cleanup_evidence)
        self.assertEqual(api.calls, [])

    def test_native_exception_preserves_prefix_and_primary_without_reading_exception_text(self):
        for index in (1, 2, 3):
            engine, api = fixture(NativeApi(raised_at=index))
            with self.subTest(index=index):
                value = call_failure(engine)
                self.assertIsInstance(value, dict)
                self.assertEqual(value['apiCode'], index)
                self.assertEqual(len(api.calls), index)
                self.assertEqual(value['waitBefore'], None if index == 1 else 258)
                self.assertEqual(value['exitApiSucceeded'], None if index < 3 else True)
                self.assertIsNone(value['waitAfter'])

    def test_native_failure_stops_at_that_api_and_retains_no_false_exit_code(self):
        for api, expected in ((NativeApi((0xffffffff, 0)), 1), (NativeApi(exit_ok=False), 2)):
            engine, _ = fixture(api)
            value = call_failure(engine)
            self.assertIsInstance(value, dict)
            self.assertEqual(len(api.calls), expected)
            self.assertEqual(value['apiCode'], expected)
            self.assertIsNone(value['exitCode'])
            self.assertIsNone(value['waitAfter'])

    def test_failed_factory_entrypoint_observes_before_any_finalization(self):
        engine, api = fixture()
        engine.start = lambda: None
        engine.acquire_fixture_lifetime = lambda: None
        engine._capture_members = lambda phase: engine.cleanup_evidence['initialMembers']
        def finalized(*args):
            self.assertEqual(api.calls, [('wait', 99, 0), ('exit', 99), ('wait', 99, 0)])
        engine.close_document = finalized
        engine.cleanup = finalized
        dispatch = types.SimpleNamespace(make_interaction_handler=lambda: object())
        engine.desktop = types.SimpleNamespace(loadComponentFromURL=mock.Mock(side_effect=RuntimeError('SYNTHETIC-primary')))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(smoke, 'Engine', return_value=engine), \
                mock.patch.dict(sys.modules, {'dispatch': dispatch}):
            value = smoke.run_case(Path(folder), Path(folder), 'writer', {'factory': smoke.FACTORIES['writer']}, False)
        self.assertEqual((value['status'], value['failureStage']), ('failed', 'load-factory'))
        self.assertEqual(value['error']['type'], 'RuntimeError')
        self.assertEqual(value['error']['message'], 'SYNTHETIC-primary')
        self.assertIn('factoryLoadFailure', value['engineCleanup'])

    def test_optional_projection_roundtrips_and_leaves_old_summaries_unchanged(self):
        engine, _ = fixture()
        old = summary(engine)
        self.assertNotIn('factoryLoadFailure', old['cases'][0]['cleanup']['originalEngine'])
        self.assertEqual(publisher.validate_bytes(json.dumps(old).encode()), old)
        raw = call_failure(engine)
        value = summary(engine)
        actual = value['cases'][0]['cleanup']['originalEngine'].get('factoryLoadFailure')
        self.assertEqual(actual, raw)
        self.assertEqual(publisher.validate_bytes(json.dumps(value).encode()), value)
        self.assertFalse(value['passed']); self.assertIs(value['acceptanceEligible'], False)
        self.assertNotIn('SYNTHETIC', json.dumps(actual))
        self.assertLess(len(json.dumps(actual)), 4096)

    def test_invalid_or_private_diagnostic_fields_are_not_forwarded(self):
        engine, _ = fixture(); call_failure(engine)
        for key, damaged in (('rpcBoundaryCode', True), ('apiCode', 4), ('waitBefore', True),
                             ('acceptanceEligible', True), ('stateReadsAtomic', True),
                             ('handleValue', 100), ('exitCode', 2**32), ('message', 'SYNTHETIC-private')):
            changed = copy.deepcopy(engine.cleanup_evidence['factoryLoadFailure'])
            changed[key] = damaged
            engine.cleanup_evidence['factoryLoadFailure'], saved = changed, engine.cleanup_evidence['factoryLoadFailure']
            with self.subTest(key=key):
                actual = summary(engine)['cases'][0]['cleanup']['originalEngine']
                self.assertIsNone(actual.get('factoryLoadFailure'))
            engine.cleanup_evidence['factoryLoadFailure'] = saved

    def test_publisher_rejects_unknown_keys_typed_numbers_and_impossible_api_prefix(self):
        engine, _ = fixture(); call_failure(engine)
        for key, damaged in (('rpcBoundaryCode', True), ('selectionCode', 3), ('apiCode', 4),
                             ('waitAfter', True), ('exitApiSucceeded', False), ('pid', 43),
                             ('stateReadsAtomic', True), ('acceptanceEligible', True), ('message', 'SYNTHETIC')):
            value = summary(engine)
            row = value['cases'][0]['cleanup']['originalEngine'].get('factoryLoadFailure')
            self.assertIsInstance(row, dict)
            row[key] = damaged
            with self.subTest(key=key), self.assertRaises((ValueError, TypeError)):
                publisher.validate_bytes(json.dumps(value).encode())

    def test_partial_and_missing_observations_remain_optional_unknown_evidence(self):
        for failed_api in (1, 2, 3):
            engine, _ = fixture(NativeApi(raised_at=failed_api)); call_failure(engine)
            value = summary(engine)
            with self.subTest(failed_api=failed_api):
                self.assertEqual(publisher.validate_bytes(json.dumps(value).encode()), value)
        engine, _ = fixture(); engine._job_witness = None; call_failure(engine)
        value = summary(engine)
        row = value['cases'][0]['cleanup']['originalEngine']['factoryLoadFailure']
        self.assertEqual(row['selectionCode'], 0)
        self.assertEqual(publisher.validate_bytes(json.dumps(value).encode()), value)

    def test_raw_extra_private_values_and_error_objects_are_not_inspected(self):
        class Poison:
            def fail(self, *args): raise AssertionError('No private diagnostic inspection')
            __str__ = __repr__ = __eq__ = __bool__ = __int__ = fail
        engine, _ = fixture(); call_failure(engine)
        engine.cleanup_evidence['factoryLoadFailure']['message'] = Poison()
        value = summary(engine)
        self.assertIsNone(value['cases'][0]['cleanup']['originalEngine']['factoryLoadFailure'])
        self.assertNotIn('message', json.dumps(value))

    def test_closed_maximum_summary_still_fits_existing_32k_bound(self):
        engine, _ = fixture(); call_failure(engine)
        value = summary(engine)
        observed = value['cases'][0]['cleanup']['originalEngine']
        for case in value['cases']:
            case['cleanup']['originalEngine'] = copy.deepcopy(observed)
            case['cleanup']['errors'] = [dict(stage='fixture desktop lifetime release', category='IllegalArgumentException')]*16
            case['finalizationFailures'] = [dict(stage='desktop termination', category='DisposedException')]*2
        raw = json.dumps(value, indent=2).encode()
        self.assertLessEqual(len(raw), publisher.MAX_BYTES)
        self.assertEqual(publisher.validate_bytes(raw), value)

    def test_exact_inverse_preserves_original_runtime_ast_and_rejects_edits_or_duplicates(self):
        path = ROOT/'suite/tests/fixtures/engine_factory_failure_runtime_inverse.json'
        raw = path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), '0f2f7a4a1c74b2f495833ac15fd23e6deb1f8a1d047788dc8e2f56b6e24c455c')
        inverse = json.loads(raw)
        self.assertEqual(set(inverse), {'schemaVersion','original','replacement','originalSha256','replacementSha256'})
        self.assertEqual(inverse['schemaVersion'], 1)
        for field in ('original', 'replacement'):
            self.assertEqual(hashlib.sha256(inverse[field].encode()).hexdigest(), inverse[field+'Sha256'])
        source = (ROOT/'suite/e2e/engine_smoke.py').read_text()
        def restore(text):
            if text.count(inverse['replacement']) != 1:
                raise ValueError('Exact single runtime addendum required')
            return text.replace(inverse['replacement'], inverse['original'], 1)
        tree = ast.parse(restore(source))
        tree.body = [node for node in tree.body if not isinstance(node, ast.FunctionDef) or node.name != 'failure_summary']
        self.assertEqual(hashlib.sha256(ast.dump(tree, include_attributes=False).encode()).hexdigest(),
                         'e5b67c7ea89df8173c029d35211b0e851659eb8b07789e6220bf303879e218aa')
        for damaged in (source.replace('waited = api.wait_for(handle, 0)', 'waited = api.wait_for(handle, 1)', 1),
                        source + inverse['replacement'], source.replace(inverse['replacement'], '', 1)):
            with self.assertRaises(ValueError): restore(damaged)


if __name__ == '__main__':
    unittest.main()
