"""Sequential, diagnostic-only Win32 focus prefixes inside a caller deadline.

These reads are not atomic and do not qualify HWND/process generations or input.
The deadline prevents starting more reads; synchronous calls are not preempted.
"""
import ctypes
import json
import math
import time


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint32), ('flags', ctypes.c_uint32),
        ('hwndActive', ctypes.c_void_p), ('hwndFocus', ctypes.c_void_p),
        ('hwndCapture', ctypes.c_void_p), ('hwndMenuOwner', ctypes.c_void_p),
        ('hwndMoveSize', ctypes.c_void_p), ('hwndCaret', ctypes.c_void_p),
        ('rcCaret', ctypes.c_int32 * 4)]


_VALUES = (
    'guardBefore', 'guardAfter', 'foregroundHwnd', 'foregroundPid', 'foregroundTid',
    'foregroundRootHwnd', 'locatorFocusHwnd', 'focusPid', 'focusTid', 'actualFocusHwnd',
    'focusRootHwnd', 'foregroundAfterHwnd', 'guiFlags', 'capturePresent', 'menuPresent',
    'moveSizePresent', 'foregroundMatchesHeldRoot', 'focusRootMatchesHeldRoot',
    'focusPidAlreadyHeld', 'focusRequeryMatched', 'foregroundStable',
)
_BITS = {field: 1 << index for index, field in enumerate(_VALUES)}
_FIELDS = {*_VALUES, 'knownMask', 'unknownCode', 'failedApiCode', 'stageCode'}


def unknown_snapshot():
    row = dict.fromkeys(_VALUES, -1)
    row.update(knownMask=0, unknownCode=1, failedApiCode=0, stageCode=0)
    return row


class _Stop(Exception):
    def __init__(self, code):
        self.code = code


def snapshot(window, deadline):
    """Return only the completed prefix; never inspect caught exception data."""
    row = unknown_snapshot()

    def budget():
        if time.monotonic() >= deadline:
            raise _Stop(2)

    def put(**values):
        for field, value in values.items():
            row[field] = value
            row['knownMask'] |= _BITS[field]

    def guard(code, field):
        budget()
        row['stageCode'] = code
        try:
            window._editor()  # Original retained root/process/window checks only.
        except BaseException:
            raise _Stop(5)
        budget()
        put(**{field: 1})

    def call(code, function, *args, required=False):
        budget()
        row['stageCode'] = code
        try:
            result = function(*args)
        except BaseException:
            row['failedApiCode'] = code
            raise _Stop(4)
        budget()
        if required and not result:
            row['failedApiCode'] = code
            raise _Stop(4)
        return result

    def identity(code, hwnd):
        pid = ctypes.c_uint32()
        tid = call(code, user.GetWindowThreadProcessId, hwnd, ctypes.byref(pid), required=True)
        if not pid.value:
            row['failedApiCode'] = code
            raise _Stop(4)
        return pid.value, tid

    try:
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            return row
        budget()  # No guard, DLL load or native API before a valid caller budget.
        if (not hasattr(ctypes, 'WinDLL') or ctypes.sizeof(ctypes.c_void_p) != 8 or ctypes.sizeof(GuiThreadInfo) != 72
                or GuiThreadInfo.hwndFocus.offset != 16 or GuiThreadInfo.rcCaret.offset != 56):
            raise _Stop(3)
        guard(1, 'guardBefore')
        user = call(2, lambda: ctypes.WinDLL('user32', use_last_error=True))
        for name, args, result in (
                ('GetForegroundWindow', [], ctypes.c_void_p),
                ('GetWindowThreadProcessId', [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_uint32),
                ('GetAncestor', [ctypes.c_void_p, ctypes.c_uint32], ctypes.c_void_p),
                ('GetGUIThreadInfo', [ctypes.c_uint32, ctypes.POINTER(GuiThreadInfo)], ctypes.c_int32)):
            budget()
            function = getattr(user, name)
            function.argtypes, function.restype = args, result
            budget()

        foreground = call(3, user.GetForegroundWindow) or 0
        put(foregroundHwnd=foreground)
        if not foreground:
            raise _Stop(6)
        pid, tid = identity(4, foreground)
        put(foregroundPid=pid, foregroundTid=tid)
        root = call(5, user.GetAncestor, foreground, 2, required=True)
        put(foregroundRootHwnd=root, foregroundMatchesHeldRoot=int(root == window.hwnd))

        locator = GuiThreadInfo(cbSize=72)
        call(6, user.GetGUIThreadInfo, 0, ctypes.byref(locator), required=True)
        focus = locator.hwndFocus or 0
        put(locatorFocusHwnd=focus)
        if not focus:
            raise _Stop(6)
        pid, tid = identity(7, focus)
        put(focusPid=pid, focusTid=tid, focusPidAlreadyHeld=int(pid in window.owner.processes))
        actual = GuiThreadInfo(cbSize=72)
        call(8, user.GetGUIThreadInfo, tid, ctypes.byref(actual), required=True)
        actual_focus = actual.hwndFocus or 0
        put(actualFocusHwnd=actual_focus, guiFlags=actual.flags,
            capturePresent=int(bool(actual.hwndCapture)), menuPresent=int(bool(actual.hwndMenuOwner)),
            moveSizePresent=int(bool(actual.hwndMoveSize)), focusRequeryMatched=int(actual_focus == focus))
        if actual_focus != focus:
            raise _Stop(7)  # A race is a prefix, never follow a new HWND/thread.
        root = call(9, user.GetAncestor, actual_focus, 2, required=True)
        put(focusRootHwnd=root, focusRootMatchesHeldRoot=int(root == window.hwnd))
        after = call(10, user.GetForegroundWindow) or 0
        put(foregroundAfterHwnd=after, foregroundStable=int(after == foreground))
        guard(11, 'guardAfter')
        row['unknownCode'] = 0
    except _Stop as stop:
        row['unknownCode'] = stop.code
    except BaseException:
        row['unknownCode'] = 8
    return row


def failure_observation(before, after, attempt, complete):
    """Serialize only this attempt's fixed numeric prefix, with no new OS reads."""
    if type(attempt) is not int or not 0 <= attempt <= 2147483647 or type(complete) is not bool:
        return None
    snapshots = []
    for source in (before, after):
        row = unknown_snapshot() if source is None else source
        if (type(row) is not dict or any(type(key) is not str for key in row)
                or set(row) != _FIELDS
                or any(type(value) is not int or not -1 <= value <= 0xffffffffffffffff for value in row.values())
                or not 0 <= row['knownMask'] < 1 << len(_VALUES)
                or not 0 <= row['unknownCode'] <= 8 or not 0 <= row['failedApiCode'] <= 10
                or not 0 <= row['stageCode'] <= 11):
            return None
        snapshots.append(dict(row))
    result = {'schemaVersion': 1, 'diagnosticOnly': 1, 'acceptanceEligible': 0,
        'generationQualified': 0, 'observationAtomic': False, 'attempt': attempt,
        'domEvaluationCompleted': complete, 'before': snapshots[0], 'after': snapshots[1]}
    return result if len(json.dumps(result, ensure_ascii=True).encode('ascii')) <= 4096 else None
