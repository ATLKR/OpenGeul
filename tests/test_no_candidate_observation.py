"""No-candidate phase prefixes: fixed synthetic APIs, no OS focus or environment."""
import contextlib
import copy
import ctypes
import io
import json
from unittest import mock
import unittest

from test_runner_ready import ApiCall, MaskedStartupFixture, module


class Poison(ValueError):
    reads = []
    def __str__(self):
        self.reads.append(1)
        raise AssertionError()
    def __repr__(self):
        self.reads.append(2)
        raise AssertionError()
    def __getattribute__(self, name):
        if name in ('args', '__dict__', '__traceback__'):
            type(self).reads.append(3)
            raise AssertionError()
        return BaseException.__getattribute__(self, name)


class Selection(dict):
    def __init__(self, *, fail_publish=False, fail_diagnostic=False):
        super().__init__()
        self.fail_publish, self.fail_diagnostic = fail_publish, fail_diagnostic
        self.primary = Poison('SYNTHETIC_PRIVATE_DETAIL')
    def __setitem__(self, key, value):
        if key == 'noCandidateObservation' and self.fail_diagnostic:
            raise KeyboardInterrupt()
        if key == 'noCandidateBaseline' and self.fail_publish:
            raise self.primary
        return super().__setitem__(key, value)


def fixture():
    value = module()
    result = MaskedStartupFixture(value, baseline=True, expires=0)
    result.probe.windows = lambda: {'foregroundHwnd': 20,
        'windows': [copy.deepcopy(result.desktop)], 'truncated': False}
    return result


def direct(value, selection, *, window=None, foreground=20, clock_reads=None):
    windows = {'foregroundHwnd': foreground, 'windows': [copy.deepcopy(value.desktop if window is None else window)]}
    last_error = [0]
    output = io.StringIO()
    result = error = None
    def clock():
        if clock_reads is not None: clock_reads.append(1)
        return value.clock
    with mock.patch.object(value.value.time, 'monotonic', clock), \
            mock.patch.object(value.value.ctypes, 'set_last_error', lambda n: last_error.__setitem__(0, n), create=True), \
            mock.patch.object(value.value.ctypes, 'get_last_error', lambda: last_error[0], create=True), \
            mock.patch.object(value.value, 'Path', value.file_for_path), \
            mock.patch.object(value.value.subprocess, 'run', value.signature), \
            contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            result = value.probe.startup_no_candidate_foreground(windows, 500, deadline=65, selection=selection)
        except BaseException as caught:
            error = caught
    return result, error, output.getvalue()


class NoCandidateObservationTests(unittest.TestCase):
    def setUp(self):
        Poison.reads = []

    def cleanup(self, value):
        guard = getattr(value.probe, '_startup_activation_guard', None)
        if guard and guard['baseline']:
            value.kernel.CloseHandle(guard['baseline'][2])
            guard['baseline'] = None
        value.directory.cleanup()

    def observation(self, selection):
        self.assertIn('noCandidateObservation', selection)
        row = selection['noCandidateObservation']
        self.assertEqual(set(row), {'schemaVersion', 'diagnosticOnly', 'acceptanceEligible',
            'callerPhaseCode', 'sourceCallsiteCode', 'enteredMask', 'completedMask',
            'firstFailureKnown', 'firstFailureCallsiteCode', 'handedOff',
            'baseline1KnownMask', 'baseline1SuccessMask', 'baseline1ExceptionMask',
            'baseline2KnownMask', 'baseline2SuccessMask', 'baseline2ExceptionMask',
            'cleanupEntered', 'cleanupCallReturned', 'cleanupRaised'})
        self.assertTrue(all(type(number) is int for number in row.values()))
        self.assertEqual((row['schemaVersion'], row['diagnosticOnly'], row['acceptanceEligible']), (1, 1, 0))
        self.assertLess(len(json.dumps(row).encode()), 2048)
        self.assertNotIn('SYNTHETIC_PRIVATE_DETAIL', json.dumps(row))
        return row

    def test_valid_progman_completes_all_sites_and_reuses_both_existing_held_api_reads(self):
        value = fixture(); selection = Selection()
        self.addCleanup(self.cleanup, value)
        _, error, output = direct(value, selection)
        self.assertIsNone(error)
        row = self.observation(selection)
        self.assertEqual((row['enteredMask'], row['completedMask']), (2047, 2047))
        self.assertEqual((row['sourceCallsiteCode'], row['firstFailureKnown'], row['handedOff']), (11, 0, 1))
        self.assertEqual((row['baseline1KnownMask'], row['baseline1SuccessMask'], row['baseline2KnownMask'], row['baseline2SuccessMask']), (15, 15, 15, 15))
        self.assertEqual((row['cleanupEntered'], row['cleanupCallReturned'], row['cleanupRaised']), (0, -1, -1))
        self.assertEqual((value.opened, value.closed), ([(0x1000, False, 300)], []))
        self.assertEqual(output, '')

    def test_zero_branch_keeps_nonexecuted_sites_unknown(self):
        value = fixture(); selection = Selection(); value.fore = 0
        self.addCleanup(self.cleanup, value)
        _, error, _ = direct(value, selection, foreground=0)
        self.assertIsNone(error)
        row = self.observation(selection)
        self.assertEqual((row['enteredMask'], row['completedMask']), (1027, 1027))
        self.assertEqual((row['baseline1KnownMask'], row['baseline2KnownMask']), (0, 0))
        self.assertEqual(value.opened, [])

    def test_owned_branch_keeps_original_identity_and_nonexecuted_sites_unknown(self):
        value = fixture(); selection = Selection(); value.fore = 500
        owned = {**value.desktop, 'hwnd': 500, 'processId': 100, 'threadId': 101,
            'title': 'OpenGeul CI owned focus probe', 'className': 'OpenGeulRunnerReadyOwnedProbe_100'}
        value.probe.startup_window = lambda *a, **k: copy.deepcopy(owned)
        self.addCleanup(self.cleanup, value)
        _, error, _ = direct(value, selection, window=owned, foreground=500)
        self.assertIsNone(error)
        row = self.observation(selection)
        self.assertEqual((row['enteredMask'], row['completedMask']), (1027, 1027))
        self.assertEqual(row['baseline1KnownMask'], 0)
        self.assertEqual(value.probe._startup_activation_guard['allowed'], (0, 500))

    def test_success_keeps_original_native_query_order_and_exact_clock_read_count(self):
        value = fixture(); selection = Selection(); calls = []; clock_reads = []
        self.addCleanup(self.cleanup, value)
        for library in (value.user, value.kernel):
            for name, original in vars(library).items():
                def query(*args, name=name, original=original):
                    calls.append(name)
                    return original(*args)
                setattr(library, name, ApiCall(query))
        _, error, _ = direct(value, selection, clock_reads=clock_reads)
        self.assertIsNone(error)
        baseline = ['GetProcessTimes', 'IsWow64Process2', 'GetExitCodeProcess', 'ProcessIdToSessionId',
            'IsWindow', 'GetWindowThreadProcessId', 'GetWindowTextW', 'GetClassNameW', 'IsWindowVisible', 'IsWindowEnabled']
        self.assertEqual(calls, ['GetForegroundWindow', 'OpenProcess'] + baseline * 2 + ['GetForegroundWindow'])
        self.assertEqual(len(clock_reads), 13)

    def test_original_failures_at_all_eleven_sites_keep_primary_and_bounded_prefix(self):
        for site in range(1, 12):
            value = fixture(); selection = Selection(fail_publish=site == 11)
            primary = selection.primary
            original_native = value.probe.startup_native_call
            original_image = value.probe.bound_image
            def native(function, *args, **kwargs):
                current = selection.get('noCandidateObservation', {}).get('sourceCallsiteCode')
                if current == site and site in (1, 6, 9, 10): raise primary
                return original_native(function, *args, **kwargs)
            value.probe.startup_native_call = native
            if site == 2: value.desktop['className'] = 'Other'
            if site == 3: value.probe.windows_directory = lambda: (_ for _ in ()).throw(primary)
            if site == 4: value.probe.startup_bound_process = lambda *a, **k: (_ for _ in ()).throw(primary)
            if site == 5: value.kernel.OpenProcess = ApiCall(lambda *a: (_ for _ in ()).throw(primary))
            if site == 7: value.probe.bound_image = lambda *a, **k: (_ for _ in ()).throw(primary)
            if site == 8:
                def changed_image(*args, **kwargs):
                    result = original_image(*args, **kwargs)
                    result['sha256'] = '0' * 64
                    return result
                value.probe.bound_image = changed_image
            try:
                _, error, output = direct(value, selection)
                with self.subTest(site=site):
                    self.assertIsInstance(error, ValueError)
                    if site not in (2, 8): self.assertIs(error, primary)
                    row = self.observation(selection)
                    self.assertEqual((row['firstFailureKnown'], row['firstFailureCallsiteCode']), (1, site))
                    self.assertEqual(row['sourceCallsiteCode'], site)
                    self.assertFalse(row['completedMask'] & (1 << (site - 1)))
                    self.assertEqual(row['handedOff'], 0)
                    self.assertEqual(value.closed, [22] if site >= 6 else [])
                    self.assertEqual(output, '')
            finally: self.cleanup(value)
        self.assertEqual(Poison.reads, [])

    def test_existing_api_false_has_exact_known_prefix_and_no_following_api(self):
        apis = ('GetProcessTimes', 'IsWow64Process2', 'GetExitCodeProcess', 'ProcessIdToSessionId')
        for index, name in enumerate(apis):
            value = fixture(); selection = Selection(); calls = []
            for candidate in apis:
                original = getattr(value.kernel, candidate)
                def query(*args, candidate=candidate, original=original):
                    calls.append(candidate)
                    return False if candidate == name else original(*args)
                setattr(value.kernel, candidate, ApiCall(query))
            try:
                _, error, _ = direct(value, selection)
                self.assertIsInstance(error, ValueError)
                row = self.observation(selection)
                self.assertEqual(row['firstFailureCallsiteCode'], 6)
                self.assertEqual(row['baseline1KnownMask'], (1 << (index + 1)) - 1)
                self.assertEqual(row['baseline1SuccessMask'], (1 << index) - 1)
                self.assertEqual(calls, list(apis[:index + 1]))
                self.assertEqual(value.closed, [22])
            finally: self.cleanup(value)

    def test_open_success_then_original_post_deadline_failure_still_closes_once(self):
        value = fixture(); selection = Selection(); original = value.kernel.OpenProcess
        def opened(*args):
            handle = original(*args)
            value.clock = 66
            return handle
        value.kernel.OpenProcess = ApiCall(opened)
        self.addCleanup(self.cleanup, value)
        _, error, _ = direct(value, selection)
        self.assertIsInstance(error, ValueError)
        row = self.observation(selection)
        self.assertEqual(row['firstFailureCallsiteCode'], 5)
        self.assertEqual((row['cleanupEntered'], row['cleanupCallReturned']), (1, 1))
        self.assertEqual(value.closed, [22])

    def test_each_existing_api_exception_preserves_both_slot_prefixes_without_formatting(self):
        apis = ('GetProcessTimes', 'IsWow64Process2', 'GetExitCodeProcess', 'ProcessIdToSessionId')
        for slot in (1, 2):
            for index, name in enumerate(apis):
                value = fixture(); selection = Selection(); primary = Poison(); calls = []
                for candidate in apis:
                    original = getattr(value.kernel, candidate)
                    def query(*args, candidate=candidate, original=original):
                        calls.append(candidate)
                        site = selection.get('noCandidateObservation', {}).get('sourceCallsiteCode')
                        if candidate == name and site == (6 if slot == 1 else 9): raise primary
                        return original(*args)
                    setattr(value.kernel, candidate, ApiCall(query))
                try:
                    _, error, _ = direct(value, selection)
                    self.assertIs(error, primary)
                    row = self.observation(selection)
                    self.assertEqual(row['firstFailureCallsiteCode'], 6 if slot == 1 else 9)
                    self.assertEqual(row['baseline'+str(slot)+'KnownMask'], (1 << index) - 1)
                    self.assertEqual(row['baseline'+str(slot)+'SuccessMask'], (1 << index) - 1)
                    self.assertEqual(row['baseline'+str(slot)+'ExceptionMask'], 1 << index)
                    self.assertEqual(calls, (list(apis) if slot == 2 else []) + list(apis[:index + 1]))
                    self.assertEqual(value.closed, [22])
                finally: self.cleanup(value)
        self.assertEqual(Poison.reads, [])

    def test_cleanup_raise_is_separate_and_does_not_relabel_the_first_body_failure(self):
        value = fixture(); selection = Selection(); first = Poison(); cleanup = RuntimeError()
        value.probe.bound_image = lambda *a, **k: (_ for _ in ()).throw(first)
        value.kernel.CloseHandle = ApiCall(lambda handle: (_ for _ in ()).throw(cleanup))
        self.addCleanup(value.directory.cleanup)
        _, error, _ = direct(value, selection)
        self.assertIs(error, cleanup)  # Preserve the original finally semantics.
        row = self.observation(selection)
        self.assertEqual(row['firstFailureCallsiteCode'], 7)
        self.assertEqual((row['cleanupEntered'], row['cleanupCallReturned'], row['cleanupRaised']), (1, 0, 1))
        self.assertEqual(Poison.reads, [])

    def test_observer_storage_failure_keeps_original_success_and_focus_firstfailure_shape(self):
        value = fixture(); selection = Selection(fail_diagnostic=True)
        self.addCleanup(self.cleanup, value)
        _, error, _ = direct(value, selection)
        self.assertIsNone(error)
        self.assertNotIn('noCandidateObservation', selection)
        value = fixture()
        value.probe.startup_bound_process = lambda *a, **k: (_ for _ in ()).throw(Poison())
        with self.assertRaises(Poison): value.run()
        result = value.probe.last_focus_probe_result
        self.assertEqual(set(result['firstFailure']), {'errorType', 'failureCode'})
        self.assertTrue(result['ownedWindowRemoved'])
        self.assertEqual((value.shows, value.calls), ([], []))
        self.assertEqual(Poison.reads, [])


if __name__ == '__main__': unittest.main()
