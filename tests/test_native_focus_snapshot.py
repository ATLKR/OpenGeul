"""Read-only focus prefix contracts; synthetic Win32/DOM only, no app or input."""
import ast
import contextlib
import copy
import ctypes
import importlib
import io
import json
import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / 'e2e'
sys.path.insert(0, str(E2E))


class PrivateError(Exception):
    reads = []
    def __str__(self):
        self.reads.append('str')
        raise AssertionError()
    def __repr__(self):
        self.reads.append('repr')
        raise AssertionError()
    def __getattribute__(self, name):
        if name in ('args', '__dict__'):
            type(self).reads.append(name)
            raise AssertionError()
        return BaseException.__getattribute__(self, name)


class NoEnvironment:
    def __getattribute__(self, name):
        raise AssertionError('Environment access is outside this observer')


class NativeFixture:
    def __init__(self, module, *, expire=None, fail=None, actual_focus=77, guard_fail=0, foreground=12):
        self.module = module
        self.events = []
        self.now = 100.0
        self.guards = 0
        self.expire, self.fail = expire, fail
        self.actual_focus, self.foreground = actual_focus, foreground
        self.primary = PrivateError('synthetic-unrecordable-detail')

        class Function:
            def __init__(function, name, action):
                function.name, function.action = name, action
            def __call__(function, *args):
                self.events.append((function.name, int(args[0]) if args else None))
                label = function.name + (':' + str(args[0]) if function.name == 'GetGUIThreadInfo' else '')
                if label == self.fail:
                    return 0
                value = function.action(*args)
                if label == self.expire:
                    self.now = 110.0
                return value

        def thread(hwnd, pointer):
            pointer._obj.value = 900 if hwnd == 12 else 901
            return 400 if hwnd == 12 else 404

        def gui(tid, pointer):
            info = pointer._obj
            if info.cbSize != 72:
                raise AssertionError('Wrong GUI ABI')
            info.hwndFocus = 77 if tid == 0 else self.actual_focus
            info.flags = 6
            info.hwndCapture = 88
            return 1

        self.user = types.SimpleNamespace(
            GetForegroundWindow=Function('GetForegroundWindow', lambda: self.foreground),
            GetWindowThreadProcessId=Function('GetWindowThreadProcessId', thread),
            GetAncestor=Function('GetAncestor', lambda hwnd, flag: 12),
            GetGUIThreadInfo=Function('GetGUIThreadInfo', gui))

        def guard():
            self.events.append(('guard', None))
            self.guards += 1
            if self.guards == guard_fail:
                raise self.primary
            return {'hwnd': 12}

        self.window = types.SimpleNamespace(hwnd=12, _editor=guard,
            owner=types.SimpleNamespace(processes={900: object(), 901: object()}))

    def load(self, name, *, use_last_error):
        if name != 'user32' or not use_last_error:
            raise AssertionError('Unexpected DLL')
        self.events.append(('load', None))
        return self.user

    def snapshot(self, deadline=110.0):
        with mock.patch.object(self.module.ctypes, 'WinDLL', self.load, create=True), \
                mock.patch.object(self.module.time, 'monotonic', lambda: self.now), \
                mock.patch('os.environ', NoEnvironment()):
            return self.module.snapshot(self.window, deadline)


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = importlib.import_module('native_focus_snapshot')

    def setUp(self):
        PrivateError.reads = []

    def test_abi_and_actual_focused_thread_requery_with_original_guards(self):
        fixture = NativeFixture(self.module)
        row = fixture.snapshot()
        self.assertEqual(ctypes.sizeof(self.module.GuiThreadInfo), 72)
        self.assertEqual(self.module.GuiThreadInfo.hwndFocus.offset, 16)
        self.assertEqual(self.module.GuiThreadInfo.rcCaret.offset, 56)
        self.assertEqual(fixture.user.GetWindowThreadProcessId.restype, ctypes.c_uint32)
        self.assertEqual(fixture.user.GetGUIThreadInfo.restype, ctypes.c_int32)
        self.assertEqual(fixture.events, [('guard', None), ('load', None),
            ('GetForegroundWindow', None), ('GetWindowThreadProcessId', 12), ('GetAncestor', 12),
            ('GetGUIThreadInfo', 0), ('GetWindowThreadProcessId', 77), ('GetGUIThreadInfo', 404),
            ('GetAncestor', 77), ('GetForegroundWindow', None), ('guard', None)])
        self.assertEqual((row['unknownCode'], row['failedApiCode']), (0, 0))
        self.assertEqual((row['focusPid'], row['focusTid'], row['actualFocusHwnd']), (901, 404, 77))
        self.assertEqual((row['guardBefore'], row['guardAfter'], row['foregroundStable']), (1, 1, 1))
        self.assertEqual((row['foregroundMatchesHeldRoot'], row['focusRootMatchesHeldRoot']), (1, 1))
        self.assertEqual((row['capturePresent'], row['menuPresent'], row['moveSizePresent']), (1, 0, 0))
        self.assertTrue(all(type(value) is int for value in row.values()))

    def test_missing_nonfinite_bool_or_expired_deadline_makes_no_native_or_guard_calls(self):
        for deadline in (None, True, math.inf, math.nan, '110', 100.0, 99.0):
            fixture = NativeFixture(self.module)
            row = fixture.snapshot(deadline)
            with self.subTest(kind=type(deadline).__name__):
                self.assertEqual(fixture.events, [])
                self.assertEqual(row['knownMask'], 0)
                self.assertNotEqual(row['unknownCode'], 0)
                self.assertEqual(row['foregroundHwnd'], -1)

    def test_post_call_expiry_discards_that_result_without_more_queries(self):
        fixture = NativeFixture(self.module, expire='GetGUIThreadInfo:404')
        row = fixture.snapshot()
        self.assertEqual(row['unknownCode'], 2)
        self.assertEqual(row['locatorFocusHwnd'], 77)
        self.assertEqual(row['actualFocusHwnd'], -1)
        self.assertEqual(row['guardAfter'], -1)
        self.assertEqual(fixture.events[-1], ('GetGUIThreadInfo', 404))

    def test_budget_expiry_after_original_guard_starts_no_dll_or_api(self):
        fixture = NativeFixture(self.module)
        original = fixture.window._editor
        def guard():
            original()
            fixture.now = 110.0
        fixture.window._editor = guard
        row = fixture.snapshot()
        self.assertEqual(fixture.events, [('guard', None)])
        self.assertEqual((row['knownMask'], row['unknownCode'], row['guardBefore']), (0, 2, -1))

    def test_wrong_structure_abi_is_unknown_before_guard_or_native_calls(self):
        fixture = NativeFixture(self.module)
        class WrongInfo(ctypes.Structure):
            _fields_ = [('cbSize', ctypes.c_uint32)]
        with mock.patch.object(self.module, 'GuiThreadInfo', WrongInfo):
            row = fixture.snapshot()
        self.assertEqual((row['unknownCode'], row['knownMask']), (3, 0))
        self.assertEqual(fixture.events, [])

    def test_foreign_focus_pid_is_only_a_number_and_never_newly_bound(self):
        fixture = NativeFixture(self.module)
        fixture.window.owner.processes.pop(901)
        row = fixture.snapshot()
        self.assertEqual((row['focusPid'], row['focusPidAlreadyHeld']), (901, 0))
        self.assertEqual(fixture.guards, 2)
        self.assertEqual(set(name for name, _ in fixture.events), {'guard', 'load',
            'GetForegroundWindow', 'GetWindowThreadProcessId', 'GetAncestor', 'GetGUIThreadInfo'})

    def test_requery_race_keeps_both_hwnds_without_following_another_thread(self):
        fixture = NativeFixture(self.module, actual_focus=78)
        row = fixture.snapshot()
        self.assertEqual((row['locatorFocusHwnd'], row['actualFocusHwnd'], row['focusRequeryMatched']), (77, 78, 0))
        self.assertNotEqual(row['unknownCode'], 0)
        self.assertEqual(row['focusRootHwnd'], -1)
        self.assertEqual(fixture.events[-1], ('GetGUIThreadInfo', 404))

    def test_api_failure_is_a_fixed_prefix_with_no_exception_details(self):
        fixture = NativeFixture(self.module, fail='GetGUIThreadInfo:404')
        row = fixture.snapshot()
        self.assertEqual((row['unknownCode'], row['failedApiCode']), (4, 8))
        self.assertEqual(row['focusTid'], 404)
        self.assertEqual(row['actualFocusHwnd'], -1)
        self.assertEqual(PrivateError.reads, [])

    def test_source_declares_only_four_read_only_native_apis_and_no_private_collection(self):
        tree = ast.parse((E2E/'native_focus_snapshot.py').read_bytes())
        names = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                 and type(node.value) is str and node.value.startswith('Get')}
        self.assertEqual(names, {'GetForegroundWindow', 'GetWindowThreadProcessId', 'GetAncestor', 'GetGUIThreadInfo'})
        forbidden = {'SetForegroundWindow', 'SetFocus', 'AttachThreadInput', 'AllowSetForegroundWindow',
            'GetWindowTextW', 'GetClassNameW', 'environ', 'argv', 'args', '__dict__', '_ready',
            'prepare', 'evaluate', 'new_cdp_session', 'bind_process', '_bind_pid'}
        self.assertFalse(forbidden & {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)})

    def test_guard_failure_does_not_erase_observed_prefix_or_inspect_exception(self):
        for number in (1, 2):
            fixture = NativeFixture(self.module, guard_fail=number)
            row = fixture.snapshot()
            with self.subTest(number=number):
                self.assertEqual(row['unknownCode'], 5)
                self.assertEqual(row['guardAfter'], -1)
                self.assertEqual(row['foregroundHwnd'], -1 if number == 1 else 12)
        self.assertEqual(PrivateError.reads, [])

    def test_no_foreground_is_observed_zero_not_fabricated_unknown_zero(self):
        fixture = NativeFixture(self.module, foreground=0)
        row = fixture.snapshot()
        self.assertEqual(row['foregroundHwnd'], 0)
        self.assertEqual(row['foregroundPid'], -1)
        self.assertNotEqual(row['knownMask'], 0)
        self.assertNotEqual(row['unknownCode'], 0)

    def test_failure_row_is_closed_bounded_diagnostic_and_rejects_untrusted_shapes(self):
        row = NativeFixture(self.module).snapshot()
        result = self.module.failure_observation(row, None, 2, False)
        self.assertEqual(set(result), {'schemaVersion', 'diagnosticOnly', 'acceptanceEligible',
            'generationQualified', 'observationAtomic', 'attempt', 'domEvaluationCompleted', 'before', 'after'})
        self.assertEqual((result['acceptanceEligible'], result['generationQualified'], result['observationAtomic']), (0, 0, False))
        self.assertEqual(result['after']['knownMask'], 0)
        self.assertLessEqual(len(json.dumps(result).encode('ascii')), 4096)
        for invalid in ({**row, 'private': PrivateError()}, {**row, 'focusPid': True},
                        {**row, 'focusTid': -2}, {**row, 'focusHwnd': 1}, {**row, 'focusTid': 2**65}):
            self.assertIsNone(self.module.failure_observation(invalid, row, 1, True))
        self.assertIsNone(self.module.failure_observation(row, row, True, True))
        self.assertIsNone(self.module.failure_observation(row, row, 1, 1))
        self.assertEqual(PrivateError.reads, [])


def entry(sequence, *, snapshot_failure=False, writer_failure=False, native=None, expire_after_dom=False):
    module = importlib.import_module('native_focus_snapshot')
    policy_tree = ast.parse((E2E/'native_document_policy.py').read_bytes())
    names = {'double_checked_action', 'require_focus_map', 'focus_map_failure_observation'}
    policy = types.ModuleType('native_document_policy')
    policy.copy = copy
    exec(compile(ast.Module(body=[node for node in policy_tree.body if isinstance(node, ast.FunctionDef)
        and node.name in names], type_ignores=[]), '<synthetic-policy>', 'exec'), policy.__dict__)
    method = next(node for node in ast.walk(ast.parse((E2E/'native_document_windows.py').read_bytes()))
        if isinstance(node, ast.FunctionDef) and node.name == 'prepare')
    events, records, snapshot_rows, deadlines = [], [], [], []
    primary = PrivateError('synthetic-primary-detail')
    attempt = 0
    real_snapshot = module.snapshot

    def rows():
        nonlocal attempt
        events.append('dom')
        result = sequence[attempt]
        attempt += 1
        if expire_after_dom:
            native.now = 111.0
        if isinstance(result, BaseException):
            raise result
        return result

    def snapshot(window, deadline):
        events.append('snapshot')
        deadlines.append(deadline)
        if snapshot_failure:
            raise KeyboardInterrupt()
        if native is not None:
            return real_snapshot(native.window, deadline)
        value = module.unknown_snapshot()
        value['foregroundHwnd'] = len(snapshot_rows) + 1
        snapshot_rows.append(value)
        return value

    def record(operation, value):
        if writer_failure and operation == 'focus-map-native-around-dom-numeric':
            raise KeyboardInterrupt()
        records.append((operation, value))

    def until(predicate, *, timeout, pump):
        if timeout != 10:
            raise AssertionError('Changed original timeout')
        for number in range(len(sequence)):
            try:
                result = predicate()
            except (AssertionError, RuntimeError):
                if number + 1 < len(sequence):
                    pump(.1)
                    continue
                raise primary
            if result:
                return result
        raise primary

    def guarded(key, value):
        events.append('dom-guard')
        return policy.require_focus_map(key, value)

    wrapper = types.SimpleNamespace(set_focus=lambda: events.append('focus'))
    desktop = types.SimpleNamespace(window=lambda **unused: types.SimpleNamespace(wrapper_object=lambda: wrapper))
    bound = types.SimpleNamespace(owner=types.SimpleNamespace(desktop=desktop, _record=record, _focus_rows=rows),
        hwnd=12, key='A', _editor=lambda: events.append('editor'),
        _point_observation=lambda: {'point': [1, 2]}, _ready=lambda: events.append('ready') or 123,
        page=types.SimpleNamespace(wait_for_timeout=lambda value: events.append('pump')))
    driver = types.ModuleType('driver'); driver.until = until
    native_input = types.ModuleType('pywinauto')
    native_input.mouse = types.SimpleNamespace(click=lambda **unused: events.append('click'))
    namespace = {'double_checked_action': policy.double_checked_action, 'require_focus_map': guarded}
    exec(compile(ast.Module(body=[method], type_ignores=[]), '<synthetic-prepare>', 'exec'), namespace)
    output = io.StringIO()
    result = error = None
    loader = native.load if native is not None else mock.Mock(side_effect=AssertionError('Unexpected native load'))
    with mock.patch.dict(sys.modules, {'driver': driver, 'pywinauto': native_input, 'native_document_policy': policy}), \
            mock.patch.object(module, 'snapshot', snapshot), mock.patch('time.monotonic', side_effect=lambda: native.now if native else 100.0), \
            mock.patch.object(module.ctypes, 'WinDLL', loader, create=True), mock.patch('os.environ', NoEnvironment()), \
            contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            result = namespace['prepare'](bound)
        except BaseException as caught:
            error = caught
    return types.SimpleNamespace(events=events, records=records, rows=snapshot_rows, deadlines=deadlines,
        primary=primary, error=error, result=result, output=output.getvalue())


def dom(target=True, other=True):
    return [{'pageKey': 'A', 'focused': target}, {'pageKey': 'B', 'focused': other}]


class EntryTests(unittest.TestCase):
    def setUp(self):
        PrivateError.reads = []

    def test_snapshots_bracket_the_same_dom_attempt_without_changing_original_failure(self):
        result = entry([dom()])
        self.assertIs(result.error, result.primary)
        self.assertEqual(result.events, ['editor', 'focus', 'click', 'snapshot', 'dom', 'snapshot', 'dom-guard'])
        self.assertEqual(result.deadlines, [110.0, 110.0])
        self.assertEqual([name for name, _ in result.records], ['editor-physical-focus-click',
            'focus-map-failure-numeric', 'focus-map-native-around-dom-numeric'])
        row = result.records[-1][1]
        self.assertEqual((row['attempt'], row['domEvaluationCompleted']), (1, True))
        self.assertEqual((row['before']['foregroundHwnd'], row['after']['foregroundHwnd']), (1, 2))
        self.assertEqual(result.output, '')
        self.assertEqual(PrivateError.reads, [])

    def test_last_failed_dom_attempt_never_receives_previous_attempt_snapshots(self):
        result = entry([dom(), RuntimeError()])
        self.assertIs(result.error, result.primary)
        row = result.records[-1][1]
        self.assertEqual((row['attempt'], row['domEvaluationCompleted']), (2, False))
        self.assertEqual((row['before']['foregroundHwnd'], row['after']['foregroundHwnd']), (3, 4))
        self.assertEqual(result.deadlines, [110.0] * 4)
        self.assertEqual(result.records[-2][1]['countsKnown'], False)

    def test_dom_overrun_prevents_after_snapshot_queries_and_never_renews_deadline(self):
        fixture = NativeFixture(importlib.import_module('native_focus_snapshot'))
        result = entry([dom()], native=fixture, expire_after_dom=True)
        self.assertIs(result.error, result.primary)
        row = result.records[-1][1]
        self.assertEqual((row['before']['unknownCode'], row['after']['unknownCode']), (0, 2))
        self.assertEqual(row['after']['knownMask'], 0)
        self.assertEqual(result.deadlines, [110.0, 110.0])
        self.assertEqual(fixture.guards, 2)  # Only the completed pre-DOM snapshot.
        self.assertEqual(sum(name == 'load' for name, _ in fixture.events), 1)

    def test_optional_observer_or_writer_failure_does_not_replace_original_exception(self):
        for options in ({'snapshot_failure': True}, {'writer_failure': True}):
            result = entry([dom()], **options)
            self.assertIs(result.error, result.primary)
            self.assertEqual(result.output, '')
        self.assertEqual(PrivateError.reads, [])

    def test_success_keeps_unique_dom_guard_and_final_ready_and_writes_no_diagnostic(self):
        for failed_observer in (False, True):
            result = entry([dom(True, False)], snapshot_failure=failed_observer)
            self.assertIsNone(result.error)
            self.assertEqual(result.result, 123)
            self.assertEqual(result.events, ['editor', 'focus', 'click', 'snapshot', 'dom', 'snapshot', 'dom-guard', 'ready'])
            self.assertEqual([name for name, _ in result.records], ['editor-physical-focus-click'])


if __name__ == '__main__':
    unittest.main()
