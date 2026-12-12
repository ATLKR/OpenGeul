"""Owned-thread metadata stays supplemental, bounded and content-free."""
import ast
import ctypes as C
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))
import test_runner_ready as original
from test_focus_observation import NativeFake as VisibilityFake


class Fn:
    def __init__(self, function): self.function = function
    def __call__(self, *args): return self.function(*args)


class Native:
    def __init__(self, *, current_pid=100, current_tid=101, window_pid=100,
                 window_tid=101, fail=0, expire=None):
        self.calls = []; self.dlls = []
        self.values = current_pid, current_tid, window_pid, window_tid
        self.fail, self.expire = fail, expire
        self.focus, self.capture, self.menu, self.move, self.flags = 500, 0, 0, 0, 0
        def call(number, name, function):
            def invoke(*args):
                self.calls.append(name)
                if fail == number: raise OSError('PRIVATE-NATIVE-DETAIL')
                value = function(*args)
                if expire is not None: expire[0] = 65
                return value
            return Fn(invoke)
        def owner(hwnd, pid): pid._obj.value = window_pid; return window_tid
        def gui(tid, pointer):
            self.gui_tid = tid; value = pointer._obj
            value.flags = self.flags; value.hwndFocus = self.focus
            value.hwndCapture = self.capture; value.hwndMenuOwner = self.menu
            value.hwndMoveSize = self.move
            return 1
        self.functions = {
            'GetCurrentProcessId': call(1, 'pid', lambda: current_pid),
            'GetCurrentThreadId': call(2, 'tid', lambda: current_tid),
            'GetWindowThreadProcessId': call(3, 'owner', owner),
            'GetGUIThreadInfo': call(4, 'gui', gui),
        }
    def dll(self, name, **kwargs):
        self.dlls.append(name)
        value = type('Dll', (), {})()
        for key, function in self.functions.items(): setattr(value, key, function)
        return value


class OwnerObservationTests(unittest.TestCase):
    def observe(self, native, *, deadline=65, clock=lambda: 10):
        value = original.module()
        self.assertTrue(callable(getattr(value, 'focus_owner_input_observation', None)))
        with patch.object(value.ctypes, 'WinDLL', native.dll, create=True):
            return value.focus_owner_input_observation(500, 100, 101, deadline, clock=clock)

    def test_only_the_original_own_thread_is_queried_and_no_qualification_is_granted(self):
        native = Native(); native.flags = 0xffffffff
        native.capture, native.menu, native.move, native.focus = 601, 602, 603, 604
        value = self.observe(native)
        self.assertEqual(value['knownMask'], 15); self.assertEqual(value['errorCode'], 0)
        self.assertEqual(value['ownerMatches'], 1); self.assertEqual(native.gui_tid, 101)
        self.assertEqual(value['guiFlags'], 0x1e); self.assertEqual(value['focusCode'], 3)
        self.assertEqual([value[key] for key in ('capturePresent','menuPresent','moveSizePresent')], [1,1,1])
        self.assertEqual(value['generationQualified'], 0)
        self.assertTrue(all(type(v) is int for v in value.values()))
        self.assertLess(len(json.dumps(value)), 1024)

    def test_changed_pid_or_thread_never_queries_a_foreign_gui_thread(self):
        for change in ({'current_pid': 200}, {'current_tid': 201},
                       {'window_pid': 200}, {'window_tid': 201}):
            with self.subTest():
                native = Native(**change); value = self.observe(native)
                self.assertEqual(value['ownerMatches'], 0)
                self.assertEqual(value['knownMask'], 7)
                self.assertNotIn('gui', native.calls)
                self.assertEqual(value['capturePresent'], -1)

    def test_expiry_and_native_errors_preserve_unknowns_without_exception_content(self):
        native = Native(); value = self.observe(native, deadline=10)
        self.assertEqual(value['errorCode'], 1); self.assertEqual(native.dlls, [])
        for fail in range(1, 5):
            native = Native(fail=fail); value = self.observe(native)
            with self.subTest():
                self.assertEqual(value['knownMask'], (1 << (fail-1))-1)
                self.assertNotIn('PRIVATE', json.dumps(value))
                self.assertEqual(value['capturePresent'], -1)
        clock = [10]; native = Native(expire=clock)
        value = self.observe(native, clock=lambda: clock[0])
        self.assertEqual(value['errorCode'], 1); self.assertEqual(native.calls, ['pid'])

    def test_actual_startup_setter_and_cleanup_keep_their_original_outcomes(self):
        for setter in (False, True):
            value = original.module(); fixture = original.StartupFixture(value, setter=setter)
            own, visibility = Native(), VisibilityFake()
            def dll(name, **kwargs):
                library = visibility.dll(name, **kwargs)
                for key, function in own.functions.items(): setattr(library, key, function)
                return library
            with patch.object(value.ctypes, 'WinDLL', dll, create=True): result = fixture.run()
            self.assertTrue('focusOwnerObservation' in result)
            self.assertEqual(result['focusOwnerObservation']['knownMask'], 15)
            self.assertEqual(result['setForegroundReturned'], setter)
            self.assertEqual(result['foregroundMatched'], setter)
            self.assertTrue(result['ownedWindowRemoved']); self.assertEqual(len(fixture.calls), 1)

    def test_native_gui_layout_and_function_signatures_keep_win64_pointer_width(self):
        value = original.module(); self.assertTrue(hasattr(value, '_FocusGuiInfo'))
        self.assertEqual(C.sizeof(value._FocusGuiInfo), 72)
        self.assertEqual(value._FocusGuiInfo.hwndCapture.offset, 24)
        native = Native(); self.observe(native)
        self.assertEqual(native.functions['GetWindowThreadProcessId'].argtypes[0], C.c_void_p)
        self.assertEqual(native.functions['GetGUIThreadInfo'].argtypes[0], C.c_uint32)

    def test_typed_native_calls_preserve_the_original_high_hwnd(self):
        value = original.module(); self.assertTrue(hasattr(value, '_FocusGuiInfo'))
        owned = (1 << 40) + 500; seen = []; native = Native()
        def owner(hwnd, pid): seen.append(hwnd); pid.contents.value = 100; return 101
        def gui(tid, info):
            seen.append(tid); info.contents.hwndFocus = owned; return 1
        native.functions['GetWindowThreadProcessId'] = C.CFUNCTYPE(C.c_uint32,
            C.c_void_p, C.POINTER(C.c_uint32))(owner)
        native.functions['GetGUIThreadInfo'] = C.CFUNCTYPE(C.c_int32,
            C.c_uint32, C.POINTER(value._FocusGuiInfo))(gui)
        with patch.object(value.ctypes, 'WinDLL', native.dll, create=True):
            receipt = value.focus_owner_input_observation(owned, 100, 101, 65, clock=lambda:10)
        self.assertEqual(seen, [owned, 101])
        self.assertEqual(receipt['knownMask'], 15); self.assertEqual(receipt['focusCode'], 1)

    def test_missing_native_gui_return_keeps_capture_and_menu_unknown(self):
        native = Native(); native.functions['GetGUIThreadInfo'] = Fn(lambda *args: 0)
        value = self.observe(native)
        self.assertEqual(value['knownMask'], 7); self.assertEqual(value['errorCode'], 6)
        self.assertEqual(value['ownerMatches'], 1)
        self.assertEqual(value['capturePresent'], -1); self.assertEqual(value['menuPresent'], -1)

    def test_invalid_identity_cannot_trigger_any_native_query(self):
        value = original.module()
        self.assertTrue(callable(getattr(value, 'focus_owner_input_observation', None)))
        for args in ((True,100,101), (500,True,101), (500,100,0), (500,100,2**32)):
            with self.subTest():
                native = Native()
                with patch.object(value.ctypes, 'WinDLL', native.dll, create=True):
                    receipt = value.focus_owner_input_observation(*args, 65, clock=lambda:10)
                self.assertEqual(receipt['knownMask'], 0); self.assertEqual(native.dlls, [])

    def test_startup_observers_share_one_slot_and_optional_failure_preserves_setter(self):
        for failed in (False, True):
            value = original.module(); fixture = original.StartupFixture(value, expires=3)
            native, visibility = Native(), VisibilityFake(); ends = []
            actual_visibility = value.focus_visibility_observation
            actual_owner = value.focus_owner_input_observation
            def visible(*args, **kwargs):
                ends.append(args[3]); return actual_visibility(*args, **kwargs)
            def own(*args, **kwargs):
                ends.append(args[3])
                if failed: raise OSError('PRIVATE-OPTIONAL-DETAIL')
                return actual_owner(*args, **kwargs)
            def dll(name, **kwargs):
                library = visibility.dll(name, **kwargs)
                for key, function in native.functions.items(): setattr(library, key, function)
                return library
            with patch.object(value.ctypes, 'WinDLL', dll, create=True), \
                    patch.object(value, 'focus_visibility_observation', visible), \
                    patch.object(value, 'focus_owner_input_observation', own):
                result = fixture.run()
            self.assertEqual(len(ends), 2); self.assertEqual(ends[0], ends[1])
            self.assertLessEqual(ends[0], 8.25)
            self.assertEqual(result['focusOwnerObservation']['knownMask'], 0 if failed else 15)
            self.assertTrue(result['setForegroundReturned']); self.assertTrue(result['foregroundMatched'])
            self.assertTrue(result['ownedWindowRemoved']); self.assertEqual(len(fixture.calls), 1)
            self.assertNotIn('PRIVATE', json.dumps(result))

    def test_observer_has_no_input_title_or_foreground_api(self):
        tree = ast.parse((ROOT/'e2e/runner-ready.py').read_text())
        observers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'focus_owner_input_observation']
        self.assertEqual(len(observers), 1)
        attrs = {n.attr for n in ast.walk(observers[0]) if isinstance(n, ast.Attribute)}
        self.assertFalse(attrs & {'SetForegroundWindow','SendInput','ShowWindow','GetForegroundWindow',
            'SetFocus','AttachThreadInput','SetWindowPos','GetWindowTextW','GetClassNameW'})


if __name__ == '__main__': unittest.main()
