"""Cached primary capture must reject unknown Probe state without user hooks."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT, ROOT / 'suite/tests', ROOT / 'suite/e2e'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import test_owned_native_menu as fixtures
import native_menu_source_selection as selected

SOURCE = ROOT / 'suite/e2e/owned_native_menu.py'


class SourcePrimaryStateTests(unittest.TestCase):
    def fixture(self):
        owner = fixtures.OwnedNativeMenuTests(methodName='runTest')
        self.addCleanup(owner.doCleanups)
        with patch.object(fixtures, 'SOURCE', SOURCE):
            module, _, process, _, _, boundary = owner.real_chrome_fixture()
        probe = boundary.probe
        admission = object()
        prepared = object.__new__(selected.PreparedSourceMenu)
        object.__setattr__(prepared, 'admission', admission)
        selection = object.__new__(selected.SourceMenuSelection)
        object.__setattr__(selection, 'prepared', prepared)
        process.opengeul_source_menu_selection = selection
        probe.source_selection = probe._source_bound_selection = selection
        probe._source_process = process
        probe._native_point_profile_version = 4
        probe._native_identity_diagnostic = 0
        probe._active_target = 'save'
        probe._identity_scope = dict(startedAt=1., deadline=6., operation='open-escape', gesture=True)
        value = dict(uiaInterop=probe.interop, startedAt=1., deadline=6., command='open-escape', gesture=True)
        class COMError(Exception):
            hresult = -2146233083
        error = COMError()
        def getter():
            raise error
        with self.assertRaises(COMError) as caught:
            module._getter_call_site(probe, 1, probe._uia_call, 8, getter)
        self.assertIs(caught.exception, error)
        return module, probe, process, boundary, admission, value, error

    def test_unknown_state_never_invokes_dictionary_hooks_or_changes_existing_fields(self):
        for mode in ('plain', 'subclass', 'oversized', 'nonstring-key'):
            with self.subTest(mode=mode):
                module, probe, process, boundary, admission, value, error = self.fixture()
                original = object.__getattribute__(probe, '__dict__')
                observed = []
                class BombDict(dict):
                    def get(self, *args):
                        observed.append('get')
                        raise AssertionError('Dictionary hook executed')
                    def __len__(self):
                        observed.append('len')
                        raise AssertionError('Dictionary hook executed')
                    def __iter__(self):
                        observed.append('iteration')
                        raise AssertionError('Dictionary hook executed')
                state = BombDict(original) if mode == 'subclass' else dict(original)
                if mode == 'oversized':
                    while len(state) <= 128:
                        state['synthetic-padding-' + str(len(state))] = None
                if mode == 'nonstring-key':
                    state[1] = None
                before = tuple(dict.items(state))
                probe.__dict__ = state
                try:
                    result = module.NativeMenuProbe.capture_source_primary_failure(
                        probe, error, process, value, admission)
                    self.assertIs(result, mode == 'plain')
                    self.assertEqual(observed, [])
                    self.assertIs(object.__getattribute__(probe, '__dict__'), state)
                    self.assertEqual(dict.__len__(state), len(before))
                    for key, previous in before:
                        self.assertIs(dict.__getitem__(state, key), previous)
                    if mode != 'plain':
                        self.assertNotIn('primaryFailureCall', value['uiaInterop'])
                    self.assertEqual(boundary.native.calls, [])
                finally:
                    probe.__dict__ = original


if __name__ == '__main__':
    unittest.main()
