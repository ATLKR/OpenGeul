"""Synthetic read-only policy metadata never grants foreground authority."""
import ast
import ctypes as C
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))
import test_runner_ready as original


class Fn:
    def __init__(self, callback): self.callback = callback
    def __call__(self, *args): return self.callback(*args)


class Native:
    def __init__(self, *, timeout=200000, last=1000, tick=1200, fault=0,
                 false=0, expired=None, expire_at=1):
        self.calls, self.dlls = [], []
        def call(stage, name, operation):
            def invoke(*args):
                self.calls.append(name)
                if fault == stage: raise OSError('SYNTHETIC_PRIVATE_DETAIL')
                result = operation(*args)
                if expired is not None and stage == expire_at: expired[0] = 65
                return 0 if false == stage else result
            return Fn(invoke)
        def spi(action, parameter, pointer, flags):
            if (action, parameter, flags) != (0x2000, 0, 0):
                raise AssertionError('Only the fixed read action is permitted')
            pointer._obj.value = timeout
            return 1
        def last_input(pointer):
            if pointer._obj.cbSize != 8: raise AssertionError('Unexpected structure size')
            pointer._obj.dwTime = last
            return 1
        self.functions = {
            'SystemParametersInfoW': call(1, 'timeout', spi),
            'GetLastInputInfo': call(2, 'last-input', last_input),
            'GetTickCount64': call(3, 'tick', lambda: tick),
        }
    def dll(self, name, **unused):
        self.dlls.append(name)
        return type('Dll', (), self.functions)()


class ForegroundPolicyTests(unittest.TestCase):
    def observe(self, native, *, deadline=65, clock=lambda: 10):
        value = original.module()
        self.assertTrue(callable(getattr(value, 'foreground_policy_observation', None)))
        with patch.object(value.ctypes, 'WinDLL', native.dll, create=True):
            return value.foreground_policy_observation(deadline, clock=clock)

    def test_closed_schema_exports_only_timeout_and_modulo_delta_without_authority(self):
        native = Native(); row = self.observe(native)
        self.assertEqual(row, dict(schemaVersion=1, timeoutMs=200000, inputDeltaMsMod32=200,
            knownMask=3, errorCode=0, generationQualified=0, policyQualified=0, observationAtomic=False))
        self.assertEqual(native.calls, ['timeout', 'last-input', 'tick'])
        self.assertLess(len(json.dumps(row)), 512)
        self.assertTrue(all(type(value) is int for key, value in row.items() if key != 'observationAtomic'))

    def test_tick_wrap_and_a_later_input_tick_remain_modular_observations(self):
        for tick, last, expected in ((2**40+5, 0xfffffff0, 21), (100, 200, 0xffffff9c)):
            with self.subTest(tickCase=tick > 2**32):
                row = self.observe(Native(tick=tick, last=last))
                self.assertEqual(row['inputDeltaMsMod32'], expected)
                self.assertEqual(row['policyQualified'], 0)
                self.assertFalse(row['observationAtomic'])

    def test_zero_and_maximum_timeout_are_values_not_permission_results(self):
        for timeout in (0, 0xffffffff):
            with self.subTest(timeout=timeout):
                row = self.observe(Native(timeout=timeout))
                self.assertEqual(row['timeoutMs'], timeout)
                self.assertEqual(row['knownMask'], 3)
                self.assertEqual(row['policyQualified'], 0)

    def test_native_faults_and_false_results_keep_only_completed_prefix(self):
        for stage in (1, 2, 3):
            with self.subTest(stage=stage):
                native = Native(fault=stage); row = self.observe(native)
                self.assertEqual(row['knownMask'], 0 if stage == 1 else 1)
                self.assertEqual(row['errorCode'], stage+2)
                self.assertEqual(row['inputDeltaMsMod32'], -1)
                self.assertNotIn('PRIVATE', json.dumps(row))
        for stage in (1, 2):
            with self.subTest(false=stage):
                row = self.observe(Native(false=stage))
                self.assertEqual(row['knownMask'], stage-1)
                self.assertEqual(row['errorCode'], stage+2)

    def test_expiry_is_checked_before_and_after_each_native_call(self):
        native = Native(); row = self.observe(native, deadline=10)
        self.assertEqual((row['knownMask'], row['errorCode']), (0, 1))
        self.assertEqual(native.dlls, [])
        for stage in (1, 2, 3):
            with self.subTest(stage=stage):
                clock = [10]; native = Native(expired=clock, expire_at=stage)
                row = self.observe(native, clock=lambda: clock[0])
                self.assertEqual((row['knownMask'], row['errorCode']), (0 if stage == 1 else 1, 1))
                self.assertEqual(len(native.calls), stage)
                self.assertEqual(row['inputDeltaMsMod32'], -1)

    def test_invalid_tick_return_is_not_coerced_or_serialized(self):
        class Opaque:
            def __int__(self): raise AssertionError('No coercion')
            def __repr__(self): raise AssertionError('No representation')
        for tick in (True, -1, 2**64, Opaque()):
            with self.subTest(kind=type(tick).__name__):
                row = self.observe(Native(tick=tick))
                self.assertEqual((row['knownMask'], row['errorCode']), (1, 5))
                self.assertEqual(row['inputDeltaMsMod32'], -1)

    def test_last_input_and_spi_declarations_use_fixed_width_windows_types(self):
        value = original.module()
        self.assertTrue(hasattr(value, '_FocusLastInputInfo'))
        self.assertEqual(C.sizeof(value._FocusLastInputInfo), 8)
        self.assertEqual(value._FocusLastInputInfo.dwTime.offset, 4)
        native = Native(); self.observe(native)
        self.assertEqual(native.functions['SystemParametersInfoW'].argtypes,
            [C.c_uint32, C.c_uint32, C.POINTER(C.c_uint32), C.c_uint32])
        self.assertEqual(native.functions['SystemParametersInfoW'].restype, C.c_int32)
        self.assertEqual(len(native.functions['GetLastInputInfo'].argtypes), 1)
        actual_struct = native.functions['GetLastInputInfo'].argtypes[0]._type_
        self.assertEqual(actual_struct._fields_, value._FocusLastInputInfo._fields_)
        self.assertEqual(C.sizeof(actual_struct), 8)
        self.assertEqual(native.functions['GetTickCount64'].argtypes, [])
        self.assertEqual(native.functions['GetTickCount64'].restype, C.c_uint64)

    def test_typed_callbacks_preserve_high_tick_bits_and_unsigned_last_input(self):
        value = original.module()
        self.assertTrue(hasattr(value, '_FocusLastInputInfo'))
        native = Native(); actions = []
        def spi(action, parameter, pointer, flags):
            actions.append((action, parameter, flags)); pointer.contents.value = 0xffffffff; return 1
        def last_input(pointer):
            actions.append(pointer.contents.cbSize); pointer.contents.dwTime = 0xfffffff0; return 1
        native.functions['SystemParametersInfoW'] = C.CFUNCTYPE(C.c_int32,
            C.c_uint32, C.c_uint32, C.POINTER(C.c_uint32), C.c_uint32)(spi)
        native.functions['GetLastInputInfo'] = C.CFUNCTYPE(C.c_int32,
            C.POINTER(value._FocusLastInputInfo))(last_input)
        native.functions['GetTickCount64'] = C.CFUNCTYPE(C.c_uint64)(lambda: 2**40+5)
        with patch.object(value.ctypes, 'WinDLL', native.dll, create=True):
            row = value.foreground_policy_observation(65, clock=lambda: 10)
        self.assertEqual(actions, [(0x2000, 0, 0), 8])
        self.assertEqual((row['timeoutMs'], row['inputDeltaMsMod32']), (0xffffffff, 21))

    def test_existing_three_observers_share_one_slot_without_new_activation(self):
        value = original.module(); self.assertTrue(hasattr(value, 'foreground_policy_observation'))
        fixture = original.StartupFixture(value, expires=3); ends = []
        def visibility(*args): ends.append(args[3]); return value.focus_observation_empty()
        def owner(*args): ends.append(args[3]); return value.focus_owner_observation_empty()
        def policy(deadline): ends.append(deadline); return value.foreground_policy_observation_empty()
        with patch.object(value, 'focus_visibility_observation', visibility), \
                patch.object(value, 'focus_owner_input_observation', owner), \
                patch.object(value, 'foreground_policy_observation', policy):
            row = fixture.run()
        self.assertEqual(len(ends), 3); self.assertEqual(len(set(ends)), 1)
        self.assertLessEqual(ends[0], 8.25)
        self.assertEqual(fixture.shows, [(500, 4, 3.0)])
        self.assertEqual(len(fixture.calls), 1)
        self.assertTrue(row['setForegroundReturned'] and row['foregroundMatched'] and row['ownedWindowRemoved'])

    def test_diagnostic_values_cannot_override_any_original_focus_and_cleanup_gate(self):
        value = original.module(); self.assertTrue(hasattr(value, 'foreground_policy_observation_empty'))
        baseline = original.RunnerReadyTests(); baseline.setUp()
        self.addCleanup(baseline.doCleanups)
        for failed in ('setForegroundReturned', 'foregroundMatched', 'ownedWindowRemoved'):
            observer = original.Observer()
            row = dict(setForegroundReturned=True, foregroundMatched=True, ownedWindowRemoved=True,
                foregroundPolicyObservation={**value.foreground_policy_observation_empty(),
                    'knownMask': 3, 'timeoutMs': 0, 'inputDeltaMsMod32': 0})
            row[failed] = False; observer.focus_probe = lambda: row
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(ValueError): value.prepare(observer, original.ENV, Path(folder)/'ready')
                result = json.loads((Path(folder)/'ready/preparation.json').read_text())
                self.assertFalse(result['hostReadyQualified']); self.assertFalse(result['sourceQualified'])

    def test_optional_policy_fault_never_retries_or_changes_setter_and_cleanup(self):
        for setter in (False, True):
            value = original.module(); fixture = original.StartupFixture(value, expires=3, setter=setter)
            with patch.object(value, 'foreground_policy_observation', side_effect=OSError('SYNTHETIC_PRIVATE_DETAIL')):
                row = fixture.run()
            self.assertEqual(row['foregroundPolicyObservation'], value.foreground_policy_observation_empty())
            self.assertEqual(row['setForegroundReturned'], setter)
            self.assertEqual(row['foregroundMatched'], setter)
            self.assertTrue(row['ownedWindowRemoved']); self.assertEqual(len(fixture.calls), 1)
            self.assertNotIn('PRIVATE', json.dumps(row))

    def test_preceding_observers_cannot_give_policy_another_five_seconds(self):
        value = original.module(); fixture = original.StartupFixture(value, expires=3)
        native = Native()
        def visibility(*args):
            fixture.clock += 4.75
            return value.focus_observation_empty()
        def owner(*args):
            fixture.clock += .25
            return value.focus_owner_observation_empty()
        with patch.object(value.ctypes, 'WinDLL', native.dll, create=True), \
                patch.object(value, 'focus_visibility_observation', visibility), \
                patch.object(value, 'focus_owner_input_observation', owner):
            row = fixture.run()
        self.assertEqual(native.calls, [])
        self.assertEqual(row['foregroundPolicyObservation']['errorCode'], 1)
        self.assertEqual(len(fixture.calls), 1)
        self.assertEqual(fixture.calls[0][2], 8)
        self.assertTrue(row['setForegroundReturned'] and row['foregroundMatched'] and row['ownedWindowRemoved'])

    def test_observer_has_no_setting_write_input_identity_or_content_reader(self):
        tree = ast.parse((ROOT/'e2e/runner-ready.py').read_bytes())
        node = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
            and node.name == 'foreground_policy_observation')
        attrs = {item.attr for item in ast.walk(node) if isinstance(item, ast.Attribute)}
        self.assertFalse(attrs & {'SetForegroundWindow','ShowWindow','SetFocus','SendInput','AttachThreadInput',
            'SetWindowPos','GetForegroundWindow','GetWindowTextW','GetClassNameW','environ'})


if __name__ == '__main__': unittest.main()
