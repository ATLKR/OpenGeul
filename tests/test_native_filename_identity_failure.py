"""Synthetic-only observations through the original filename input boundary."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'e2e'))
import native_document_policy as policy
from native_document_windows import BoundDocumentWindow


class Poison(BaseException):
    def __str__(self): raise AssertionError('Exception text must stay unread')
    def __repr__(self): raise AssertionError('Exception representation must stay unread')
    def __getattribute__(self, name):
        if name in ('args', '__dict__'): raise AssertionError('Exception data must stay unread')
        return BaseException.__getattribute__(self, name)


CHANGES = (
    (67, 'cls', 'Other'), (68, 'cls', 'Other'), (67, 'hwnd', 68), (68, 'hwnd', 66),
    (67, 'root', 20), (67, 'pid', 999), (67, 'tid', 100), (67, 'owners', [21]),
    (68, 'root', 20), (68, 'pid', 999), (68, 'tid', 100), (68, 'owners', [21]),
)


def exercise(change=None, *, attempt=2, query_error=False, input_error=False,
             writer_error=False, policy_error=False, changed_bounds=False,
             after_write_error=False, methods=None, hit_mismatch=False,
             foreground_mismatch=False, nonbool_comparisons=False):
    calls, records = [], []
    state = {'round': 0}
    primary = Poison()
    parent = dict(hwnd=20, root=20, pid=321, tid=99, cls='Tauri Window',
                  visible=True, enabled=False, owners=[])
    dialog_row = dict(hwnd=66, root=66, pid=321, tid=99, cls='#32770',
                      visible=True, enabled=True, owners=[20])
    child = {**dialog_row, 'hwnd': 67, 'root': 66, 'cls': 'Edit'}
    combo = {**dialog_row, 'hwnd': 68, 'root': 66, 'cls': 'ComboBox'}
    rows = {20: parent, 66: dialog_row, 67: child, 68: combo}
    class Condition:
        def __bool__(self): calls.append(('comparison-bool',)); return False
    class Hit(dict):
        def __ne__(self, other): calls.append(('hit-comparison',)); return Condition()
    class Foreground(int):
        def __ne__(self, other): calls.append(('foreground-comparison',)); return Condition()
    def hit(point):
        calls.append(('hit',));state['hitRead']=True
        return 20 if hit_mismatch and state['round']==attempt else 67
    def window(handle):
        calls.append(('window', handle))
        if handle == 66: state['round'] += 1
        if handle == 67 and state['round'] == attempt and query_error: raise primary
        result = copy.deepcopy(rows[handle])
        if change and state['round'] == attempt and handle == change[0]:
            result[change[1]] = copy.deepcopy(change[2])
        if state.pop('hitRead',False) and nonbool_comparisons: result=Hit(result)
        return result
    def called(name, value):
        calls.append((name,))
        return value
    def record(operation, value):
        if operation == 'filename-identity-failure-numeric' and writer_error: raise primary
        if operation == 'native-owned-filename-input-once' and after_write_error: raise primary
        records.append((operation, copy.deepcopy(value)))
    owner = SimpleNamespace(_app=lambda: calls.append(('app',)), windows={20: None},
        dialogs={}, _record=record, probe=SimpleNamespace(window=window,
            parent=lambda handle: called('parent', 68),
            hit=hit, foreground=lambda: called('foreground', Foreground(66)if nonbool_comparisons
                else 20 if foreground_mismatch and state['round']==attempt else 66)))
    combo_wrapper = SimpleNamespace(handle=68, class_name=lambda: called('combo-class', 'ComboBox'))
    def rectangle():
        calls.append(('rectangle',))
        left = 11 if changed_bounds and state['round'] == 2 else 10
        return SimpleNamespace(left=left, top=10, right=110, bottom=30)
    token = 'SYNTHETIC'
    def write(text):
        if text is not token: raise AssertionError('Synthetic input identity changed')
        calls.append(('input',))
        if input_error: raise primary
    control = SimpleNamespace(handle=67, parent=lambda: called('wrapper-parent', combo_wrapper),
        process_id=lambda: called('child-pid', 321), class_name=lambda: called('child-class', 'Edit'),
        rectangle=rectangle, set_edit_text=write)
    dialog = SimpleNamespace(handle=66, process_id=lambda: called('dialog-pid', 321),
        class_name=lambda: called('dialog-class', '#32770'), window_text=lambda: called('dialog-title', 'Save As'),
        client_rect=lambda: called('client-rect', SimpleNamespace(left=0, top=0, right=300, bottom=200)),
        client_to_screen=lambda point: called('client-to-screen', point))
    bound = BoundDocumentWindow(owner, 'SYNTHETIC_PAGE', None, parent)
    bound.picker_purpose = 'save'
    if methods is not None:
        for name in ('before_filename_input', 'set_filename'):
            setattr(bound, name, getattr(methods.BoundDocumentWindow, name).__get__(bound))
    collector = getattr(policy, 'filename_identity_failure_observation', None)
    def broken(*unused): raise primary
    error = None
    with patch.object(policy, 'filename_identity_failure_observation',
                      broken if policy_error else collector, create=True):
        try: bound.set_filename(dialog, control, token)
        except BaseException as caught: error = caught
    return SimpleNamespace(error=error, primary=primary, calls=calls, records=records)


class FilenameIdentityFailureTests(unittest.TestCase):
    def numeric(self, result):
        rows = [row for operation, row in result.records if operation == 'filename-identity-failure-numeric']
        self.assertEqual(len(rows), 1)
        value = rows[0]
        self.assertEqual(set(value), {'schemaVersion', 'diagnosticOnly', 'acceptanceEligible',
            'attempt', 'stageCode', 'knownMask', 'passedMask', 'observationAtomic',
            'hitMatchesChild', 'foregroundMatchesDialog'})
        self.assertTrue(all(type(item) is int for item in value.values()))
        self.assertEqual((value['schemaVersion'], value['diagnosticOnly'],
                          value['acceptanceEligible'], value['observationAtomic']), (2, 1, 0, 0))
        self.assertNotIn(('input',), result.calls)
        return value

    def test_each_identity_condition_on_either_read_leaves_suffix_unknown(self):
        for attempt in (1, 2):
            for index, change in enumerate(CHANGES):
                with self.subTest(attempt=attempt, condition=index + 1):
                    result = exercise(change, attempt=attempt)
                    self.assertIs(type(result.error), AssertionError)
                    value = self.numeric(result)
                    self.assertEqual((value['attempt'], value['stageCode'], value['knownMask'], value['passedMask']),
                        (attempt, 5, (1 << (index + 1)) - 1, (1 << index) - 1))
                    self.assertEqual((-1,-1),(value['hitMatchesChild'],value['foregroundMatchesDialog']))

    def test_success_keeps_two_reads_one_input_and_no_new_record(self):
        result = exercise()
        self.assertIsNone(result.error)
        self.assertEqual(result.calls.count(('window', 68)), 2)
        self.assertEqual(result.calls.count(('hit',)), 2)
        self.assertEqual(result.calls.count(('input',)), 1)
        self.assertEqual([operation for operation, row in result.records], ['native-owned-filename-input-once'])

    def test_query_exception_keeps_original_identity_and_unknown_conditions(self):
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                result = exercise(attempt=attempt, query_error=True)
                self.assertIs(result.error, result.primary)
                value = self.numeric(result)
                self.assertEqual((value['attempt'], value['stageCode'], value['knownMask'], value['passedMask']),
                                 (attempt, 1, 0, 0))

    def test_changed_read_keeps_failure_after_all_identity_conditions_passed(self):
        result = exercise(changed_bounds=True)
        self.assertIs(type(result.error), AssertionError)
        value = self.numeric(result)
        self.assertEqual((value['attempt'], value['stageCode'], value['knownMask'], value['passedMask']), (2, 7, 4095, 4095))
        self.assertEqual((1,1),(value['hitMatchesChild'],value['foregroundMatchesDialog']))

    def test_writer_or_projection_fault_keeps_original_exception_and_no_input(self):
        for options in ({'writer_error': True}, {'policy_error': True}):
            with self.subTest(kind=next(iter(options))):
                result = exercise(query_error=True, **options)
                self.assertIs(result.error, result.primary)
                self.assertNotIn(('input',), result.calls)
                self.assertEqual(result.records, [])

    def test_input_exception_is_not_relabelled_as_pre_input_failure(self):
        result = exercise(input_error=True)
        self.assertIs(result.error, result.primary)
        self.assertEqual(result.calls.count(('input',)), 1)
        self.assertEqual(result.records, [])

    def test_success_record_exception_is_not_relabelled_as_pre_input_failure(self):
        result = exercise(after_write_error=True)
        self.assertIs(result.error, result.primary)
        self.assertEqual(result.calls.count(('input',)), 1)
        self.assertEqual(result.records, [])

    def test_original_query_order_short_circuit_input_and_exception_types_are_unchanged(self):
        import test_clipboard_callback_observation as ledger
        previous = types.ModuleType('_original_filename_boundary')
        exec(compile(ledger.before_filename_identity_failure_source(), '<original-filename-boundary>', 'exec'), previous.__dict__)
        cases = [dict(change=change, attempt=attempt) for attempt in (1, 2) for change in CHANGES]
        cases += [{}, {'query_error': True}, {'input_error': True}, {'changed_bounds': True},
                  {'after_write_error': True}]
        cases += [dict(attempt=attempt,**change)for attempt in (1,2)for change in
            ({'hit_mismatch':True},{'foreground_mismatch':True},
             {'hit_mismatch':True,'foreground_mismatch':True},{'nonbool_comparisons':True})]
        for case in cases:
            with self.subTest(case=cases.index(case)):
                original = exercise(methods=previous, **case)
                current = exercise(**case)
                self.assertEqual(current.calls, original.calls)
                self.assertIs(type(current.error), type(original.error))

    def test_point_or_foreground_first_failure_is_distinct_on_each_original_read(self):
        for attempt in (1,2):
            for options,expected in (({'hit_mismatch':True},(0,-1)),
                    ({'foreground_mismatch':True},(1,0)),
                    ({'hit_mismatch':True,'foreground_mismatch':True},(0,-1))):
                with self.subTest(attempt=attempt,kind=expected):
                    result=exercise(attempt=attempt,**options)
                    self.assertIs(type(result.error),AssertionError)
                    self.assertNotIn(('input',),result.calls)
                    rows=[row for operation,row in result.records if operation=='filename-identity-failure-numeric']
                    self.assertEqual(1,len(rows));row=rows[0]
                    self.assertEqual((2,attempt,6,4095,4095),tuple(row[key]for key in
                        ('schemaVersion','attempt','stageCode','knownMask','passedMask')))
                    self.assertEqual(expected,(row['hitMatchesChild'],row['foregroundMatchesDialog']))
                    self.assertEqual(attempt,result.calls.count(('hit',)))
                    self.assertEqual(attempt,result.calls.count(('foreground',)))

    def test_new_comparison_observer_does_not_coerce_nonbool_results_again(self):
        result=exercise(nonbool_comparisons=True)
        self.assertIsNone(result.error)
        self.assertEqual(4,result.calls.count(('comparison-bool',)))
        self.assertEqual(2,result.calls.count(('hit-comparison',)))
        self.assertEqual(2,result.calls.count(('foreground-comparison',)))
        self.assertEqual(1,result.calls.count(('input',)))

    def test_schema2_is_closed_bounded_and_preserves_legacy_schema1_exactly(self):
        collect=policy.filename_identity_failure_observation
        legacy={'stageCode':6,'knownMask':4095,'passedMask':4095}
        expected={'schemaVersion':1,'diagnosticOnly':1,'acceptanceEligible':0,'attempt':2,
            'stageCode':6,'knownMask':4095,'passedMask':4095,'observationAtomic':0}
        self.assertEqual(expected,collect(2,legacy))
        self.assertEqual(json.dumps(expected,separators=(',',':')),
            json.dumps(collect(2,legacy),separators=(',',':')))
        for hit,foreground in ((-1,-1),(0,-1),(1,-1),(1,0),(1,1),(-1,0),(-1,1)):
            numeric={**legacy,'hitMatchesChild':hit,'foregroundMatchesDialog':foreground}
            result=collect(2,numeric)
            self.assertIsNotNone(result)
            self.assertEqual({**expected,'schemaVersion':2,'hitMatchesChild':hit,
                'foregroundMatchesDialog':foreground},result)
            self.assertTrue(all(type(item)is int for item in result.values()))
            self.assertLessEqual(len(json.dumps(result,separators=(',',':')).encode('ascii')),256)
        valid={**legacy,'hitMatchesChild':1,'foregroundMatchesDialog':0}
        for change in ({'hitMatchesChild':True},{'foregroundMatchesDialog':False},
                {'hitMatchesChild':2},{'foregroundMatchesDialog':-2},{'stageCode':5},
                {'hitMatchesChild':0,'foregroundMatchesDialog':0},{'hitMatchesChild':0,'foregroundMatchesDialog':1},
                {'stageCode':7},{'extra':0}):
            self.assertIsNone(collect(2,{**valid,**change}))
        self.assertIsNone(collect(2,{**legacy,'hitMatchesChild':1}))
        self.assertIsNone(collect(2,{**legacy,'foregroundMatchesDialog':1}))


ORIGINAL_FILENAME_POLICY = '''def require_filename_control(child, combo, dialog):
    """Require the exact ready Win32 Edit/ComboBox route within a held picker."""
    for row in (child, combo, dialog):
        _window(row)
    if (child['cls'] != 'Edit' or combo['cls'] != 'ComboBox'
            or child['hwnd'] in (combo['hwnd'], dialog['hwnd'])
            or combo['hwnd'] == dialog['hwnd']
            or any(row['root'] != dialog['hwnd'] or row['pid'] != dialog['pid']
                   or row['tid'] != dialog['tid'] or row['owners'] != dialog['owners']
                   for row in (child, combo))):
        raise AssertionError('Native filename Edit/ComboBox identity is outside the exact owned picker')
    return child'''


def function(tree, name):
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)


def ast_sha(node):
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


class FilenameIdentityPolicyTests(unittest.TestCase):
    def test_window_order_and_each_original_window_failure_preserve_identity(self):
        source = exercise()
        self.assertIsNone(source.error)
        rows = [dict(hwnd=value, root=66, pid=321, tid=99, cls=kind, visible=True,
                     enabled=True, owners=[20]) for value, kind in ((67, 'Edit'), (68, 'ComboBox'), (66, '#32770'))]
        for stopped in (0, 1, 2):
            seen, numeric = [], {'stageCode': 1, 'knownMask': 0, 'passedMask': 0}
            primary = Poison()
            original = policy._window
            def read(row):
                seen.append(row)
                if len(seen) - 1 == stopped: raise primary
                return original(row)
            error = None
            with patch.object(policy, '_window', read):
                try: policy.require_filename_control(*rows, _numeric=numeric)
                except BaseException as caught: error = caught
            self.assertIs(error, primary)
            self.assertEqual(len(seen), stopped + 1)
            self.assertTrue(all(actual is expected for actual, expected in zip(seen, rows)))
            self.assertEqual(numeric, {'stageCode': stopped + 2, 'knownMask': 0, 'passedMask': 0})

    def test_projection_accepts_only_closed_integer_prefix_states(self):
        collect = getattr(policy, 'filename_identity_failure_observation', None)
        self.assertTrue(callable(collect))
        valid = {'stageCode': 5, 'knownMask': 255, 'passedMask': 127}
        self.assertIsNotNone(collect(2, valid))
        for key, value in (('stageCode', True), ('knownMask', True), ('passedMask', True),
                ('stageCode', 0), ('stageCode', 8), ('knownMask', 5), ('passedMask', 5),
                ('knownMask', 8191), ('stageCode', 4), ('stageCode', 6)):
            with self.subTest(field=key): self.assertIsNone(collect(2, {**valid, key: value}))
        self.assertIsNone(collect(2, {**valid, 'extra': 0}))
        for attempt in (True, 0, 3, None): self.assertIsNone(collect(attempt, valid))
        for numeric in (None, {}, {'stageCode': 5}): self.assertIsNone(collect(2, numeric))

    def test_original_policy_field_reads_and_short_circuit_are_identical(self):
        namespace = {'_window': policy._window}
        exec(compile(ORIGINAL_FILENAME_POLICY, '<original-filename-policy>', 'exec'), namespace)
        original = namespace['require_filename_control']
        def trace(callee, change):
            calls = []
            class Row(dict):
                def __init__(self, label, data):
                    self.label = label
                    super().__init__(data)
                def __getitem__(self, key):
                    calls.append((self.label, 'item', key))
                    return super().__getitem__(key)
                def get(self, key, default=None):
                    calls.append((self.label, 'get', key))
                    return super().get(key, default)
            values = [Row(index, dict(hwnd=value, root=66, pid=321, tid=99, cls=kind,
                visible=True, enabled=True, owners=[20])) for index, (value, kind)
                in enumerate(((67, 'Edit'), (68, 'ComboBox'), (66, '#32770')))]
            if change:
                target = 0 if change[0] == 67 else 1
                values[target][change[1]] = copy.deepcopy(change[2])
            error = None
            try: callee(*values)
            except BaseException as caught: error = caught
            return calls, type(error)
        for index, change in enumerate((None, *CHANGES)):
            with self.subTest(condition=index):
                self.assertEqual(trace(policy.require_filename_control, change), trace(original, change))

    def test_instrumentation_does_not_recheck_non_boolean_comparison_truthiness(self):
        namespace = {'_window': policy._window}
        exec(compile(ORIGINAL_FILENAME_POLICY, '<original-filename-policy>', 'exec'), namespace)
        counts = []
        for callee in (namespace['require_filename_control'], policy.require_filename_control):
            calls = []
            class Result:
                def __bool__(self):
                    calls.append(1)
                    return False
            class ClassName(str):
                def __ne__(self, other): return Result()
            rows = [dict(hwnd=value, root=66, pid=321, tid=99, cls=kind, visible=True,
                enabled=True, owners=[20]) for value, kind in ((67, ClassName('Edit')), (68, 'ComboBox'), (66, '#32770'))]
            self.assertIs(callee(*rows), rows[0])
            counts.append(len(calls))
        self.assertEqual(counts, [1, 1])

    def test_original_window_and_reviewed_numeric_policy_ast_stay_pinned(self):
        import test_clipboard_callback_observation as ledger
        tree = ast.parse(ledger.without_reviewed_filename_point_foreground('native_document_policy.py',
            (ROOT/'e2e/native_document_policy.py').read_bytes()))
        expected = {'_window': 'd88ce6544884129da75555d9612392d120f40625c52d94378c046ba9331e0ec1',
            'require_filename_control': '309319b9916bd6c02d06b39c1ffef5ccf9a855f1d572f109637ec6e5685d5135',
            'filename_identity_failure_observation': '4bf313a198d9302f0858341cfbbdb3b81c8a82bf23e3b26cf0bad7bd0459068b'}
        for name, digest in expected.items():
            with self.subTest(function=name): self.assertEqual(ast_sha(function(tree, name)), digest)
        self.assertEqual(ast_sha(ast.parse(ORIGINAL_FILENAME_POLICY).body[0]),
            'dca6312fd296072943fea4efaec0ad4fbc3ef822832a27a8f269827f80e4caee')


class FilenameIdentityInverseTests(unittest.TestCase):
    def test_point_foreground_layer_restores_exact_b2_sources_before_all_original_inverses(self):
        import test_clipboard_callback_observation as ledger
        expected={'native_document_windows.py':'d801783d9030cb70bc9f9323182f3cc23c70f88b1db42a890c67097e0025046d',
            'native_document_policy.py':'22586b98854f4a174008a93f6481cf34f36278e598e7863251971adddd3417f3'}
        self.assertEqual(set(expected),set(ledger.FILENAME_POINT_FOREGROUND_INVERSE))
        for name,digest in expected.items():
            raw=ledger.without_reviewed_filename_point_failure_delta(name,(ROOT/'e2e'/name).read_bytes());row=ledger.FILENAME_POINT_FOREGROUND_INVERSE[name]
            self.assertEqual(hashlib.sha256(raw).hexdigest(),row['afterSha256'])
            restored=ledger.without_reviewed_filename_point_foreground(name,raw)
            self.assertEqual(hashlib.sha256(restored).hexdigest(),digest)
            self.assertIs(restored,ledger.without_reviewed_filename_point_foreground(name,restored))
            self.assertEqual(len(row['hunks']),2 if name=='native_document_windows.py'else 1)
        marker=b'synthetic-nonowned'
        self.assertIs(marker,ledger.without_reviewed_filename_point_foreground('driver.py',marker))

    def test_point_foreground_inverse_rejects_missing_duplicate_and_unrelated_guard_drift(self):
        import test_clipboard_callback_observation as ledger
        for name in ledger.FILENAME_POINT_FOREGROUND_INVERSE:
            raw=(ROOT/'e2e'/name).read_bytes();row=ledger.FILENAME_POINT_FOREGROUND_INVERSE[name]
            variants=[raw+b'\n',raw.replace(b"'schemaVersion': 2",b"'schemaVersion': 1",1)
                if name=='native_document_policy.py'else raw.replace(b'double_checked_action(read, write)',
                    b'double_checked_action(read, lambda row: None)',1)]
            for hunk in row['hunks']:
                block=''.join(hunk['afterLines']).encode();before=''.join(hunk['beforeLines']).encode()
                self.assertEqual(1,raw.count(block))
                variants.append(raw.replace(block,block+block,1))
                missing=raw.replace(block,before,1)
                if hashlib.sha256(missing).hexdigest()!=row['beforeSha256']:variants.append(missing)
            for index,variant in enumerate(variants):
                with self.subTest(file=name,mutation=index),self.assertRaises(ValueError):
                    ledger.without_reviewed_filename_point_foreground(name,variant)

    def test_exact_new_postimage_and_explicit_original_postimage_preserve_old_routes(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        previous = ledger.before_filename_identity_failure_source()
        self.assertEqual(hashlib.sha256(previous).hexdigest(),
            'a219d55a38e473e4a59a4e5971ebb524da8a8c78209302ec3a481f6cd82e3092')
        self.assertIs(ledger.without_reviewed_filename_identity_failure('native_document_windows.py', previous), previous)
        self.assertEqual(ledger.without_reviewed_dialog_point_failure('native_document_windows.py', current),
                         ledger.without_reviewed_dialog_point_failure('native_document_windows.py', previous))
        self.assertEqual(hashlib.sha256(ledger.without_reviewed_document_changes(
            'native_document_windows.py', current)).hexdigest(), ledger.V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])
        self.assertIs(ledger.without_reviewed_filename_identity_failure('driver.py', current), current)
        self.assertEqual(hashlib.sha256(ledger.DIALOG_POINT_FAILURE_INVERSE_PATH.read_bytes()).hexdigest(),
            '24b6f8712f3da87edc94aa2f1b2fafd11e7f4b55a22b944fb145466f4acbcea1')

    def test_new_layer_removal_restores_exact_original_inverse_wrapper_and_generic(self):
        tree = ast.parse((ROOT/'tests/test_clipboard_callback_observation.py').read_bytes())
        wrapper = copy.deepcopy(function(tree, 'without_reviewed_dialog_point_failure'))
        expected = ast.parse('raw = without_reviewed_filename_identity_failure(name, raw)').body[0]
        self.assertEqual(ast.dump(wrapper.body[0]), ast.dump(expected))
        wrapper.body.pop(0)
        self.assertEqual(ast_sha(wrapper), 'c43a1e6a88fc819bb49b94f765224509f17b9f68151233368229dffef345d585')
        self.assertEqual(ast_sha(function(tree, 'reverse_reviewed_document_hunk')),
            'b547d26937b6961bbeb88387b2d55d25a077bd09abbe988f79e96fcdb4c05a78')

    def test_missing_duplicate_guard_or_input_changes_and_unknown_bytes_reject(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        block = ''.join(json.loads(ledger.FILENAME_IDENTITY_FAILURE_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(current.count(block), 1)
        variants = (b'pass\n', current+b'\n', current.replace(block, block+block, 1),
            current.replace(b'require_filename_control(child, combo, row, _numeric=_numeric)', b'pass', 1),
            current.replace(b'double_checked_action(read, write)', b'double_checked_action(read, lambda row: None)', 1))
        for index, variant in enumerate(variants):
            with self.subTest(mutation=index), self.assertRaises(ValueError):
                ledger.without_reviewed_filename_identity_failure('native_document_windows.py', variant)

    def test_rehashed_fixture_cannot_change_preimage_scope_position_or_hunk_count(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        original = json.loads(ledger.FILENAME_IDENTITY_FAILURE_INVERSE_PATH.read_bytes())
        for kind in ('preimage', 'scope', 'position', 'duplicate', 'extra'):
            candidate = copy.deepcopy(original)
            if kind == 'preimage': candidate['hunks'][0]['beforeLines'] = ['pass\n']
            elif kind == 'scope': candidate['file'] = 'driver.py'
            elif kind == 'position': candidate['hunks'][0]['afterStart'] += 1
            elif kind == 'duplicate': candidate['hunks'].append(copy.deepcopy(candidate['hunks'][0]))
            else: candidate['extra'] = 0
            encoded = json.dumps(candidate).encode()
            with self.subTest(mutation=kind), patch.object(Path, 'read_bytes', return_value=encoded), self.assertRaises(ValueError):
                ledger.reverse_reviewed_document_hunk('native_document_windows.py', current,
                    ledger.FILENAME_IDENTITY_FAILURE_INVERSE_PATH, hashlib.sha256(encoded).hexdigest(),
                    ledger.FILENAME_IDENTITY_FAILURE_PREIMAGE_SHA256)


if __name__ == '__main__': unittest.main()
