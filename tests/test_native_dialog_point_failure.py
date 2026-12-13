"""Synthetic observations through the actual owned TaskDialog adapter methods."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import types
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'e2e'))
from native_document_windows import BoundDocumentWindow, OwnedDocumentWindows


class Poison(BaseException):
    def __str__(self): raise AssertionError('Exception text must stay unread')
    def __repr__(self): raise AssertionError('Exception representation must stay unread')
    def __getattribute__(self, name):
        if name in ('args', '__dict__'): raise AssertionError('Exception data must stay unread')
        return BaseException.__getattribute__(self, name)


class NativeDialogPointFailureTests(unittest.TestCase):
    def exercise(self, failure=None, *, attempt=2, writer_error=False, policy_error=False,
                 method=None, observation=None, input_error=False):
        state = {'round': 0}
        queries, events, records = [], [], []
        primary = Poison()
        def active(): return state['round'] == attempt + 1
        parent = dict(hwnd=20, root=20, pid=321, tid=99, cls='Tauri Window',
                      visible=True, enabled=False, owners=[])
        dialog_row = dict(hwnd=66, root=66, pid=321, tid=99, cls='#32770',
                          visible=True, enabled=True, owners=[20])
        native = {20: parent, 66: dialog_row, **{handle: {
            **dialog_row, 'hwnd': handle, 'root': 66, 'cls': 'Button'}
            for handle in (67, 68, 69, 70)}}
        def window(handle):
            if handle == 66: state['round'] += 1
            queries.append(('window', handle))
            if handle == 70 and active() and failure == 'hit-api': raise primary
            row = copy.deepcopy(native[handle])
            if handle == 70 and active():
                if failure == 'pid': row['pid'] = 999
                if failure == 'root': row['root'] = 20
            return row
        def ancestor(handle):
            queries.append(('parent', handle))
            if active() and failure == 'button-ancestry': return {70: 66}.get(handle, 0)
            if active() and failure == 'dialog-ancestry': return {70: 69}.get(handle, 0)
            return {70: 69, 69: 66}.get(handle, 0)
        def foreground():
            queries.append(('foreground',))
            if active() and failure == 'foreground-api': raise primary
            return 20 if active() and failure == 'foreground' else 66
        def record(operation, row):
            if operation == 'dialog-button-point-failure-numeric' and writer_error: raise primary
            records.append((operation, copy.deepcopy(row)))
        owner = OwnedDocumentWindows.__new__(OwnedDocumentWindows)
        owner.session = SimpleNamespace(proc=SimpleNamespace(pid=321))
        owner.processes = {321: {'creation': 1}}
        owner.fatal_error = None; owner.windows = {20: None}; owner.dialogs = {}
        owner._record = record
        owner.probe = SimpleNamespace(verify_process=lambda *unused: queries.append(('process',)),
            window=window, hit=lambda point: queries.append(('hit',)) or 70,
            parent=ancestor, foreground=foreground)
        buttons = [SimpleNamespace(handle=handle, process_id=lambda: 321, class_name=lambda: 'Button',
            window_text=lambda label=label: label, is_visible=lambda: True, is_enabled=lambda: True,
            control_id=lambda: 0, rectangle=lambda: SimpleNamespace(
                left=11 if active() and failure == 'changed-observation' else 10, top=10, right=110, bottom=30))
            for handle, label in ((67, '저장'), (68, '저장 안 함'), (69, '취소'))]
        dialog = SimpleNamespace(handle=66, process_id=lambda: 321, class_name=lambda: '#32770',
            descendants=lambda **unused: buttons, set_focus=lambda: events.append('focus'),
            window_text=lambda: '저장 확인')
        bound = BoundDocumentWindow(owner, 'SYNTHETIC_KEY', None, parent)
        bound._prompt_text = lambda unused: ('OTHER' if active() and failure == 'semantics'
            else 'SYNTHETIC.hwpx의 변경 내용을 저장할까요?')
        if observation is not None: bound._button_observation = observation.__get__(bound)
        def click(**unused):
            events.append('input')
            if input_error: raise primary
        pywinauto = SimpleNamespace(mouse=SimpleNamespace(click=click))
        import native_document_policy as policy
        def broken_policy(*unused): raise primary
        error = None
        patches = {'pywinauto': pywinauto}
        with patch.dict(sys.modules, patches), patch.object(policy, 'dialog_button_point_failure_observation',
                broken_policy if policy_error else getattr(policy, 'dialog_button_point_failure_observation', None),
                create=True):
            try:
                (method or BoundDocumentWindow.click_dialog_button)(bound, dialog, buttons[2],
                    expected_source_logical_id=1001, expected_label='취소', expected_title='저장 확인',
                    expected_prompt='SYNTHETIC.hwpx의 변경 내용을 저장할까요?')
            except BaseException as caught: error = caught
        return SimpleNamespace(error=error, primary=primary, queries=queries, events=events, records=records)

    def numeric(self, result):
        rows = [row for operation, row in result.records if operation == 'dialog-button-point-failure-numeric']
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(set(row), {'schemaVersion', 'diagnosticOnly', 'acceptanceEligible',
            'attempt', 'stageCode', 'knownMask', 'passedMask', 'observationAtomic'})
        self.assertTrue(all(type(value) is int for value in row.values()))
        self.assertEqual((row['schemaVersion'], row['diagnosticOnly'], row['acceptanceEligible'],
                          row['observationAtomic']), (1, 1, 0, 0))
        self.assertNotIn('SYNTHETIC', json.dumps(row))
        self.assertNotIn('input', result.events)
        return row

    def test_each_second_read_condition_keeps_the_untested_suffix_unknown(self):
        for index, failure in enumerate(('pid', 'root', 'button-ancestry', 'dialog-ancestry', 'foreground')):
            with self.subTest(condition=index + 1):
                result = self.exercise(failure)
                self.assertIs(type(result.error), AssertionError)
                row = self.numeric(result)
                self.assertEqual((row['attempt'], row['stageCode'], row['knownMask'], row['passedMask']),
                                 (2, 4, (1 << (index + 1)) - 1, (1 << index) - 1))
                self.assertEqual(result.queries.count(('foreground',)), 1 + int(index == 4))

    def test_foreground_api_exception_preserves_original_identity_and_unknown_fifth_bit(self):
        result = self.exercise('foreground-api')
        self.assertIs(result.error, result.primary)
        row = self.numeric(result)
        self.assertEqual((row['attempt'], row['stageCode'], row['knownMask'], row['passedMask']), (2, 4, 15, 15))

    def test_failure_before_the_five_checks_has_no_claim_about_their_results(self):
        result = self.exercise('hit-api', attempt=1)
        self.assertIs(result.error, result.primary)
        row = self.numeric(result)
        self.assertEqual((row['attempt'], row['stageCode'], row['knownMask'], row['passedMask']), (1, 3, 0, 0))

    def test_success_keeps_two_reads_one_click_and_no_failure_record(self):
        result = self.exercise()
        self.assertIsNone(result.error)
        self.assertEqual(result.events, ['focus', 'input'])
        self.assertEqual(result.queries.count(('hit',)), 2)
        self.assertEqual(result.queries.count(('foreground',)), 2)
        self.assertEqual([operation for operation, row in result.records], ['native-owned-dialog-button-once'])

    def test_diagnostic_writer_and_policy_faults_do_not_replace_the_original_failure(self):
        for options in ({'writer_error': True}, {'policy_error': True}):
            with self.subTest(kind=next(iter(options))):
                result = self.exercise('foreground-api', **options)
                self.assertIs(result.error, result.primary)
                self.assertEqual(result.records, [])
                self.assertNotIn('input', result.events)

    def test_earlier_success_masks_are_reset_for_the_failed_read(self):
        result = self.exercise('pid')
        self.assertEqual((self.numeric(result)['knownMask'], self.numeric(result)['passedMask']), (1, 0))

    def test_later_semantics_or_row_change_stays_failed_despite_all_five_conditions_passing(self):
        for failure, stage in (('semantics', 5), ('changed-observation', 6)):
            with self.subTest(stage=stage):
                result = self.exercise(failure)
                self.assertIs(type(result.error), AssertionError)
                row = self.numeric(result)
                self.assertEqual((row['attempt'], row['stageCode'], row['knownMask'], row['passedMask']),
                                 (2, stage, 31, 31))

    def test_input_api_failure_is_not_reported_as_a_pre_input_guard_failure(self):
        result = self.exercise(input_error=True)
        self.assertIs(result.error, result.primary)
        self.assertEqual(result.events, ['focus', 'input'])
        self.assertEqual(result.records, [])

    def test_original_query_order_short_circuit_input_and_failure_types_are_preserved(self):
        from test_clipboard_callback_observation import before_dialog_point_failure_source
        previous = types.ModuleType('_pinned_previous_document')
        exec(compile(before_dialog_point_failure_source(), '<pinned-previous-document>', 'exec'), previous.__dict__)
        for failure in (None, 'pid', 'root', 'button-ancestry', 'dialog-ancestry', 'foreground',
                        'hit-api', 'foreground-api', 'semantics', 'changed-observation'):
            with self.subTest(case=failure):
                original = self.exercise(failure, method=previous.BoundDocumentWindow.click_dialog_button,
                                         observation=previous.BoundDocumentWindow._button_observation)
                current = self.exercise(failure)
                self.assertEqual(current.queries, original.queries)
                self.assertEqual(current.events, original.events)
                self.assertIs(type(current.error), type(original.error))


class DialogPointNumericPolicyTests(unittest.TestCase):
    def test_only_closed_typed_prefix_masks_are_accepted(self):
        from native_document_policy import dialog_button_point_failure_observation as collect
        valid = {'stageCode': 4, 'knownMask': 15, 'passedMask': 7}
        self.assertIsNotNone(collect(2, valid))
        changes = ({'stageCode': True}, {'knownMask': True}, {'passedMask': True}, {'stageCode': 0},
            {'stageCode': 7}, {'knownMask': 5}, {'passedMask': 5}, {'knownMask': 32},
            {'stageCode': 3}, {'stageCode': 5}, {'extra': 0})
        for change in changes:
            with self.subTest(fields=tuple(change)):
                self.assertIsNone(collect(2, {**valid, **change}))
        for attempt in (True, 0, 3, None): self.assertIsNone(collect(attempt, valid))
        self.assertIsNone(collect(2, None))
        self.assertIsNone(collect(2, {'stageCode': 4, 'knownMask': 15}))


class DialogPointInverseTests(unittest.TestCase):
    def test_exact_new_delta_restores_original_postimage_and_every_existing_guard(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        previous = ledger.without_reviewed_dialog_point_failure('native_document_windows.py', current)
        self.assertEqual(hashlib.sha256(previous).hexdigest(),
                         '86fc103bc5daf842468709f8a4903a5b984ea9c00c5e746d77c2500e7ce7c14e')
        self.assertEqual(hashlib.sha256(ledger.without_reviewed_document_changes(
            'native_document_windows.py', current)).hexdigest(),
            ledger.V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])
        self.assertIs(ledger.without_reviewed_dialog_point_failure('driver.py', current), current)

    def test_changed_or_missing_new_guard_and_any_unreviewed_source_reject(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        previous = ledger.before_dialog_point_failure_source()
        block = ''.join(json.loads(ledger.DIALOG_POINT_FAILURE_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(current.count(block), 1)
        variants = (previous, current + b'\n', current.replace(block, block + block, 1),
            current.replace(b"checked(16, self.owner.probe.foreground() != row['hwnd'])", b'False', 1),
            current.replace(b'double_checked_action(read, click)', b'double_checked_action(read, lambda row: None)', 1))
        for variant in variants:
            with self.assertRaises(ValueError):
                ledger.without_reviewed_dialog_point_failure('native_document_windows.py', variant)

    def test_rehashed_candidate_cannot_change_scope_preimage_position_or_hunk_count(self):
        import test_clipboard_callback_observation as ledger
        current = ledger.current_reviewed_source('native_document_windows.py')
        original = json.loads(ledger.DIALOG_POINT_FAILURE_INVERSE_PATH.read_bytes())
        for kind in ('preimage', 'scope', 'position', 'duplicate', 'extra'):
            candidate = copy.deepcopy(original)
            if kind == 'preimage': candidate['hunks'][0]['beforeLines'] = ['pass\n']
            elif kind == 'scope': candidate['file'] = 'driver.py'
            elif kind == 'position': candidate['hunks'][0]['afterStart'] += 1
            elif kind == 'duplicate': candidate['hunks'].append(copy.deepcopy(candidate['hunks'][0]))
            else: candidate['extra'] = 0
            encoded = json.dumps(candidate).encode()
            with self.subTest(kind=kind), patch.object(Path, 'read_bytes', return_value=encoded), self.assertRaises(ValueError):
                ledger.reverse_reviewed_document_hunk('native_document_windows.py', current,
                    ledger.DIALOG_POINT_FAILURE_INVERSE_PATH, hashlib.sha256(encoded).hexdigest(),
                    ledger.DIALOG_POINT_FAILURE_PREIMAGE_SHA256)


if __name__ == '__main__': unittest.main()
