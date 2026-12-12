"""Synthetic Win32 session/input-desktop observations; no real Windows calls."""
import ctypes
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def module():
    spec = importlib.util.spec_from_file_location('desktop_observation_under_test', ROOT / 'e2e/runner-ready.py')
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


class Function:
    def __init__(self, function): self.function = function
    def __call__(self, *args): return self.function(*args)


class Fixture:
    def __init__(self):
        self.now = 0.; self.last_error = 0; self.calls = []; self.closed = []
        self.foreground = 303; self.foreground_reads = 0; self.after_foreground = 303
        self.session = 0; self.foreground_session = 0; self.fail = None
        self.needed = 4; self.input_value = 1; self.thread_input_value = 1
        self.slow_open = False; self.owned_exists = True; self.close_ok = True
        def api(name, function):
            def invoke(*args): self.calls.append(name); return function(*args)
            return Function(invoke)
        self.kernel = SimpleNamespace(
            GetCurrentProcessId=api('GetCurrentProcessId', lambda: 111),
            GetCurrentThreadId=api('GetCurrentThreadId', lambda: 11),
            ProcessIdToSessionId=api('ProcessIdToSessionId', self.process_session))
        self.user = SimpleNamespace(
            GetForegroundWindow=api('GetForegroundWindow', self.current_foreground),
            IsWindow=api('IsWindow', lambda hwnd: self.owned_exists if hwnd == 202 else hwnd == 303),
            GetWindowThreadProcessId=api('GetWindowThreadProcessId', self.window_owner),
            GetThreadDesktop=api('GetThreadDesktop', self.thread_desktop),
            OpenInputDesktop=api('OpenInputDesktop', self.open_input),
            GetUserObjectInformationW=api('GetUserObjectInformationW', self.user_info),
            CloseDesktop=api('CloseDesktop', self.close_input))

    def current_foreground(self):
        self.foreground_reads += 1
        return self.foreground if self.foreground_reads == 1 else self.after_foreground

    def window_owner(self, hwnd, target):
        if hwnd not in (202, 303): raise AssertionError('No changed/foreign HWND search is permitted')
        target._obj.value = 111 if hwnd == 202 else 333
        return 11 if hwnd == 202 else 33

    def process_session(self, pid, target):
        if pid not in (111, 333): raise AssertionError('No changed/foreign PID query is permitted')
        if self.fail == ('session', pid): self.last_error = 5; return 0
        target._obj.value = self.session if pid == 111 else self.foreground_session
        return 1

    def thread_desktop(self, tid):
        if self.fail == ('desktop', tid): self.last_error = 6; return 0
        return 1000 + tid

    def open_input(self, flags, inherit, access):
        if (flags, inherit, access) != (0, False, 1): raise AssertionError('Only noninheritable read access is permitted')
        if self.fail == 'open': self.last_error = 5; return 0
        if self.slow_open: self.now = 2.
        return 9001

    def user_info(self, handle, index, output, size, needed):
        if index != 6 or size != 4: raise AssertionError('Only UOI_IO BOOL is permitted; never names')
        if self.fail == ('info', handle): self.last_error = 5; return 0
        ctypes.cast(output, ctypes.POINTER(ctypes.c_int32))[0] = self.input_value if handle == 9001 else self.thread_input_value
        needed._obj.value = self.needed
        return 1

    def close_input(self, handle):
        if handle != 9001: raise AssertionError('Borrowed GetThreadDesktop handle must never be closed')
        self.closed.append(handle)
        if not self.close_ok: self.last_error = 6
        return int(self.close_ok)

    def run(self, value, *, deadline=65.):
        function = getattr(value, 'focus_desktop_input_observation', None)
        if not callable(function): raise AssertionError('Missing bounded session/input-desktop observer')
        with patch.object(value.ctypes, 'WinDLL', side_effect=lambda name, **kwargs:
                          self.user if name == 'user32' else self.kernel, create=True), \
                patch.object(value.ctypes, 'get_last_error', lambda: self.last_error, create=True):
            return function(202, 111, 11, 303, deadline, clock=lambda: self.now)


class DesktopObservationTests(unittest.TestCase):
    def test_sessions_zero_and_input_bits_are_known_without_identity_or_permission_authority(self):
        fixture = Fixture(); result = fixture.run(module())
        self.assertEqual(result['sessions'], [0, 0, 0])
        self.assertEqual((result['sessionKnownMask'], result['sessionMatchKnownMask'], result['sessionMatchMask']), (7, 6, 6))
        self.assertEqual((result['desktopReadKnownMask'], result['desktopReceivingInputMask']), (7, 7))
        self.assertEqual((result['inputDesktopOpened'], result['inputDesktopReceivingInput'], result['inputDesktopStillInput']), (1, 1, 1))
        self.assertEqual((result['identityStable'], result['driftObserved'], result['inputHandleClosed']), (1, 0, 1))
        self.assertEqual(fixture.closed, [9001])
        for name in ('generationQualified', 'policyQualified', 'acceptanceEligible', 'observationAtomic'):
            self.assertEqual(result[name], 0)

    def test_session_mismatch_and_successful_false_input_are_not_unknown_or_desktop_identity(self):
        fixture = Fixture(); fixture.foreground_session = 8; fixture.thread_input_value = 0
        result = fixture.run(module())
        self.assertEqual(result['sessions'], [0, 0, 8])
        self.assertEqual((result['sessionMatchKnownMask'], result['sessionMatchMask']), (6, 2))
        self.assertEqual((result['desktopReadKnownMask'], result['desktopReceivingInputMask']), (7, 0))
        self.assertEqual(result['desktopErrors'], [0] * 6)

    def test_denied_session_or_desktop_read_stays_numeric_unknown_without_retry(self):
        for failure in (('session', 333), ('desktop', 33), ('info', 1011), 'open'):
            with self.subTest(failure=failure):
                fixture = Fixture(); fixture.fail = failure; result = fixture.run(module())
                if failure == ('session', 333):
                    self.assertEqual(result['sessions'], [0, 0, -1]); self.assertEqual(result['sessionErrors'][2], 5)
                elif failure == ('desktop', 33):
                    self.assertEqual(result['desktopReadKnownMask'], 3); self.assertEqual(result['desktopErrors'][2], 6)
                elif failure == ('info', 1011):
                    self.assertEqual(result['desktopReadKnownMask'], 4); self.assertEqual(result['desktopErrors'][3:5], [5, 5])
                else:
                    self.assertEqual(result['inputDesktopOpened'], 0); self.assertEqual(result['inputErrors'][0], 5)
                    self.assertEqual((result['inputDesktopReceivingInput'], result['inputHandleClosed']), (-1, -1))
                self.assertLessEqual(fixture.calls.count('OpenInputDesktop'), 1)
                self.assertEqual(fixture.closed, [] if failure == 'open' else [9001])

    def test_expired_entry_makes_no_windows_call(self):
        fixture = Fixture(); fixture.now = 66.; result = fixture.run(module())
        self.assertEqual(result['expired'], 1); self.assertEqual(fixture.calls, [])
        self.assertEqual(result['sessions'], [-1] * 3)

    def test_handle_acquired_before_post_call_expiry_is_still_closed_once(self):
        fixture = Fixture(); fixture.slow_open = True; result = fixture.run(module())
        self.assertEqual((result['expired'], result['inputDesktopOpened'], result['inputHandleClosed']), (1, 1, 1))
        self.assertEqual(result['sessions'], [-1] * 3); self.assertEqual(fixture.closed, [9001])

    def test_changed_foreground_invalidates_roles_without_following_the_new_window(self):
        fixture = Fixture(); fixture.after_foreground = 404; result = fixture.run(module())
        self.assertEqual((result['identityStable'], result['driftObserved']), (0, 1))
        self.assertEqual(result['sessions'], [-1] * 3)
        self.assertEqual((result['sessionKnownMask'], result['desktopReadKnownMask']), (0, 0))
        self.assertEqual(fixture.closed, [9001])

    def test_missing_original_owned_window_never_queries_new_role_or_opens_input_desktop(self):
        fixture = Fixture(); fixture.owned_exists = False; result = fixture.run(module())
        self.assertEqual((result['identityStable'], result['driftObserved']), (0, 1))
        self.assertNotIn('ProcessIdToSessionId', fixture.calls); self.assertNotIn('OpenInputDesktop', fixture.calls)

    def test_original_owned_pid_tid_drift_clears_roles_without_following_the_new_identity(self):
        fixture = Fixture(); original = fixture.window_owner; owned_reads = []
        def owner(hwnd, target):
            if hwnd == 202:
                owned_reads.append(hwnd)
                if len(owned_reads) == 2:
                    target._obj.value = 222; return 22
            return original(hwnd, target)
        fixture.user.GetWindowThreadProcessId = Function(owner)
        result = fixture.run(module())
        self.assertEqual((result['identityStable'], result['driftObserved']), (0, 1))
        self.assertEqual(result['sessions'], [-1] * 3); self.assertEqual(fixture.closed, [9001])

    def test_unreadable_original_foreground_identity_stays_unknown_not_stable(self):
        fixture = Fixture(); original = fixture.window_owner
        def owner(hwnd, target):
            if hwnd == 303: fixture.last_error = 5; return 0
            return original(hwnd, target)
        fixture.user.GetWindowThreadProcessId = Function(owner)
        result = fixture.run(module())
        self.assertEqual((result['identityStable'], result['driftObserved']), (-1, 0))
        self.assertEqual(result['identityErrors'][1], 5)
        self.assertEqual(result['sessionKnownMask'], 0); self.assertEqual(fixture.closed, [])

    def test_wrong_bool_output_length_is_unknown_and_close_failure_is_separate(self):
        fixture = Fixture(); fixture.needed = 8; fixture.close_ok = False; result = fixture.run(module())
        self.assertEqual(result['desktopReadKnownMask'], 0)
        self.assertEqual(result['inputDesktopReceivingInput'], -1)
        self.assertEqual(result['inputHandleClosed'], 0); self.assertEqual(result['inputErrors'][3], 6)
        self.assertEqual(fixture.closed, [9001])

    def test_numeric_packet_has_no_names_handles_pids_or_text_and_no_raw_exception(self):
        fixture = Fixture()
        class Failure(Exception):
            def __str__(self): raise AssertionError('No exception text')
            def __repr__(self): raise AssertionError('No exception repr')
        fixture.user.GetUserObjectInformationW = Function(lambda *args: (_ for _ in ()).throw(Failure()))
        result = fixture.run(module()); data = json.dumps(result)
        for value in ('9001', '1011', '1033', '111', '333', 'Default', 'WinSta', 'Failure'):
            self.assertNotIn(value, data)
        self.assertEqual(fixture.closed, [9001]); self.assertEqual(result['identityStable'], -1)
        def numeric(value):
            return (type(value) in (int, bool) or type(value) is list and all(numeric(v) for v in value)
                    or type(value) is dict and all(numeric(v) for v in value.values()))
        self.assertTrue(numeric(result)); self.assertLess(len(data), 2048)


class OriginalFlowTests(unittest.TestCase):
    def test_optional_observer_is_after_original_result_and_receives_original_65_second_deadline(self):
        import test_runner_ready as original
        for returned in (True, False):
            value = original.module(); fixture = original.MaskedStartupFixture(value, baseline=True, expires=1)
            fixture.setter = returned; calls = []
            def observe(*args, **kwargs):
                self.assertEqual(len(fixture.calls), 1)
                self.assertIn('foregroundMatched', fixture.probe.last_focus_probe_result)
                calls.append((args, kwargs)); return {'schemaVersion': 1}
            with patch.object(value, 'focus_desktop_input_observation', side_effect=observe, create=True):
                result = fixture.run()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], (500, 100, 101, result['foregroundAfter'], 65.))
            self.assertEqual(result['setForegroundReturned'], returned)
            self.assertEqual(result['foregroundMatched'], returned)
            self.assertTrue(result['ownedWindowRemoved']); self.assertFalse(fixture.probe_exists)

    def test_optional_observer_exception_cannot_change_original_result_or_owned_cleanup(self):
        import test_runner_ready as original
        value = original.module(); fixture = original.MaskedStartupFixture(value, baseline=True, expires=1)
        fixture.setter = False
        with patch.object(value, 'focus_desktop_input_observation', side_effect=RuntimeError('Synthetic observer failure'), create=True):
            result = fixture.run()
        self.assertFalse(result['setForegroundReturned']); self.assertFalse(result['foregroundMatched'])
        self.assertTrue(result['ownedWindowRemoved']); self.assertEqual(len(fixture.calls), 1)

    def test_original_setter_failure_precedes_any_new_observation_and_keeps_cleanup(self):
        import test_runner_ready as original
        value = original.module(); fixture = original.MaskedStartupFixture(value, baseline=True, expires=1)
        error = ValueError('Synthetic original setter failure')
        def fail(hwnd): raise error
        fixture.user.SetForegroundWindow = original.ApiCall(fail)
        with patch.object(value, 'focus_desktop_input_observation', create=True) as observer:
            with self.assertRaises(ValueError) as captured: fixture.run()
        self.assertIs(captured.exception, error); observer.assert_not_called()
        self.assertTrue(fixture.probe.last_focus_probe_result['ownedWindowRemoved'])


if __name__ == '__main__': unittest.main()
