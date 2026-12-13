"""Source-qualified cached primary capture at the public synthetic UIA boundary."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT, ROOT / 'suite/tests', ROOT / 'suite/e2e'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
import test_owned_native_menu as F
import native_menu_source_selection as selected
SOURCE = ROOT / 'suite/e2e/owned_native_menu.py'

def slots(admission):
    prepared = object.__new__(selected.PreparedSourceMenu)
    object.__setattr__(prepared, 'admission', admission)
    selection = object.__new__(selected.SourceMenuSelection)
    object.__setattr__(selection, 'prepared', prepared)
    return selection

class COMError(Exception):

    def __init__(self):
        self.reads = 0

    @property
    def hresult(self):
        self.reads += 1
        if self.reads != 1:
            raise AssertionError('A cached capture must not reread HRESULT')
        return -2146233083

    def __str__(self):
        raise AssertionError('Exception text is not numeric evidence')

class SourceQualifiedPrimaryCaptureTests(unittest.TestCase):

    def fixture(self):
        owner = F.OwnedNativeMenuTests(methodName='runTest')
        self.addCleanup(owner.doCleanups)
        with patch.object(F, 'SOURCE', SOURCE):
            m, api, process, record, clock, b = owner.real_chrome_fixture()
        admission = object()
        selection = slots(admission)
        process.opengeul_source_menu_selection = selection
        p = b.probe
        p.source_selection = p._source_bound_selection = selection
        p._source_process = process
        p._native_point_profile_version = 4
        p._native_identity_diagnostic = 0
        p._active_target = 'save'
        p._identity_scope = dict(startedAt=1.0, deadline=6.0, operation='open-escape', gesture=True)
        value = dict(uiaInterop=p.interop, startedAt=1.0, deadline=6.0, command='open-escape', gesture=True)
        return (m, api, process, record, clock, b, admission, value)

    def fail_getter(self, m, p):
        error = COMError()
        calls = []

        def getter():
            calls.append(1)
            raise error
        with self.assertRaises(COMError) as caught:
            m._getter_call_site(p, 1, p._uia_call, 8, getter)
        self.assertIs(caught.exception, error)
        self.assertEqual(error.reads, 1)
        return (error, calls)

    def test_real_getter_cached_capture_reads_no_hresult_clock_provider_or_input(self):
        m, _, process, _, clock, b, admission, value = self.fixture()
        p = b.probe
        ticks = []
        p.clock = lambda: (ticks.append(1), clock())[1]
        error, calls = self.fail_getter(m, p)
        before = list(ticks)
        last = copy.deepcopy(p.interop['lastCall'])

        def forbidden(*args, **kwargs):
            self.fail('Capture entered an external or clock boundary')
        p.clock = p._uia_call = p._provider_timeout = p.window_snapshot = forbidden
        p.observe_failure_context = forbidden
        self.assertTrue(p.capture_source_primary_failure(error, process, value, admission))
        self.assertEqual(p.interop['primaryFailureCall'], last)
        self.assertIsNot(p.interop['primaryFailureCall'], p.interop['lastCall'])
        self.assertTrue(p.interop['primaryFailureFromApi'])
        self.assertEqual(p.interop['primaryFailure'], dict(exceptionCode=2, hresultObserved=True, hresult=-2146233083))
        self.assertEqual((error.reads, calls, ticks, b.native.calls), (1, [1], before, []))

    def test_bad_or_different_cached_records_leave_primary_unknown(self):
        mutations = (lambda p: p.interop['lastCall'].update(extra=object()), lambda p: p.interop['lastCall'].update(apiCode=True), lambda p: p.interop['lastCall'].update(failed=False), lambda p: p.interop['lastCall'].update(providerBudget={'bad': object()}), lambda p: p.interop.pop('lastCall'), lambda p: setattr(p, '_last_call_exception', None))
        for mutate in mutations:
            with self.subTest(mutation=mutations.index(mutate)):
                m, _, process, _, _, b, admission, value = self.fixture()
                error, _ = self.fail_getter(m, b.probe)
                mutate(b.probe)
                self.assertFalse(b.probe.capture_source_primary_failure(error, process, value, admission))
                self.assertNotIn('primaryFailureCall', b.probe.interop)
                self.assertEqual(error.reads, 1)
        m, _, process, _, _, b, admission, value = self.fixture()
        old, _ = self.fail_getter(m, b.probe)
        later = COMError()
        self.assertFalse(b.probe.capture_source_primary_failure(later, process, value, admission))
        self.assertEqual((old.reads, later.reads), (1, 0))
        b.probe._uia_call(8, lambda: 88)
        self.assertFalse(b.probe.capture_source_primary_failure(old, process, value, admission))
        self.assertNotIn('primaryFailureCall', b.probe.interop)

    def test_cached_source_action_admission_and_plain_budget_are_required(self):
        for field in ('admission', 'process', 'selection', 'bound', 'interop', 'scope'):
            with self.subTest(field=field):
                m, _, process, _, _, b, admission, value = self.fixture()
                p = b.probe
                error, _ = self.fail_getter(m, p)
                if field == 'admission':
                    admission = object()
                if field == 'process':
                    p._source_process = object()
                if field == 'selection':
                    process.opengeul_source_menu_selection = object()
                if field == 'bound':
                    p._source_bound_selection = object()
                if field == 'interop':
                    value['uiaInterop'] = dict(p.interop)
                if field == 'scope':
                    value['deadline'] = 7.0
                self.assertFalse(p.capture_source_primary_failure(error, process, value, admission))
                self.assertNotIn('primaryFailureCall', p.interop)
        m, _, process, _, _, b, admission, value = self.fixture()
        error, _ = self.fail_getter(m, b.probe)
        budget = dict(schemaVersion=1, remainingMicros=2500000, requestedMs=624, connectionReadbackMs=624, transactionReadbackMs=624, observedMask=15, verifiedMask=3, setupComplete=1)
        b.probe.interop['lastCall']['providerBudget'] = budget
        self.assertTrue(b.probe.capture_source_primary_failure(error, process, value, admission))
        copied = b.probe.interop['primaryFailureCall']['providerBudget']
        self.assertEqual(copied, budget)
        self.assertIsNot(copied, budget)

    def test_arbitrary_metadata_descriptors_and_copy_hooks_are_not_executed(self):
        for kind in ('process', 'selection', 'budget'):
            with self.subTest(kind=kind):
                m, _, process, _, _, b, admission, value = self.fixture()
                p = b.probe
                error, _ = self.fail_getter(m, p)
                observed = []

                class Process:

                    @property
                    def __dict__(self):
                        observed.append('process-property')
                        raise AssertionError('Unsupported descriptor')

                class Selection:

                    @property
                    def prepared(self):
                        observed.append('selection-property')
                        raise AssertionError('Unsupported descriptor')

                class Budget:

                    def __deepcopy__(self, memo):
                        observed.append('copy-hook')
                        raise AssertionError('Unsupported metadata')
                if kind == 'process':
                    process = p._source_process = Process()
                elif kind == 'selection':
                    selection = Selection()
                    p.source_selection = p._source_bound_selection = selection
                    process.opengeul_source_menu_selection = selection
                else:
                    p.interop['lastCall']['providerBudget'] = Budget()
                self.assertFalse(p.capture_source_primary_failure(error, process, value, admission))
                self.assertEqual(observed, [])
                self.assertNotIn('primaryFailureCall', p.interop)

    def run_source_failure(self, *, before=False, broken_capture=False):
        m, api, process, record, clock, b, admission, _ = self.fixture()
        p = b.probe
        p._identity_scope = None
        error = COMError()
        observed = []
        p.observe_failure_context = lambda _: observed.append('observer')
        p.capture_primary_failure = lambda _: observed.append('legacy')

        def getter():
            raise error
        p.enter_dpi = lambda _: m._getter_call_site(p, 1, p._uia_call, 8, getter)

        def bind(*args):
            p._source_bound_selection = p.source_selection
            p._source_process = process
        entry = patch.object(selected, 'selected_native_menu_probe', side_effect=error) if before else patch.object(selected, 'selected_native_menu_probe', return_value=p)
        with entry, patch.object(m, '_bind_source_generation', bind):
            if broken_capture:
                with patch.object(m.NativeMenuProbe, 'capture_source_primary_failure', side_effect=KeyboardInterrupt()):
                    with self.assertRaises(COMError) as caught:
                        m.inspect_native_menu(api, process, 11, record, 'open-escape', probe=p, clock=clock)
            else:
                with self.assertRaises(COMError) as caught:
                    m.inspect_native_menu(api, process, 11, record, 'open-escape', probe=p, clock=clock)
        self.assertIs(caught.exception, error)
        action = record['nativeMenuActions'][0]
        self.assertEqual((action['pointers'], action['keys'], observed), ([], [], []))
        return (error, action)

    def test_run_captures_only_after_source_admission_and_keeps_observer_suppressed(self):
        error, action = self.run_source_failure()
        self.assertEqual(error.reads, 1)
        self.assertTrue(action['uiaInterop']['primaryFailureFromApi'])
        self.assertEqual(action['uiaInterop']['primaryFailureCall']['apiCode'], 8)

    def test_admission_rejection_and_optional_capture_failure_preserve_original_error(self):
        _, before = self.run_source_failure(before=True)
        self.assertNotIn('primaryFailureCall', before.get('uiaInterop', {}))
        error, broken = self.run_source_failure(broken_capture=True)
        self.assertEqual((error.reads, broken['numericPrimaryCaptureFailed']), (1, 1))
        self.assertNotIn('primaryFailureCall', broken['uiaInterop'])

if __name__ == '__main__':
    unittest.main()
