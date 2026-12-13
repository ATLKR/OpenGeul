"""공개 ARM 러너를 관찰하고 명시적 --prepare에서 검증된 OS 창만 정상 닫는다."""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes as W
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time

MAX_WINDOWS = 64
MAX_STARTUP_VISITS = 4096  # Stream abort guard; the diagnostic record bound remains 64.
MAX_UIA = 64
MAX_PROCESSES = 8
MAX_JSON = 256 * 1024
BRANCH = 'refs/heads/diagnostic/arm-runner-ready71'
ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'ATLKR/OpenGeul'
SOURCE_JOBS = frozenset(('native-e2e-arm64', 'virtual-print-arm64', 'msix-native-arm64'))
FIXED_ACTORS = {'ATLKR': (65988341, 'User'), 'github-actions[bot]': (41898282, 'Bot')}

# The script also runs directly from e2e/ on hosted Windows.
sys.path.insert(0, str(ROOT))
from ci.policy import require_public


def require(value, message):
    if not value: raise ValueError(message)


def text(value, limit=256):
    require(type(value) is str and len(value) <= limit and not any(ord(c) < 32 for c in value),
            '관찰 문자열이 상한 또는 형식을 벗어났습니다')
    return value


def bounded(value, limit=256):
    return ''.join(c if ord(c) >= 32 else ' ' for c in str(value or ''))[:limit]


class _FocusStartupInfo(ctypes.Structure):
    # Win64 STARTUPINFOW. All other storage is opaque and never dereferenced.
    _fields_ = [('cb', ctypes.c_uint32), ('_opaque0', ctypes.c_void_p * 3),
                ('_opaque1', ctypes.c_uint32 * 7), ('dwFlags', ctypes.c_uint32),
                ('wShowWindow', ctypes.c_uint16), ('_opaque2', ctypes.c_uint16),
                ('_opaque3', ctypes.c_void_p * 4)]


def focus_foreground_category(foreground, owned, baseline):
    if foreground == 0: return 0
    if foreground == owned: return 1
    if baseline is not None and foreground == baseline: return 2
    return 3


def focus_observation_empty():
    return {'schemaVersion': 1, 'knownMask': 0, 'errorCode': 2, 'windowFlags': 0,
            'startfUseShowWindow': -1, 'wShowWindow': -1, 'beforeForeground': 3, 'afterForeground': 3}


def focus_visibility_observation(owned, foreground, baseline, deadline, *, clock=None):
    """Optional metadata on the caller's already owned helper; no qualification."""
    record = focus_observation_empty()
    class BudgetExpired(Exception): pass
    try:
        record['beforeForeground'] = focus_foreground_category(foreground, owned, baseline)
        record['knownMask'] = 16
        clock = time.monotonic if clock is None else clock
        end = min(deadline, clock() + 5)
        def call(function, *args):
            if clock() >= end: raise BudgetExpired()
            value = function(*args)
            if clock() >= end: raise BudgetExpired()
            return value
        if clock() >= end: raise BudgetExpired()
        if not (ctypes.sizeof(ctypes.c_void_p) == 8 and ctypes.sizeof(_FocusStartupInfo) == 104
                and _FocusStartupInfo.dwFlags.offset == 60 and _FocusStartupInfo.wShowWindow.offset == 64):
            return record
        # Independent WinDLL wrappers preserve the original probe's declarations.
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        functions = [user.IsWindowVisible, user.IsIconic, user.IsWindowEnabled]
        for function in functions:
            function.argtypes = [ctypes.c_void_p]; function.restype = ctypes.c_int32
        kernel.GetStartupInfoW.argtypes = [ctypes.POINTER(_FocusStartupInfo)]
        kernel.GetStartupInfoW.restype = None
        for index, function in enumerate(functions):
            record['errorCode'] = index + 3
            value = call(function, owned)
            if value: record['windowFlags'] |= 1 << index
            record['knownMask'] |= 1 << index
        record['errorCode'] = 6
        startup = _FocusStartupInfo(cb=ctypes.sizeof(_FocusStartupInfo))
        call(kernel.GetStartupInfoW, ctypes.byref(startup))
        record['startfUseShowWindow'] = int(bool(startup.dwFlags & 1))  # STARTF_USESHOWWINDOW only.
        record['wShowWindow'] = int(startup.wShowWindow)
        record['knownMask'] |= 8
        record['errorCode'] = 0
    except BudgetExpired:
        record['errorCode'] = 1
    except Exception:
        pass  # Optional metadata never replaces the original failure or result.
    return record


class _FocusGuiInfo(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint32), ('flags', ctypes.c_uint32),
                ('hwndActive', ctypes.c_void_p), ('hwndFocus', ctypes.c_void_p),
                ('hwndCapture', ctypes.c_void_p), ('hwndMenuOwner', ctypes.c_void_p),
                ('hwndMoveSize', ctypes.c_void_p), ('hwndCaret', ctypes.c_void_p),
                ('_caretRectangle', ctypes.c_int32 * 4)]


def focus_owner_observation_empty():
    return dict(schemaVersion=1, knownMask=0, errorCode=2, currentPid=0, currentTid=0,
        windowPid=0, windowTid=0, ownerMatches=-1, guiFlags=0, focusCode=0,
        capturePresent=-1, menuPresent=-1, moveSizePresent=-1, generationQualified=0)


def focus_owner_input_observation(owned, expected_pid, expected_tid, deadline, *, clock=None):
    """Supplemental own-thread state, never authority for a new input action."""
    record = focus_owner_observation_empty()
    class BudgetExpired(Exception): pass
    try:
        clock = time.monotonic if clock is None else clock
        end = min(deadline, clock() + 5)
        def call(function, *args):
            if clock() >= end: raise BudgetExpired()
            value = function(*args)
            if clock() >= end: raise BudgetExpired()
            return value
        if clock() >= end: raise BudgetExpired()
        if (ctypes.sizeof(ctypes.c_void_p) != 8 or ctypes.sizeof(_FocusGuiInfo) != 72
            or type(owned) is not int or not 0 < owned < 2**64
            or any(type(v) is not int or not 0 < v < 2**32 for v in (expected_pid, expected_tid))):
            return record
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        for function in (kernel.GetCurrentProcessId, kernel.GetCurrentThreadId):
            function.argtypes = []; function.restype = ctypes.c_uint32
        user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        user.GetWindowThreadProcessId.restype = ctypes.c_uint32
        user.GetGUIThreadInfo.argtypes = [ctypes.c_uint32, ctypes.POINTER(_FocusGuiInfo)]
        user.GetGUIThreadInfo.restype = ctypes.c_int32
        record['errorCode'] = 3
        record['currentPid'] = int(call(kernel.GetCurrentProcessId)); record['knownMask'] |= 1
        record['errorCode'] = 4
        record['currentTid'] = int(call(kernel.GetCurrentThreadId)); record['knownMask'] |= 2
        record['errorCode'] = 5
        owner = ctypes.c_uint32()
        record['windowTid'] = int(call(user.GetWindowThreadProcessId, owned, ctypes.byref(owner)))
        record['windowPid'] = int(owner.value); record['knownMask'] |= 4
        record['ownerMatches'] = int(record['currentPid'] == record['windowPid'] == expected_pid
            and record['currentTid'] == record['windowTid'] == expected_tid)
        if not record['ownerMatches']:
            record['errorCode'] = 7
            return record
        record['errorCode'] = 6
        gui = _FocusGuiInfo(cbSize=ctypes.sizeof(_FocusGuiInfo))
        if not call(user.GetGUIThreadInfo, expected_tid, ctypes.byref(gui)): return record
        record.update(guiFlags=int(gui.flags) & 0x1e,
            focusCode=1 if gui.hwndFocus == owned else 2 if not gui.hwndFocus else 3,
            capturePresent=int(bool(gui.hwndCapture)), menuPresent=int(bool(gui.hwndMenuOwner)),
            moveSizePresent=int(bool(gui.hwndMoveSize)))
        record['knownMask'] |= 8; record['errorCode'] = 0
    except BudgetExpired:
        record['errorCode'] = 1
    except Exception:
        pass  # No exception text, foreign UI queries or primary-result changes.
    return record


def focus_desktop_input_observation_empty():
    return dict(schemaVersion=1, sessions=[-1]*3, sessionKnownMask=0,
        sessionMatchKnownMask=0, sessionMatchMask=0, desktopReadKnownMask=0,
        desktopReceivingInputMask=0, inputDesktopOpened=-1,
        inputDesktopReceivingInput=-1, inputDesktopStillInput=-1, inputHandleClosed=-1,
        identityStable=-1, driftObserved=0, expired=0, sessionErrors=[-1]*3,
        desktopErrors=[-1]*6, inputErrors=[-1]*4, identityErrors=[-1]*4,
        generationQualified=0, policyQualified=0, acceptanceEligible=0, observationAtomic=False)


def focus_desktop_input_observation(owned, expected_pid, expected_tid, foreground, deadline, *, clock=None):
    """Numeric role observations only; UOI_IO is not desktop identity or foreground permission."""
    record = focus_desktop_input_observation_empty(); input_handle = None
    class BudgetExpired(Exception): pass
    try:
        clock = time.monotonic if clock is None else clock
        end = min(deadline, clock() + 1)
        def check():
            if clock() >= end: raise BudgetExpired()
        def error():
            try:
                value = ctypes.get_last_error()
                return value if type(value) is int and 0 <= value < 2**32 else -1
            except Exception: return -1
        def read(function, *args):
            check(); value = function(*args)
            code = 0 if value else error()
            check(); return value, code
        check()
        if (ctypes.sizeof(ctypes.c_void_p) != 8 or ctypes.sizeof(ctypes.c_int32) != 4
                or type(owned) is not int or not 0 < owned < 2**64
                or type(foreground) is not int or not 0 <= foreground < 2**64
                or any(type(v) is not int or not 0 < v < 2**32 for v in (expected_pid, expected_tid))):
            return record
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        for name, args, result in (
                ('GetForegroundWindow', [], ctypes.c_void_p),
                ('IsWindow', [ctypes.c_void_p], ctypes.c_int32),
                ('GetWindowThreadProcessId', [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_uint32),
                ('GetThreadDesktop', [ctypes.c_uint32], ctypes.c_void_p),
                ('OpenInputDesktop', [ctypes.c_uint32, ctypes.c_int32, ctypes.c_uint32], ctypes.c_void_p),
                ('GetUserObjectInformationW', [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p,
                    ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32),
                ('CloseDesktop', [ctypes.c_void_p], ctypes.c_int32)):
            function = getattr(user, name); function.argtypes = args; function.restype = result
        for name in ('GetCurrentProcessId', 'GetCurrentThreadId'):
            function = getattr(kernel, name); function.argtypes = []; function.restype = ctypes.c_uint32
        kernel.ProcessIdToSessionId.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        kernel.ProcessIdToSessionId.restype = ctypes.c_int32
        def drift(): record.update(identityStable=0, driftObserved=1)
        def window(hwnd, slot):
            if not read(user.IsWindow, hwnd)[0]: drift(); return None
            pid = ctypes.c_uint32()
            tid, code = read(user.GetWindowThreadProcessId, hwnd, ctypes.byref(pid))
            record['identityErrors'][slot] = code
            return (int(pid.value), int(tid)) if pid.value and tid else None
        def identities(slot):
            pid = int(read(kernel.GetCurrentProcessId)[0]); tid = int(read(kernel.GetCurrentThreadId)[0])
            if not pid or not tid: return None
            if (pid, tid) != (expected_pid, expected_tid): drift(); return None
            if int(read(user.GetForegroundWindow)[0] or 0) != foreground: drift(); return None
            owner = window(owned, slot)
            if owner is None: return None
            if owner != (expected_pid, expected_tid): drift(); return None
            active = window(foreground, slot+1) if foreground else None
            if foreground and active is None: return None
            return ((pid, tid), owner, active)
        before = identities(0)
        if before is None: return record
        # Preserve ownership before checking a late API return: finally must not lose this handle.
        check(); input_handle = user.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS only.
        record['inputDesktopOpened'] = int(bool(input_handle))
        record['inputErrors'][0] = 0 if input_handle else error()
        check()
        def input_bit(handle, errors, slot):
            value = ctypes.c_int32(); needed = ctypes.c_uint32()
            succeeded, code = read(user.GetUserObjectInformationW, handle, 6,
                ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(needed))  # UOI_IO; never UOI_NAME.
            errors[slot] = code
            return int(bool(value.value)) if succeeded and needed.value == ctypes.sizeof(value) else -1
        if input_handle:
            record['inputDesktopReceivingInput'] = input_bit(input_handle, record['inputErrors'], 1)
        for index, identity in enumerate(before):
            if identity is None: continue
            pid, tid = identity; session = ctypes.c_uint32()
            succeeded, code = read(kernel.ProcessIdToSessionId, pid, ctypes.byref(session))
            record['sessionErrors'][index] = code
            if succeeded:
                record['sessions'][index] = int(session.value); record['sessionKnownMask'] |= 1 << index
            desktop, code = read(user.GetThreadDesktop, tid)
            record['desktopErrors'][index] = code
            if desktop:
                bit = input_bit(desktop, record['desktopErrors'], index+3)
                if bit != -1:
                    record['desktopReadKnownMask'] |= 1 << index
                    if bit: record['desktopReceivingInputMask'] |= 1 << index
        if input_handle:
            record['inputDesktopStillInput'] = input_bit(input_handle, record['inputErrors'], 2)
        after = identities(2)
        if after is None: return record
        if after != before: drift(); return record
        record['identityStable'] = 1
        if record['sessionKnownMask'] & 1:
            for index in (1, 2):
                if record['sessionKnownMask'] & (1 << index):
                    record['sessionMatchKnownMask'] |= 1 << index
                    if record['sessions'][index] == record['sessions'][0]: record['sessionMatchMask'] |= 1 << index
    except BudgetExpired:
        record['expired'] = 1
    except Exception:
        pass
    finally:
        if input_handle:
            try:
                closed = user.CloseDesktop(input_handle)
                record['inputHandleClosed'] = int(bool(closed)); record['inputErrors'][3] = 0 if closed else error()
            except Exception: record['inputHandleClosed'] = 0
        if record['identityStable'] != 1:
            record.update(sessions=[-1]*3, sessionKnownMask=0, sessionMatchKnownMask=0,
                sessionMatchMask=0, desktopReadKnownMask=0, desktopReceivingInputMask=0,
                inputDesktopReceivingInput=-1, inputDesktopStillInput=-1)
    return record


class _FocusLastInputInfo(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint32), ('dwTime', ctypes.c_uint32)]


def foreground_policy_observation_empty():
    return dict(schemaVersion=1, timeoutMs=-1, inputDeltaMsMod32=-1, knownMask=0,
        errorCode=2, generationQualified=0, policyQualified=0, observationAtomic=False)


def foreground_policy_observation(deadline, *, clock=None):
    """Read session metadata only; neither atomic nor foreground permission proof."""
    record = foreground_policy_observation_empty()
    class BudgetExpired(Exception): pass
    try:
        clock = time.monotonic if clock is None else clock
        end = min(deadline, clock() + 5)
        def call(function, *args):
            if clock() >= end: raise BudgetExpired()
            value = function(*args)
            if clock() >= end: raise BudgetExpired()
            return value
        if clock() >= end: raise BudgetExpired()
        if (ctypes.sizeof(_FocusLastInputInfo) != 8
                or _FocusLastInputInfo.dwTime.offset != 4):
            return record
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        user.SystemParametersInfoW.argtypes = [ctypes.c_uint32, ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32]
        user.SystemParametersInfoW.restype = ctypes.c_int32
        user.GetLastInputInfo.argtypes = [ctypes.POINTER(_FocusLastInputInfo)]
        user.GetLastInputInfo.restype = ctypes.c_int32
        kernel.GetTickCount64.argtypes = []; kernel.GetTickCount64.restype = ctypes.c_uint64
        record['errorCode'] = 3
        timeout = ctypes.c_uint32()
        result = call(user.SystemParametersInfoW, 0x2000, 0, ctypes.byref(timeout), 0)
        if type(result) is not int or result == 0: return record
        record['timeoutMs'] = int(timeout.value); record['knownMask'] |= 1
        record['errorCode'] = 4
        last_input = _FocusLastInputInfo(cbSize=8)
        result = call(user.GetLastInputInfo, ctypes.byref(last_input))
        if type(result) is not int or result == 0: return record
        record['errorCode'] = 5
        tick = call(kernel.GetTickCount64)
        if type(tick) is not int or not 0 <= tick < 2**64: return record
        # dwTime is not guaranteed monotonic. Export only this modulo-32
        # difference, never absolute ticks, input events or an eligibility claim.
        record['inputDeltaMsMod32'] = ((tick & 0xffffffff) - last_input.dwTime) & 0xffffffff
        record['knownMask'] |= 2; record['errorCode'] = 0
    except BudgetExpired:
        record['errorCode'] = 1
    except Exception:
        pass  # Optional metadata cannot replace the original focus result.
    return record


def integer(value, minimum=1):
    require(type(value) is int and minimum <= value < 2**64, '관찰 정수 형식이 다릅니다')


def shape(value, keys):
    require(type(value) is dict and set(value) == set(keys), '관찰 필드가 다릅니다')


def bounded_object(path):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'JSON 중복 필드를 허용하지 않습니다')
            result[key] = value
        return result

    def constant(_):
        raise ValueError('JSON 비유한 수를 허용하지 않습니다')

    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(MAX_JSON + 1)
        require(len(raw) <= MAX_JSON, 'JSON 입력 상한을 초과했습니다')
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (OSError, TypeError, UnicodeError, RecursionError) as exc:
        raise ValueError('JSON 입력을 읽을 수 없습니다') from exc
    require(type(value) is dict, 'JSON 최상위 객체가 없습니다')
    return value, hashlib.sha256(raw).hexdigest()


def decimal(value):
    require(type(value) is str and re.fullmatch('[1-9][0-9]{0,19}', value),
            '양의 bounded decimal 실행 식별자가 없습니다')
    return value


def commit_sha(value):
    require(type(value) is str and re.fullmatch('[0-9a-f]{40}', value) and value != '0' * 40,
            '유효한 source commit SHA가 없습니다')
    return value


def public_repository(value, owned=False):
    require(type(value) is dict, '공개 repository 객체가 없습니다')
    require_public({'repository': value})
    name = value.get('full_name')
    require(type(name) is str and re.fullmatch('[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}', name),
            'repository 이름 형식이 다릅니다')
    integer(value.get('id'))
    if owned: require(name == REPOSITORY, '소유 공개 repository가 다릅니다')
    return value


def public_event(env):
    path = env.get('GITHUB_EVENT_PATH')
    require(type(path) is str and bool(path), '실제 공개 event 파일 경로가 없습니다')
    event, digest = bounded_object(path)
    public_repository(event.get('repository'), owned=True)
    return event, digest


def event_actor(event, env):
    login = env.get('GITHUB_ACTOR')
    actor_id = decimal(env.get('GITHUB_ACTOR_ID'))
    sender = event.get('sender')
    if 'sender' not in event and env.get('GITHUB_EVENT_NAME') == 'schedule':
        fixed = FIXED_ACTORS.get(login)
        require(fixed is not None and str(fixed[0]) == actor_id, 'schedule actor fallback이 다릅니다')
        sender = {'login': login, 'id': fixed[0], 'type': fixed[1]}
    require(type(sender) is dict, '실제 event sender가 없습니다')
    sender_login, sender_id, sender_type = sender.get('login'), sender.get('id'), sender.get('type')
    integer(sender_id)
    require(sender_type in ('User', 'Bot') and type(sender_login) is str, 'event sender 유형이 다릅니다')
    account = sender_login.removesuffix('[bot]') if sender_type == 'Bot' else sender_login
    require(re.fullmatch('[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?', account)
            and '--' not in account and (sender_type == 'Bot' or '[bot]' not in sender_login),
            'event sender login 형식이 다릅니다')
    require(sender_login == login and str(sender_id) == actor_id, 'event/env actor 바인딩이 다릅니다')
    if sender_login in FIXED_ACTORS:
        require((sender_id, sender_type) == FIXED_ACTORS[sender_login], '고정 actor tuple이 다릅니다')
    return sender_login, sender_id, sender_type


def product_version():
    product, _ = bounded_object(ROOT / 'config/product.json')
    version = product.get('version')
    require(product.get('repository') == REPOSITORY and type(version) is str
            and re.fullmatch(r'(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})', version),
            'canonical product version이 없습니다')
    return version


def source_git_environment():
    names=('SystemRoot','WINDIR','SystemDrive','ComSpec','PATH','PATHEXT','TEMP','TMP')
    env={key:value for key in names if (value:=os.environ.get(key)) is not None}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0',
               GIT_NO_REPLACE_OBJECTS='1',GIT_NO_LAZY_FETCH='1',GIT_OPTIONAL_LOCKS='0')
    return env


def source_git(root, operation, source, deadline):
    """One fixed, local read; bounded RAM, wait and cleanup, no stream logging."""
    commit_sha(source)
    operations={'identity':(('rev-parse','--show-toplevel','--verify','HEAD'),32768),
                'type':(('cat-file','-t',source),16), 'size':(('cat-file','-s',source),16),
                'content':(('cat-file','commit',source),MAX_JSON)}
    require(operation in operations,'고정 source Git read가 아닙니다')
    arguments,limit=operations[operation];git=shutil.which('git')
    def read_budget():return deadline-time.monotonic()-.25  # reserve cleanup before launch and wait
    require(git is not None and Path(git).is_absolute() and read_budget()>0,'설치된 source Git read 시간이 없습니다')
    command=[git,'--no-pager','--no-replace-objects','--no-lazy-fetch','-C',str(root),*arguments]
    try:
        env=source_git_environment()
        if read_budget()<=0:raise TimeoutError()
        process=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0)
    except Exception:raise ValueError('고정 source Git process를 시작하지 못했습니다') from None
    output=bytearray();failed=threading.Event();overflow=threading.Event()
    def read():
        try:
            while True:
                # One pipe read detects a short overflow even if Git keeps stdout open.
                left=limit-len(output)
                block=process.stdout.read1(min(4096,left+1))
                if not block:break
                output.extend(block[:left])
                if len(block)>left:
                    overflow.set()
                    try:process.kill()
                    except Exception:failed.set()
                    break
        except Exception:failed.set()
        finally:
            try:process.stdout.close()
            except Exception:failed.set()
    worker=threading.Thread(target=read,name='opengeul-source-git',daemon=True);started=False
    try:
        worker.start();started=True
        remaining=read_budget()
        require(remaining>0,'source Git read 시간이 초과했습니다')
        process.wait(timeout=remaining)
    except Exception:failed.set()
    finally:
        if process.poll() is None:
            try:process.kill()
            except Exception:failed.set()
            try:process.wait(timeout=max(0,deadline-time.monotonic()))
            except Exception:failed.set()
        if started:worker.join(max(0,deadline-time.monotonic()))
        else:
            try:process.stdout.close()
            except Exception:failed.set()
    require(process.returncode==0 and not failed.is_set() and not overflow.is_set()
            and not worker.is_alive() and time.monotonic()<deadline,'고정 source Git read가 완료되지 않았습니다')
    return bytes(output)


def source_commit_parents(raw, source):
    commit_sha(source)
    require(type(raw) is bytes and 0<len(raw)<=MAX_JSON,'원 commit 객체 크기가 다릅니다')
    require(hashlib.sha1(b'commit '+str(len(raw)).encode('ascii')+b'\0'+raw).hexdigest()==source,
            '원 commit 객체 SHA가 다릅니다')
    header,separator,_=raw.partition(b'\n\n')
    require(separator and len(header)<=16384 and b'\r' not in header and b'\0' not in header,'원 commit header가 다릅니다')
    rows=header.split(b'\n')
    require(len(rows)<=256 and re.fullmatch(rb'tree [0-9a-f]{40}',rows[0]) is not None
            and sum(row.startswith(b'tree ') for row in rows)==1,'원 commit tree header가 다릅니다')
    parents=[]
    for row in rows:
        if row.startswith(b'parent'):
            require(re.fullmatch(rb'parent [0-9a-f]{40}',row) is not None,'원 commit parent 형식이 다릅니다')
            parents.append(commit_sha(row[7:].decode('ascii')))
    require(len(parents)==2 and len(set(parents))==2,'원 commit의 서로 다른 두 부모가 필요합니다')
    return tuple(parents)


def checkout_merge_context(source, base, head, *, root=None):
    """Separate source admission budget; never extends an OS/input deadline."""
    deadline=time.monotonic()+10
    for value in (source,base,head):commit_sha(value)
    root=Path(ROOT if root is None else root).absolute()
    require('..' not in root.parts and not any(c in str(root) for c in '\r\n'),'source root 별칭을 허용하지 않습니다')
    for path in (root,*root.parents):
        value=path.lstat()
        require(not stat.S_ISLNK(value.st_mode) and not getattr(value,'st_file_attributes',0)&0x400,'source root 링크를 허용하지 않습니다')
    before=root.lstat();require(stat.S_ISDIR(before.st_mode),'source root directory가 필요합니다')
    def identity():
        raw=source_git(root,'identity',source,deadline)
        rows=raw.decode('utf-8','strict').splitlines()
        require(len(rows)==2 and Path(rows[0])==root and rows[1]==source,'실제 checkout root/HEAD가 source SHA와 다릅니다')
    identity()
    require(source_git(root,'type',source,deadline)==b'commit\n','source 객체 종류가 commit이 아닙니다')
    size=source_git(root,'size',source,deadline)
    require(re.fullmatch(rb'[1-9][0-9]{0,6}\n',size) is not None and int(size)<=MAX_JSON,'원 source commit 크기 상한이 다릅니다')
    raw=source_git(root,'content',source,deadline)
    require(len(raw)==int(size) and source_commit_parents(raw,source)==(base,head),'실제 checkout merge의 두 부모가 event base/head와 다릅니다')
    identity();after=root.lstat()
    require(stat.S_ISDIR(after.st_mode) and not getattr(after,'st_file_attributes',0)&0x400
            and (before.st_dev,before.st_ino)==(after.st_dev,after.st_ino)
            and time.monotonic()<deadline,'source checkout root 세대 또는 검증 시간이 다릅니다')


def pull_request_context(event, env):
    pr = event.get('pull_request')
    require(type(pr) is dict, 'pull request 객체가 없습니다')
    number = event.get('number'); integer(number)
    require(type(pr.get('number')) is int and pr['number'] == number
            and env.get('GITHUB_REF') == f'refs/pull/{number}/merge', 'PR number/merge ref가 다릅니다')
    for side in ('head', 'base'):
        row = pr.get(side)
        require(type(row) is dict, 'PR head/base 객체가 없습니다')
        repo = public_repository(row.get('repo'), owned=side == 'base')
        commit_sha(row.get('sha'))
        ref = row.get('ref'); text(ref)
        require(bool(ref) and not any(ord(c) <= 32 or ord(c) == 127 or c in '~^:?*[\\' for c in ref)
                and not any(part.startswith('.') or part.endswith('.lock') for part in ref.split('/'))
                and not any(token in ref for token in ('..', '//', '@{'))
                and not ref.startswith('/') and not ref.endswith(('/', '.')) and ref != '@',
                'PR branch ref 형식이 다릅니다')
        if side == 'base':
            require(ref == 'main' and repo['id'] == event['repository']['id'], 'PR base 바인딩이 다릅니다')
        key = 'GITHUB_' + side.upper() + '_REF'
        if key in env: require(env[key] == ref, 'PR head/base env 바인딩이 다릅니다')
    merge = pr.get('merge_commit_sha')
    if merge is not None:commit_sha(merge)
    checkout_merge_context(env['GITHUB_SHA'],pr['base']['sha'],pr['head']['sha'])


def binding(env):
    fixed = {'GITHUB_ACTIONS': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted', 'GITHUB_REPOSITORY': REPOSITORY}
    require(all(env.get(k) == v for k, v in fixed.items()), '허용된 공개 hosted 실행이 아닙니다')
    source = commit_sha(env.get('GITHUB_SHA'))
    run_id = decimal(env.get('GITHUB_RUN_ID')); attempt = decimal(env.get('GITHUB_RUN_ATTEMPT'))
    event, digest = public_event(env)
    actor, actor_id, actor_type = event_actor(event, env)
    event_name, ref, job = env.get('GITHUB_EVENT_NAME'), env.get('GITHUB_REF'), env.get('GITHUB_JOB')
    workflow = env.get('GITHUB_WORKFLOW_REF')
    version = product_version()
    if ref == BRANCH:
        context = 'diagnostic'
        require(event_name == 'workflow_dispatch' and actor == 'ATLKR' and attempt == '1' and job == 'observe'
                and workflow == f'{REPOSITORY}/.github/workflows/store-package.yml@{BRANCH}',
                '허용된 고정 ARM 진단 실행이 아닙니다')
    elif workflow == f'{REPOSITORY}/.github/workflows/store-package.yml@refs/heads/main':
        context = 'store'
        require(event_name == 'workflow_dispatch' and ref == 'refs/heads/main' and job == 'store-native-arm64'
                and env.get('ARCHITECTURE') == 'arm64' and actor in FIXED_ACTORS,
                '허용된 ARM Store 준비 실행이 아닙니다')
    else:
        context = 'source'
        require(job in SOURCE_JOBS and event_name in ('push', 'workflow_dispatch', 'schedule', 'pull_request')
                and workflow == f'{REPOSITORY}/.github/workflows/msix.yml@{ref}',
                '허용된 ARM Source workflow/job이 아닙니다')
        if event_name == 'push':
            tag = f'refs/tags/v{version}'
            require(ref == 'refs/heads/main' or ref == tag or (type(ref) is str and
                    re.fullmatch(re.escape(tag) + r'-dev\.[1-9][0-9]{0,19}\.[1-9][0-9]{0,19}', ref)),
                    'canonical main/tag Source ref가 아닙니다')
            require(event.get('ref') == ref and event.get('deleted') is False, '실제 push ref가 다릅니다')
        elif event_name == 'pull_request':
            pull_request_context(event, env)
        else:
            require(ref == 'refs/heads/main', 'manual/schedule Source ref가 main이 아닙니다')
    if event_name == 'workflow_dispatch':
        require(event.get('ref') in (ref, ref.removeprefix('refs/heads/')), '실제 manual event ref가 다릅니다')
    return {'sourceCommit': source, 'runId': run_id, 'runAttempt': attempt,
            'repository': REPOSITORY, 'actor': actor, 'actorId': actor_id, 'actorType': actor_type,
            'ref': ref, 'event': event_name, 'job': job, 'workflowRef': workflow,
            'context': context, 'productVersion': version, 'eventSha256': digest}


def safe_output(path):
    path = Path(path).absolute()
    require('..' not in path.parts, '출력 경로 별칭을 허용하지 않습니다')
    for p in (path, *path.parents):
        if p.exists() or p.is_symlink():
            s = p.lstat()
            require(not stat.S_ISLNK(s.st_mode) and not getattr(s, 'st_file_attributes', 0) & 0x400,
                    '출력 symlink/reparse를 허용하지 않습니다')
    require(path.parent.is_dir() and not path.exists(), '기존 진단 출력을 덮어쓰지 않습니다')
    return path


def validate_windows(value):
    shape(value, ('foregroundHwnd', 'windows', 'truncated'))
    integer(value['foregroundHwnd'], 0)
    require(type(value['truncated']) is bool and type(value['windows']) is list
            and len(value['windows']) <= MAX_WINDOWS, '창 관찰 상한이 다릅니다')
    seen = set()
    for row in value['windows']:
        shape(row, ('hwnd', 'processId', 'threadId', 'title', 'className', 'visible', 'enabled', 'rectangle'))
        for k in ('hwnd', 'processId', 'threadId'): integer(row[k])
        require(row['hwnd'] not in seen, '중복 HWND를 허용하지 않습니다'); seen.add(row['hwnd'])
        text(row['title']); text(row['className'])
        require(type(row['visible']) is bool and type(row['enabled']) is bool
                and type(row['rectangle']) is list and len(row['rectangle']) == 4
                and all(type(n) is int and -100000 <= n <= 100000 for n in row['rectangle']),
                '창 상태/좌표 형식이 다릅니다')


def validate_uia(value, hwnd):
    require(type(value) is dict and set(value) in ({'hwnd', 'nodes', 'truncated'}, {'hwnd', 'nodes', 'truncated', 'error'}),
            'UIA 관찰 필드가 다릅니다')
    require(value['hwnd'] == hwnd and type(value['nodes']) is list and len(value['nodes']) <= MAX_UIA
            and type(value['truncated']) is bool, 'UIA 상한이 다릅니다')
    for row in value['nodes']:
        shape(row, ('name', 'controlType', 'automationId', 'className', 'processId', 'enabled', 'offscreen'))
        for key in ('name', 'automationId', 'className'): text(row[key])
        integer(row['controlType'], 0); integer(row['processId'], 0)
        require(type(row['enabled']) is bool and type(row['offscreen']) is bool, 'UIA 상태 형식이 다릅니다')
    if 'error' in value:
        shape(value['error'], ('type', 'hresult')); text(value['error']['type']); text(value['error']['hresult'])


def observe(probe, env, output):
    scope = binding(env); output = safe_output(output); host = probe.host()
    shape(host, ('processId', 'processMachine', 'nativeMachine')); integer(host['processId'])
    require(type(host['processMachine']) is int and host['processMachine'] in (0, 0x8664)
            and type(host['nativeMachine']) is int and host['nativeMachine'] == 0xAA64,
            '실제 Windows ARM64 호스트가 아닙니다')
    windows = probe.windows(); validate_windows(windows)
    foreground = next((r for r in windows['windows'] if r['hwnd'] == windows['foregroundHwnd']), None)
    uia = []
    if windows['foregroundHwnd']:
        tree = probe.uia(windows['foregroundHwnd']); validate_uia(tree, windows['foregroundHwnd']); uia.append(tree)
    pids = list(dict.fromkeys(([foreground['processId']] if foreground else [])
        + [n['processId'] for tree in uia for n in tree['nodes'] if n['processId']]
        + [r['processId'] for r in windows['windows'] if r['visible']]))[:MAX_PROCESSES]
    processes = probe.processes(pids)
    require(type(processes) is list and len(processes) == len(pids)
            and [r.get('processId') for r in processes] == pids, '제한된 process 관찰이 다릅니다')
    for row in processes:
        shape(row, ('processId', 'imagePath', 'imageBytes', 'imageSha256', 'createdFileTime', 'sessionId',
                    'processMachine', 'nativeMachine', 'signature'))
        integer(row['processId']); text(row['imagePath'], 1024); integer(row['imageBytes'], 0)
        require(row['imageSha256'] == '' or re.fullmatch('[0-9a-f]{64}', row['imageSha256']), '이미지 SHA 형식이 다릅니다')
        integer(row['createdFileTime'], 0); integer(row['sessionId'], 0)
        require((row['processMachine'] is None and row['nativeMachine'] is None) or
                all(type(row[k]) is int and 0 <= row[k] <= 65535 for k in ('processMachine', 'nativeMachine')),
                'process 아키텍처 관찰 형식이 다릅니다')
        shape(row['signature'], ('status', 'subject', 'issuer', 'thumbprint', 'publisherMicrosoft'))
        for key in ('status', 'subject', 'issuer', 'thumbprint'): text(row['signature'][key])
        require(type(row['signature']['publisherMicrosoft']) is bool, '서명 판정 형식이 다릅니다')
    output.mkdir()
    image = output / 'foreground-desktop.png'; dimensions = probe.screen(image)
    shape(dimensions, ('width', 'height'))
    require(all(type(v) is int and 0 < v <= 8192 for v in dimensions.values())
            and dimensions['width'] * dimensions['height'] <= 20_000_000
            and image.is_file() and not image.is_symlink() and 8 <= image.stat().st_size <= 8 * 1024 * 1024,
            '화면 관찰 상한이 다릅니다')
    data = image.read_bytes(); require(data.startswith(b'\x89PNG\r\n\x1a\n'), '화면 PNG 형식이 다릅니다')
    value = {'formatVersion': 1, **scope, 'readOnly': True, 'inputsPerformed': 0,
             'diagnosticOnly': True, 'sourceQualified': False, 'productExecuted': False,
             'hostReadyQualified': False, 'scope': 'Windows ARM64 hosted foreground 관찰만; consent/registry/process/input 변경 없음',
             'helperSha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             'controller': {**host, 'native': host['processMachine'] == 0},
             'foreground': foreground, 'windowObservation': windows, 'processes': processes, 'uia': uia,
             'screen': {**dimensions, 'path': image.name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}}
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    require(len(raw) <= MAX_JSON, 'JSON 관찰 상한을 초과했습니다')
    with (output / 'observation.json').open('xb') as stream: stream.write(raw)
    return value


PRIVACY_FOOTER = 'ms-appx-web://microsoft.windows.cloudexperiencehost/core/view/oobeLightFooterHost.html'
PAGING_WARNING = ('Windows created a temporary paging file on your computer because of a problem that occurred '
                  'with your paging file configuration when you started your computer.  The total paging file '
                  'size for all disk drives may be somewhat larger than the size you specified.')


def owned_os_candidate(observed, session_id, windows_directory, executable, title, class_name, *, relative_path=None, owner_only=True):
    window = observed.get('foreground')
    require(type(window) is dict and window['title'] == title and window['className'] == class_name
            and window['visible'] is True and window['enabled'] is True, '관측된 OS 전경 창이 다릅니다')
    processes = [p for p in observed['processes'] if p['processId'] == window['processId']]
    require(len(processes) == 1, 'OS 창 소유 process가 유일하지 않습니다'); process = processes[0]
    signature = process['signature']
    expected_path = ntpath.join(windows_directory, relative_path or ntpath.join('System32', executable))
    require(ntpath.normcase(process['imagePath']) == ntpath.normcase(expected_path)
            and process['createdFileTime'] > 0 and process['sessionId'] == session_id
            and process['processMachine'] == 0 and process['nativeMachine'] == 0xAA64
            and process['imageBytes'] > 0 and re.fullmatch('[0-9a-f]{64}', process['imageSha256'])
            and signature['status'] == 'Valid' and signature['publisherMicrosoft'] is True
            and re.search(r'(?:^|,\s*)CN=Microsoft Windows(?:,|$)', signature['subject'])
            and re.search(r'(?:^|,\s*)O=Microsoft Corporation(?:,|$)', signature['subject']),
            'OS process의 경로·native·생성시각·session·Microsoft 서명이 다릅니다')
    trees = [t for t in observed['uia'] if t['hwnd'] == window['hwnd']]
    require(len(trees) == 1 and 'error' not in trees[0] and trees[0]['truncated'] is False
            and trees[0]['nodes'] and (not owner_only or all(n['processId'] == window['processId'] for n in trees[0]['nodes'])),
            'OS 창 UIA 소유권/완전성이 다릅니다')
    return {'hwnd': window['hwnd'], 'window': window, 'process': process,
            'uia': trees[0], 'operation': 'WM_CLOSE', 'kind': executable}


def privacy_candidate(observed, session_id, windows_directory):
    candidate = owned_os_candidate(observed, session_id, windows_directory,
                                   'WWAHost.exe', 'Microsoft account', 'Windows.UI.Core.CoreWindow')
    nodes = candidate['uia']['nodes']
    require(any(n['name'] == 'Choose privacy settings for your device' and n['controlType'] == 50033 and not n['offscreen'] for n in nodes)
            and any(n['name'] == 'Windows Setup' and n['controlType'] == 50006 for n in nodes)
            and any(n['name'] == PRIVACY_FOOTER and n['controlType'] == 50033 for n in nodes)
            and sum(n['name'] == 'Next, tab through all privacy settings to continue' and
                    n['automationId'] == 'OobeSettingsAcceptButton' and n['controlType'] == 50000 and
                    n['enabled'] and not n['offscreen'] for n in nodes) == 1,
            '관측된 CloudExperienceHost 개인정보 페이지 문맥이 다릅니다')
    return candidate


def paging_candidate(observed, session_id, windows_directory):
    candidate = owned_os_candidate(observed, session_id, windows_directory,
                                   'SystemPropertiesPerformance.exe', 'System Properties', '#32770')
    nodes = candidate['uia']['nodes']
    require(any(n['name'] == bounded(PAGING_WARNING) and n['controlType'] == 50020 for n in nodes)
            and sum(n['name'] == 'OK' and n['controlType'] == 50000 and n['enabled'] and not n['offscreen'] for n in nodes) == 1,
            '관측된 임시 paging-file 경고 문맥이 다릅니다')
    return candidate


def foreground_transition(probe):
    """OS 창 정상 닫기 뒤 전경 전환을 최대 2초·21회 읽기만 관찰한다."""
    start = time.monotonic(); deadline = start + 2; samples = []; windows = None
    for _ in range(21):
        if samples and time.monotonic() > deadline: break
        windows = probe.windows(); validate_windows(windows)
        foreground = next((w for w in windows['windows'] if w['hwnd'] == windows['foregroundHwnd']), None)
        samples.append({'elapsedMs': round((time.monotonic() - start) * 1000),
                        'foregroundHwnd': windows['foregroundHwnd'], 'foreground': foreground})
        remaining = deadline - time.monotonic()
        if remaining <= 0: break
        time.sleep(min(0.1, remaining))
    return {'samples': samples, 'windowObservation': windows}


def search_candidate(observed, session_id, windows_directory):
    candidate = owned_os_candidate(observed, session_id, windows_directory, 'SearchHost.exe', 'Search',
        'Windows.UI.Core.CoreWindow', relative_path=ntpath.join('SystemApps',
        'MicrosoftWindows.Client.CBS_cw5n1h2txyewy', 'SearchHost.exe'), owner_only=False)
    nodes = candidate['uia']['nodes']; owner = candidate['process']['processId']
    require(nodes[0]['name'] == 'Search' and nodes[0]['className'] == 'Windows.UI.Core.CoreWindow'
            and nodes[0]['controlType'] == 50032 and nodes[0]['processId'] == owner
            and sum(n['name'] == 'Search box' and n['automationId'] == 'SearchTextBox' and
                    n['className'] == 'RichEditBox' and n['controlType'] == 50004 and n['processId'] == owner
                    and n['enabled'] and not n['offscreen'] for n in nodes) == 1,
            '관측된 Windows Search root/SearchTextBox 문맥이 다릅니다')
    child_pids = set(n['processId'] for n in nodes) - {owner}
    require(len(child_pids) <= 3 and all(pid > 0 for pid in child_pids), 'Search UIA child PID 상한이 다릅니다')
    prefix = ntpath.join(ntpath.splitdrive(windows_directory)[0] + '\\', 'Program Files (x86)',
                         'Microsoft', 'EdgeWebView', 'Application')
    for pid in child_pids:
        processes = [p for p in observed['processes'] if p['processId'] == pid]
        require(len(processes) == 1, 'Search UIA child process 바인딩이 없습니다'); process = processes[0]
        suffix = process['imagePath'][len(prefix):] if ntpath.normcase(process['imagePath']).startswith(ntpath.normcase(prefix) + '\\') else ''
        signature = process['signature']
        require(re.fullmatch(r'\\[0-9]{1,5}(?:\.[0-9]{1,5}){3}\\msedgewebview2\.exe', suffix, re.IGNORECASE)
                and process['createdFileTime'] >= candidate['process']['createdFileTime']
                and process['sessionId'] == session_id and process['processMachine'] == 0 and process['nativeMachine'] == 0xAA64
                and process['imageBytes'] > 0 and re.fullmatch('[0-9a-f]{64}', process['imageSha256'])
                and signature['status'] == 'Valid' and signature['publisherMicrosoft'] is True
                and re.search(r'(?:^|,\s*)CN=Microsoft Corporation(?:,|$)', signature['subject'])
                and re.search(r'(?:^|,\s*)O=Microsoft Corporation(?:,|$)', signature['subject']),
                'Search UIA child의 native/생성시각/session/정확 EdgeWebView 경로/서명이 다릅니다')
    candidate['boundUiaChildProcesses'] = [p for p in observed['processes'] if p['processId'] in child_pids]
    return candidate


class WindowsProbe:
    def __init__(self):
        require(os.name == 'nt', 'Windows 전용 관찰입니다')
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.dwm = ctypes.WinDLL('dwmapi', use_last_error=True)
        self.dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, W.LPVOID, W.DWORD]
        self.dwm.DwmGetWindowAttribute.restype = W.LONG
        self.callback = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        for name, args, result in [('EnumWindows', [self.callback, W.LPARAM], W.BOOL),
             ('GetForegroundWindow', [], W.HWND), ('GetWindowThreadProcessId', [W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
             ('GetWindowTextW', [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
             ('GetWindowTextLengthW', [W.HWND], ctypes.c_int),
             ('GetClassNameW', [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
             ('IsWindowVisible', [W.HWND], W.BOOL), ('IsWindowEnabled', [W.HWND], W.BOOL),
             ('IsWindow', [W.HWND], W.BOOL),
             ('SendMessageTimeoutW', [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, ctypes.POINTER(ctypes.c_size_t)], ctypes.c_ssize_t),
             ('GetWindowRect', [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL)]:
            f = getattr(self.user, name); f.argtypes = args; f.restype = result
        for name, args, result in [('GetCurrentProcess', [], W.HANDLE), ('GetCurrentProcessId', [], W.DWORD),
             ('IsWow64Process2', [W.HANDLE, ctypes.POINTER(W.WORD), ctypes.POINTER(W.WORD)], W.BOOL),
             ('OpenProcess', [W.DWORD, W.BOOL, W.DWORD], W.HANDLE), ('CloseHandle', [W.HANDLE], W.BOOL),
             ('QueryFullProcessImageNameW', [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)], W.BOOL),
             ('ProcessIdToSessionId', [W.DWORD, ctypes.POINTER(W.DWORD)], W.BOOL),
             ('GetWindowsDirectoryW', [W.LPWSTR, W.UINT], W.UINT),
             ('GetExitCodeProcess', [W.HANDLE, ctypes.POINTER(W.DWORD)], W.BOOL),
             ('GetProcessTimes', [W.HANDLE, *[ctypes.POINTER(W.FILETIME)] * 4], W.BOOL)]:
            f = getattr(self.kernel, name); f.argtypes = args; f.restype = result

    def host(self):
        process = W.WORD(); native = W.WORD()
        require(self.kernel.IsWow64Process2(self.kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)),
                '실제 host native machine을 읽지 못했습니다')
        return {'processId': int(self.kernel.GetCurrentProcessId()), 'processMachine': process.value, 'nativeMachine': native.value}

    def session_id(self):
        session = W.DWORD()
        require(self.kernel.ProcessIdToSessionId(self.kernel.GetCurrentProcessId(), ctypes.byref(session)),
                '현재 controller session을 읽지 못했습니다')
        return session.value

    def windows_directory(self):
        path = ctypes.create_unicode_buffer(1024)
        size = self.kernel.GetWindowsDirectoryW(path, 1024)
        require(0 < size < 1024, 'Windows system 경로를 읽지 못했습니다')
        return path.value

    def windows(self):
        foreground = int(self.user.GetForegroundWindow() or 0); rows = []; truncated = False
        def read(hwnd, _):
            nonlocal truncated
            if any(row['hwnd'] == int(hwnd) for row in rows): return True
            if len(rows) >= MAX_WINDOWS: truncated = True; return False
            pid = W.DWORD(); tid = self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not tid or not pid.value: return True
            title = ctypes.create_unicode_buffer(257); cls = ctypes.create_unicode_buffer(257); rect = W.RECT()
            self.user.GetWindowTextW(hwnd, title, 257); self.user.GetClassNameW(hwnd, cls, 257); self.user.GetWindowRect(hwnd, ctypes.byref(rect))
            rows.append({'hwnd': int(hwnd), 'processId': pid.value, 'threadId': int(tid), 'title': bounded(title.value),
                         'className': bounded(cls.value), 'visible': bool(self.user.IsWindowVisible(hwnd)),
                         'enabled': bool(self.user.IsWindowEnabled(hwnd)), 'rectangle': [rect.left, rect.top, rect.right, rect.bottom]})
            return True
        # EnumWindows may enumerate many hidden windows before the foreground.
        # Read that exact HWND first, retaining the same total bound and no input.
        if foreground: read(foreground, 0)
        callback = self.callback(read); self.user.EnumWindows(callback, 0)
        return {'foregroundHwnd': foreground, 'windows': rows, 'truncated': truncated}

    def uia(self, hwnd):
        result = {'hwnd': hwnd, 'nodes': [], 'truncated': False}
        try:
            from pywinauto.uia_defines import IUIA
            api = IUIA(); root = api.iuia.ElementFromHandle(hwnd); walker = api.iuia.ControlViewWalker; pending = [root]
            while pending and len(result['nodes']) < MAX_UIA:
                element = pending.pop(); result['nodes'].append({'name': bounded(element.CurrentName),
                    'controlType': int(element.CurrentControlType), 'automationId': bounded(element.CurrentAutomationId),
                    'className': bounded(element.CurrentClassName), 'processId': int(element.CurrentProcessId),
                    'enabled': bool(element.CurrentIsEnabled), 'offscreen': bool(element.CurrentIsOffscreen)})
                child = walker.GetFirstChildElement(element); siblings = []
                while child and len(siblings) + len(pending) + len(result['nodes']) < MAX_UIA:
                    siblings.append(child); child = walker.GetNextSiblingElement(child)
                if child: result['truncated'] = True
                pending.extend(reversed(siblings))
            if pending: result['truncated'] = True
        except Exception as e:
            result['error'] = {'type': bounded(type(e).__name__), 'hresult': f'0x{getattr(e, "hresult", 0) & 0xffffffff:08x}'}
        return result

    def processes(self, pids, *, deadline=None):
        rows = []
        for pid in pids:
            if deadline is not None: require(time.monotonic() < deadline, '시작 process 관찰 시간이 초과했습니다')
            row = {'processId': pid, 'imagePath': '', 'imageBytes': 0, 'imageSha256': '', 'createdFileTime': 0,
                   'sessionId': 0, 'processMachine': None, 'nativeMachine': None,
                   'signature': {'status': 'Unavailable', 'subject': '', 'issuer': '', 'thumbprint': '', 'publisherMicrosoft': False}}
            session = W.DWORD()
            if self.kernel.ProcessIdToSessionId(pid, ctypes.byref(session)): row['sessionId'] = session.value
            handle = self.kernel.OpenProcess(0x1000, False, pid)
            if handle:
                try:
                    process = W.WORD(); native = W.WORD()
                    if self.kernel.IsWow64Process2(handle, ctypes.byref(process), ctypes.byref(native)):
                        row['processMachine'] = process.value; row['nativeMachine'] = native.value
                    size = W.DWORD(32768); name = ctypes.create_unicode_buffer(size.value)
                    if self.kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)) and len(name.value) <= 1024:
                        row['imagePath'] = bounded(name.value, 1024)
                    times = [W.FILETIME() for _ in range(4)]
                    if self.kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                        row['createdFileTime'] = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                finally: self.kernel.CloseHandle(handle)
            path = Path(row['imagePath'])
            if row['imagePath'] and path.is_file() and not path.is_symlink() and path.stat().st_size <= 128 * 1024 * 1024:
                row['imageBytes'] = path.stat().st_size
                with path.open('rb') as f:
                    h = hashlib.sha256()
                    for chunk in iter(lambda: f.read(1024 * 1024), b''):
                        if deadline is not None: require(time.monotonic() < deadline, '시작 process 이미지 관찰 시간이 초과했습니다')
                        h.update(chunk)
                row['imageSha256'] = h.hexdigest()
            rows.append(row)
        # 경로는 stdin JSON으로 전달한다. shell text/argv/env에서 실행하지 않는다.
        script = "$p=[Console]::In.ReadToEnd()|ConvertFrom-Json; @($p|ForEach-Object { try { $s=Get-AuthenticodeSignature -LiteralPath $_ -ErrorAction Stop; @{status=[string]$s.Status;subject=[string]$s.SignerCertificate.Subject;issuer=[string]$s.SignerCertificate.Issuer;thumbprint=[string]$s.SignerCertificate.Thumbprint} } catch { @{status='Unavailable';subject='';issuer='';thumbprint=''} } })|ConvertTo-Json -Compress"
        timeout = 20
        if deadline is not None:
            remaining = deadline - time.monotonic()
            require(remaining > 0, '시작 process 서명 관찰 시간이 남아 있지 않습니다')
            timeout = min(timeout, remaining)
        try:
            completed = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', script],
                input=json.dumps([r['imagePath'] for r in rows]).encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
            require(completed.returncode == 0 and len(completed.stdout) <= 16384, '서명 관찰 상한을 벗어났습니다')
            signatures = json.loads(completed.stdout.decode('utf-8-sig'))
            if type(signatures) is dict: signatures = [signatures]
            require(type(signatures) is list and len(signatures) == len(rows), '서명 관찰 개수가 다릅니다')
            for row, signature in zip(rows, signatures):
                fields = {key: bounded(signature.get(key, '')) for key in ('status', 'subject', 'issuer', 'thumbprint')}
                fields['publisherMicrosoft'] = fields['status'] == 'Valid' and bool(re.search(r'(?:CN|O)=Microsoft(?: Windows| Corporation)', fields['subject']))
                row['signature'] = fields
        except (OSError, subprocess.SubprocessError, ValueError): pass
        if deadline is not None: require(time.monotonic() <= deadline, '시작 process 서명 관찰 시간이 초과했습니다')
        return rows

    def current(self, hwnd):
        windows = self.windows(); validate_windows(windows)
        window = next((w for w in windows['windows'] if w['hwnd'] == hwnd), None)
        require(window is not None and windows['foregroundHwnd'] == hwnd,
                '관측한 OS 창이 현재 전경 창과 다릅니다')
        tree = self.uia(hwnd); validate_uia(tree, hwnd)
        pids = list(dict.fromkeys([window['processId']] + [n['processId'] for n in tree['nodes'] if n['processId']]))
        require(len(pids) <= MAX_PROCESSES, 'OS UIA 소유 process 상한을 넘었습니다')
        return {'foreground': window, 'processes': self.processes(pids), 'uia': [tree]}

    def close_verified(self, candidate):
        classifiers = {'WWAHost.exe': privacy_candidate, 'SystemPropertiesPerformance.exe': paging_candidate,
                       'SearchHost.exe': search_candidate}
        require(candidate['kind'] in classifiers, '알 수 없는 OS 창 닫기를 허용하지 않습니다')
        classifier = classifiers[candidate['kind']]
        fresh = classifier(self.current(candidate['hwnd']), self.session_id(), self.windows_directory())
        require(fresh['process'] == candidate['process'] and
                fresh.get('boundUiaChildProcesses') == candidate.get('boundUiaChildProcesses') and
                all(fresh['window'][k] == candidate['window'][k] for k in
                    ('hwnd', 'processId', 'threadId', 'title', 'className', 'visible', 'enabled')),
                '닫기 직전 OS 창/PID/생성시각/이미지/서명이 변경됐습니다')
        handle = self.kernel.OpenProcess(0x1000, False, candidate['process']['processId'])
        require(handle, '닫기 직전 소유 process handle을 열지 못했습니다')
        ownership_changed = False; post_send_error = None; states = []; sample_count = 0; start = time.monotonic()
        try:
            times = [W.FILETIME() for _ in range(4)]; process = W.WORD(); native = W.WORD()
            require(self.kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]) and
                    ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime) == candidate['process']['createdFileTime']
                    and self.kernel.IsWow64Process2(handle, ctypes.byref(process), ctypes.byref(native))
                    and process.value == 0 and native.value == 0xAA64,
                    '닫기 직전 held process 생성시각/native가 변경됐습니다')
            pid = W.DWORD(); thread = self.user.GetWindowThreadProcessId(candidate['hwnd'], ctypes.byref(pid))
            require(pid.value == candidate['process']['processId'] and thread == candidate['window']['threadId'],
                    '닫기 직전 HWND 소유권이 변경됐습니다')
            require(int(self.user.GetForegroundWindow() or 0) == candidate['hwnd'],
                    '닫기 직전 전경 HWND가 변경됐습니다')
            before_state = self.window_state(candidate, handle); before_state['elapsedMs'] = round((time.monotonic() - start) * 1000)
            require(before_state['ownerMatches'] and before_state['foregroundHwnd'] == candidate['hwnd'],
                    '닫기 직전 native 창 상태 소유권이 다릅니다')
            result = ctypes.c_size_t()
            delivered = bool(self.user.SendMessageTimeoutW(candidate['hwnd'], 0x0010, 0, 0, 0x0002, 3000, ctypes.byref(result)))
            deadline = time.monotonic() + 10
            try:
                while True:
                    state = self.window_state(candidate, handle); state['elapsedMs'] = round((time.monotonic() - start) * 1000)
                    sample_count += 1; states.append(state)
                    if len(states) > 32: del states[16]
                    if state['surfaceDismissed']: break
                    if state['windowExists'] and not state['ownerMatches']: ownership_changed = True; break
                    if time.monotonic() >= deadline: break
                    time.sleep(0.1)
            except Exception as error:
                post_send_error = bounded(type(error).__name__)
        finally: self.kernel.CloseHandle(handle)
        after_release = None
        try: after_release = self.window_state(candidate, None); after_release['elapsedMs'] = round((time.monotonic() - start) * 1000)
        except Exception as error: post_send_error = bounded(type(error).__name__)
        final = states[-1] if states else None
        dismissed = bool(final and final['surfaceDismissed'] and not ownership_changed and post_send_error is None)
        return {'operation': 'WM_CLOSE', 'kind': candidate['kind'], 'hwnd': candidate['hwnd'],
                'processId': candidate['process']['processId'], 'createdFileTime': candidate['process']['createdFileTime'],
                'imageSha256': candidate['process']['imageSha256'], 'messageRequests': 1,
                'verifiedOwner': fresh['process'], 'verifiedClass': fresh['window']['className'],
                'boundUiaChildProcesses': fresh.get('boundUiaChildProcesses', []),
                'livePidAndThreadRechecked': True, 'heldProcessCreationAndNativeRechecked': True, 'uiaContextRechecked': True,
                'ownershipChangedAfterSend': ownership_changed, 'messageDelivered': delivered,
                'beforeNativeState': before_state, 'nativeStates': states, 'nativeStateSamples': sample_count,
                'afterHandleReleaseState': after_release,
                'windowExistsAfter': final['windowExists'] if final else None,
                'windowVisibleAfter': final['visible'] if final else None,
                'postSendErrorType': post_send_error,
                'windowDisappeared': bool(dismissed and not final['windowExists']),
                'surfaceDismissed': dismissed, 'dismissalKind': final['dismissalKind'] if dismissed else 'unconfirmed'}

    def window_state(self, candidate, held_handle):
        hwnd = candidate['hwnd']; exists = bool(self.user.IsWindow(hwnd)); foreground = int(self.user.GetForegroundWindow() or 0)
        state = {'hwnd': hwnd, 'windowExists': exists, 'foregroundHwnd': foreground,
                 'processId': None, 'threadId': None, 'title': None, 'className': None, 'visible': None,
                 'enabled': None, 'cloakedBits': None, 'dwmHresult': None, 'heldCreationFileTime': None,
                 'heldProcessMachine': None, 'heldNativeMachine': None, 'ownerMatches': False,
                 'surfaceDismissed': False, 'dismissalKind': 'unconfirmed'}
        if held_handle:
            times = [W.FILETIME() for _ in range(4)]; process = W.WORD(); native = W.WORD()
            if self.kernel.GetProcessTimes(held_handle, *[ctypes.byref(t) for t in times]):
                state['heldCreationFileTime'] = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            if self.kernel.IsWow64Process2(held_handle, ctypes.byref(process), ctypes.byref(native)):
                state['heldProcessMachine'] = process.value; state['heldNativeMachine'] = native.value
        if not exists:
            state.update(surfaceDismissed=True, dismissalKind='destroyed'); return state
        pid = W.DWORD(); thread = self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not thread or not pid.value:
            if not self.user.IsWindow(hwnd): state.update(windowExists=False, surfaceDismissed=True, dismissalKind='destroyed')
            return state
        title = ctypes.create_unicode_buffer(257); cls = ctypes.create_unicode_buffer(257)
        self.user.GetWindowTextW(hwnd, title, 257); self.user.GetClassNameW(hwnd, cls, 257)
        state.update(processId=pid.value, threadId=int(thread), title=bounded(title.value), className=bounded(cls.value),
                     visible=bool(self.user.IsWindowVisible(hwnd)), enabled=bool(self.user.IsWindowEnabled(hwnd)))
        cloaked = W.DWORD(); status = self.dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        state['dwmHresult'] = f'0x{status & 0xffffffff:08x}'
        if status == 0 and not cloaked.value & ~7: state['cloakedBits'] = cloaked.value
        state['ownerMatches'] = (pid.value == candidate['process']['processId'] and thread == candidate['window']['threadId']
            and state['title'] == candidate['window']['title'] and state['className'] == candidate['window']['className']
            and bool(held_handle) and state['heldCreationFileTime'] == candidate['process']['createdFileTime']
            and state['heldProcessMachine'] == 0 and state['heldNativeMachine'] == 0xAA64)
        if state['ownerMatches'] and foreground != hwnd:
            if state['visible'] is False: state.update(surfaceDismissed=True, dismissalKind='hidden')
            elif state['cloakedBits']: state.update(surfaceDismissed=True, dismissalKind='cloaked')
        return state

    def bound_image(self, path, *, deadline):
        """이미 live process와 연결한 경로의 현재 PE/파일/서명만 읽는다. process 경로 대체가 아니다."""
        require(time.monotonic() < deadline, 'bound 이미지 검증 시간이 초과했습니다')
        from e2e.native_architecture import verify_executable
        file = Path(path)
        machine = verify_executable(file, 'arm64')
        size = file.stat().st_size; h = hashlib.sha256(); total = 0
        with file.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                total += len(block); require(total <= size, 'bound 이미지 읽기 중 파일이 커졌습니다'); h.update(block)
        require(total == size and file.stat().st_size == size, 'bound 이미지 읽기 중 파일 크기가 변경됐습니다')
        remaining = deadline - time.monotonic()
        require(remaining > 0, 'bound 이미지 서명 조회 시간이 남아 있지 않습니다')
        script = "$p=[Console]::In.ReadToEnd()|ConvertFrom-Json; @($p|ForEach-Object { $s=Get-AuthenticodeSignature -LiteralPath $_ -ErrorAction Stop; @{status=[string]$s.Status;subject=[string]$s.SignerCertificate.Subject;issuer=[string]$s.SignerCertificate.Issuer;thumbprint=[string]$s.SignerCertificate.Thumbprint} })|ConvertTo-Json -Compress"
        completed = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', script],
            input=json.dumps([str(file)]).encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=min(20, remaining))
        require(time.monotonic() <= deadline, 'bound 이미지 서명 조회 시간이 초과했습니다')
        require(completed.returncode == 0 and len(completed.stdout) <= 16384, 'bound 이미지 서명 조회가 실패했습니다')
        signatures = json.loads(completed.stdout.decode('utf-8-sig'))
        if type(signatures) is dict: signatures = [signatures]
        require(type(signatures) is list and len(signatures) == 1 and type(signatures[0]) is dict, 'bound 이미지 서명 개수가 다릅니다')
        signature = {key: bounded(signatures[0].get(key, '')) for key in ('status', 'subject', 'issuer', 'thumbprint')}
        signature['publisherMicrosoft'] = signature['status'] == 'Valid' and bool(re.search(r'(?:CN|O)=Microsoft(?: Windows| Corporation)', signature['subject']))
        return {'path': path, 'peMachine': machine, 'bytes': size, 'sha256': h.hexdigest(), 'signature': signature}

    def startup_process_state(self, handle, pid, *, observation=None):
        times = [W.FILETIME() for _ in range(4)]; machine = W.WORD(); native = W.WORD(); exit_code = W.DWORD(); session = W.DWORD()
        if observation is not None:
            observation.update(readOnly=True, apiCalls=[], state=None, validation={}, failureCode=None)
        def call(name, *arguments):
            try: succeeded = bool(getattr(self.kernel, name)(*arguments))
            except Exception:
                if observation is not None:
                    observation['apiCalls'].append({'api': name, 'succeeded': None,
                        'lastError': None, 'callException': True})
                    observation['failureCode'] = name + '_exception'
                raise
            if observation is not None:
                last_error = None
                if not succeeded:
                    try:
                        code = ctypes.get_last_error()
                        if type(code) is int and 0 <= code < 2**32: last_error = code
                    except Exception: pass  # Unavailable diagnostics never replace the original rejection.
                observation['apiCalls'].append({'api': name, 'succeeded': succeeded, 'lastError': last_error})
                if not succeeded: observation['failureCode'] = name + '_failed'
            return succeeded
        # Four fixed APIs, in the original short-circuit order; no query follows a failed BOOL.
        require(call('GetProcessTimes', handle, *[ctypes.byref(t) for t in times])
            and call('IsWow64Process2', handle, ctypes.byref(machine), ctypes.byref(native))
            and call('GetExitCodeProcess', handle, ctypes.byref(exit_code))
            and call('ProcessIdToSessionId', pid, ctypes.byref(session)), 'WSL held 생성시각/native/session/exit 조회 실패')
        state = {'createdFileTime': (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime,
                'processMachine': machine.value, 'nativeMachine': native.value, 'sessionId': session.value, 'exitCode': exit_code.value}
        if observation is not None: observation['state'] = dict(state)
        return state

    def startup_bound_process(self, window, expected_path, *, deadline):
        processes = self.processes([window['processId']], deadline=deadline)
        require(len(processes) == 1 and processes[0]['processId'] == window['processId'], '시작 창 소유 process가 다릅니다')
        process = processes[0]; signature = process['signature']
        require(ntpath.normcase(process['imagePath']) == ntpath.normcase(expected_path)
            and process['createdFileTime'] > 0 and process['sessionId'] == self.session_id()
            and process['processMachine'] == 0 and process['nativeMachine'] == 0xAA64
            and process['imageBytes'] > 0 and re.fullmatch('[0-9a-f]{64}', process['imageSha256'])
            and signature['status'] == 'Valid' and signature['publisherMicrosoft'] is True
            and re.search(r'(?:^|,\s*)CN=Microsoft Windows(?:,|$)', signature['subject'])
            and re.search(r'(?:^|,\s*)O=Microsoft Corporation(?:,|$)', signature['subject']),
            '시작 창 실제 경로·native·생성시각·session·Microsoft 서명이 다릅니다')
        return process

    def startup_baseline_state(self, window, process, handle, *, observation=None):
        state = (self.startup_process_state(handle, process['processId']) if observation is None else
                 self.startup_process_state(handle, process['processId'], observation=observation))
        require(state['createdFileTime'] == process['createdFileTime'] and state['processMachine'] == 0
            and state['nativeMachine'] == 0xAA64 and state['sessionId'] == process['sessionId'] == self.session_id()
            and state['exitCode'] == 259, 'Progman held 생성시각/native/session/live 상태가 다릅니다')
        require(self.user.IsWindow(window['hwnd']), 'bound Progman 창이 사라졌습니다')
        owner = W.DWORD(); thread = self.user.GetWindowThreadProcessId(window['hwnd'], ctypes.byref(owner))
        title = ctypes.create_unicode_buffer(257); cls = ctypes.create_unicode_buffer(257)
        self.user.GetWindowTextW(window['hwnd'], title, 257); self.user.GetClassNameW(window['hwnd'], cls, 257)
        require(owner.value == process['processId'] and thread == window['threadId']
            and title.value == window['title'] and cls.value == window['className']
            and self.user.IsWindowVisible(window['hwnd']) and self.user.IsWindowEnabled(window['hwnd']),
            'bound Progman HWND/PID/TID/class/title/상태가 다릅니다')
        return state

    def startup_native_call(self, function, *arguments, deadline):
        require(time.monotonic() < deadline, '시작 창 native 관찰 시간이 초과했습니다')
        value = function(*arguments)
        require(time.monotonic() < deadline, '시작 창 native 관찰 시간이 초과했습니다')
        return value

    def startup_window(self, hwnd, *, deadline):
        call = lambda function, *arguments: self.startup_native_call(function, *arguments, deadline=deadline)
        require(call(self.user.IsWindow, hwnd), '시작 창 HWND를 읽을 수 없습니다')
        owner = W.DWORD(); thread = call(self.user.GetWindowThreadProcessId, hwnd, ctypes.byref(owner))
        require(owner.value and thread, '시작 창 PID/TID를 읽을 수 없습니다')
        ctypes.set_last_error(0)
        length = call(self.user.GetWindowTextLengthW, hwnd)
        require(0 <= length <= 256 and not ctypes.get_last_error(), '시작 창 title 길이를 읽을 수 없습니다')
        title = ctypes.create_unicode_buffer(257); cls = ctypes.create_unicode_buffer(257); rect = W.RECT()
        ctypes.set_last_error(0)
        count = call(self.user.GetWindowTextW, hwnd, title, 257)
        require(not ctypes.get_last_error() and count == length == len(title.value.encode('utf-16-le'))//2, '시작 창 title을 완전히 읽을 수 없습니다')
        count = call(self.user.GetClassNameW, hwnd, cls, 257)
        require(0 < count <= 256 and count == len(cls.value.encode('utf-16-le'))//2, '시작 창 class를 완전히 읽을 수 없습니다')
        require(call(self.user.GetWindowRect, hwnd, ctypes.byref(rect)), '시작 창 rectangle을 읽을 수 없습니다')
        row = {'hwnd': int(hwnd), 'processId': owner.value, 'threadId': int(thread), 'title': title.value,
               'className': cls.value, 'visible': bool(call(self.user.IsWindowVisible, hwnd)),
               'enabled': bool(call(self.user.IsWindowEnabled, hwnd)),
               'rectangle': [rect.left, rect.top, rect.right, rect.bottom]}
        fresh_owner = W.DWORD(); fresh_thread = call(self.user.GetWindowThreadProcessId, hwnd, ctypes.byref(fresh_owner))
        require(call(self.user.IsWindow, hwnd) and fresh_owner.value == row['processId']
                and fresh_thread == row['threadId'], '시작 창 HWND 소유권이 관찰 중 변경됐습니다')
        validate_windows({'foregroundHwnd': int(hwnd), 'windows': [row], 'truncated': False})  # Row schema only.
        return row

    @staticmethod
    def startup_same_window(left, right):
        fields = ('hwnd', 'processId', 'threadId', 'title', 'className', 'visible', 'enabled')
        return left is None and right is None or (type(left) is dict and type(right) is dict
            and all(left.get(name) == right.get(name) for name in fields))

    def startup_candidates(self, expected_path, *, deadline, observation):
        """완료된 native stream의 기존 visible/enabled WSL 후보만 별도 관찰한다."""
        observation.update(readOnly=True, scope='visible-enabled-exact-wsl-startup-candidates',
            enumerationComplete=False, nativeCompleted=False, visits=0, visitLimit=MAX_STARTUP_VISITS,
            candidates=[], foregroundHwnd=0, foreground=None, stage='foregroundBefore', errorType=None)
        seen = set(); stopped = False
        call = lambda function, *arguments: self.startup_native_call(function, *arguments, deadline=deadline)
        try:
            before = int(call(self.user.GetForegroundWindow) or 0)
            observation['foregroundHwnd'] = before
            foreground = self.startup_window(before, deadline=deadline) if before else None
            observation['foreground'] = foreground
            observation['stage'] = 'nativeEnumeration'
            def read(hwnd, _):
                nonlocal stopped
                try:
                    require(observation['visits'] < MAX_STARTUP_VISITS, '시작 창 streamed visit 상한을 초과했습니다')
                    observation['visits'] += 1; hwnd = int(hwnd)
                    require(hwnd not in seen, '시작 창 stream HWND가 중복됐습니다'); seen.add(hwnd)
                    require(call(self.user.IsWindow, hwnd), '시작 창 streamed HWND를 읽을 수 없습니다')
                    owner = W.DWORD(); thread = call(self.user.GetWindowThreadProcessId, hwnd, ctypes.byref(owner))
                    require(owner.value and thread, 'stream HWND 소유권을 읽을 수 없습니다')
                    visible = bool(call(self.user.IsWindowVisible, hwnd)); enabled = bool(call(self.user.IsWindowEnabled, hwnd))
                    def unchanged_omission(class_name=None):
                        fresh_owner = W.DWORD(); fresh_thread = call(self.user.GetWindowThreadProcessId, hwnd, ctypes.byref(fresh_owner))
                        require(call(self.user.IsWindow, hwnd) and fresh_owner.value == owner.value and fresh_thread == thread
                            and bool(call(self.user.IsWindowVisible, hwnd)) == visible
                            and bool(call(self.user.IsWindowEnabled, hwnd)) == enabled, '생략할 HWND 소유권/eligibility가 변경됐습니다')
                        if class_name is not None:
                            fresh_class = ctypes.create_unicode_buffer(257)
                            count = call(self.user.GetClassNameW, hwnd, fresh_class, 257)
                            require(0 < count <= 256 and count == len(fresh_class.value.encode('utf-16-le'))//2
                                and fresh_class.value == class_name, '생략할 HWND class가 변경됐습니다')
                    if not visible or not enabled:
                        unchanged_omission()
                        return True
                    cls = ctypes.create_unicode_buffer(257)
                    count = call(self.user.GetClassNameW, hwnd, cls, 257)
                    require(0 < count <= 256 and count == len(cls.value.encode('utf-16-le'))//2, 'stream class를 읽을 수 없습니다')
                    if cls.value != 'ConsoleWindowClass':
                        unchanged_omission(cls.value)
                        return True
                    row = self.startup_window(hwnd, deadline=deadline)
                    require(row['visible'] and row['enabled'] and row['className'] == cls.value,
                            '시작 창 eligibility가 관찰 중 변경됐습니다')
                    require(row['processId'] == owner.value and row['threadId'] == thread,
                            '시작 창 eligibility 전에 HWND 소유권이 변경됐습니다')
                    if ntpath.normcase(row['title']) != ntpath.normcase(expected_path):
                        require(self.startup_same_window(row, self.startup_window(hwnd, deadline=deadline)),
                                '생략할 Console HWND identity가 변경됐습니다')
                        return True
                    observation['candidates'].append(row)
                    require(len(observation['candidates']) <= 1, 'WSL 시작 창 후보가 여러 개입니다')
                    return True
                except BaseException as error:
                    stopped = True; observation.update(stage='callbackUnavailable', errorType=bounded(type(error).__name__))
                    return False
            callback = self.callback(read)
            completed = bool(call(self.user.EnumWindows, callback, 0))
            observation['nativeCompleted'] = completed
            require(completed and not stopped, 'WSL 시작 후보 native stream이 완료되지 않았습니다')
            observation['stage'] = 'foregroundAfter'
            after = int(call(self.user.GetForegroundWindow) or 0)
            require(after == before, '시작 후보 stream 중 foreground HWND가 변경됐습니다')
            fresh = self.startup_window(after, deadline=deadline) if after else None
            require(self.startup_same_window(foreground, fresh), '시작 후보 stream 중 foreground 소유권이 변경됐습니다')
            for row in observation['candidates']:
                require(self.startup_same_window(row, self.startup_window(row['hwnd'], deadline=deadline)),
                        '시작 후보 HWND가 stream 뒤 변경됐습니다')
            observation.update(enumerationComplete=True, stage='complete')
            return observation
        except BaseException as error:
            observation['errorType'] = bounded(type(error).__name__)
            raise ValueError('WSL 시작 후보의 별도 전체 관찰이 완료되지 않았습니다') from None

    def startup_no_candidate_foreground(self, windows, owned_hwnd, *, deadline, selection):
        # Fixed source sites, not traceback locations or acceptance witnesses.
        # Caller phase1 is wait_startup_foreground's no-candidate selection.
        # 1=fresh FG, 2=eligibility, 3=system path, 4=process bind, 5=held open,
        # 6=baseline1, 7=image, 8=image equality, 9=baseline2, 10=final FG, 11=handoff.
        observation = dict(schemaVersion=1, diagnosticOnly=1, acceptanceEligible=0,
            callerPhaseCode=1, sourceCallsiteCode=0, enteredMask=0, completedMask=0,
            firstFailureKnown=0, firstFailureCallsiteCode=0, handedOff=0,
            baseline1KnownMask=0, baseline1SuccessMask=0, baseline1ExceptionMask=0,
            baseline2KnownMask=0, baseline2SuccessMask=0, baseline2ExceptionMask=0,
            cleanupEntered=0, cleanupCallReturned=-1, cleanupRaised=-1)
        try: selection['noCandidateObservation'] = observation
        except BaseException: pass
        def note(**values):
            try: observation.update(values)
            except BaseException: pass
        def site(code, *, returned=False):
            try:
                if returned: observation['completedMask'] |= 1 << (code-1)
                else:
                    observation['sourceCallsiteCode'] = code
                    observation['enteredMask'] |= 1 << (code-1)
            except BaseException: pass
        def failed():
            try:
                code = observation['sourceCallsiteCode']
                if not observation['firstFailureKnown'] and 1 <= code <= 11:
                    note(firstFailureKnown=1, firstFailureCallsiteCode=code)
            except BaseException: pass
        def baseline(slot, window, process, handle):
            held = {}
            try:
                return call(lambda: self.startup_baseline_state(window, process, handle, observation=held))
            finally:
                try:
                    names = ('GetProcessTimes', 'IsWow64Process2', 'GetExitCodeProcess', 'ProcessIdToSessionId')
                    known = succeeded = exceptions = 0
                    for row in held.get('apiCalls', []):
                        bit = 1 << names.index(row['api'])
                        if type(row['succeeded']) is bool:
                            known |= bit
                            if row['succeeded']: succeeded |= bit
                        if row.get('callException') is True: exceptions |= bit
                    prefix = 'baseline' + str(slot)
                    note(**{prefix+'KnownMask': known, prefix+'SuccessMask': succeeded,
                            prefix+'ExceptionMask': exceptions})
                except BaseException: pass
        try:
            foreground = windows['foregroundHwnd']
            call = lambda function, *arguments: self.startup_native_call(function, *arguments, deadline=deadline)
            site(1)
            require(int(call(self.user.GetForegroundWindow) or 0) == foreground,
                    '후보 없는 시작 foreground가 변경됐습니다')
            site(1, returned=True); site(2)
            if foreground == 0:
                site(2, returned=True); site(11)
                self._startup_activation_guard = {'deadline': deadline, 'allowed': (0, owned_hwnd), 'baseline': None, 'retired': None}
                note(handedOff=1); site(11, returned=True)
                return
            window = next((row for row in windows['windows'] if row['hwnd'] == foreground), None)
            require(window is not None, '후보 없는 시작 foreground HWND를 읽을 수 없습니다')
            if foreground == owned_hwnd:
                pid = int(call(self.kernel.GetCurrentProcessId))
                require(window['processId'] == pid and window['className'] == f'OpenGeulRunnerReadyOwnedProbe_{pid}'
                    and window['title'] == 'OpenGeul CI owned focus probe'
                    and self.startup_same_window(window, self.startup_window(foreground, deadline=deadline)),
                    '후보 없는 helper foreground 소유권이 다릅니다')
                site(2, returned=True); site(11)
                self._startup_activation_guard = {'deadline': deadline, 'allowed': (0, owned_hwnd), 'baseline': None, 'retired': None}
                note(handedOff=1); site(11, returned=True)
                return
            require(window['className'] == 'Progman' and window['title'] == 'Program Manager'
                    and window['visible'] and window['enabled'], '후보 없는 시작 foreground가 검증된 Progman이 아닙니다')
            site(2, returned=True); site(3)
            path = ntpath.join(self.windows_directory(), 'explorer.exe')
            site(3, returned=True); site(4)
            process = self.startup_bound_process(window, path, deadline=deadline)
            site(4, returned=True); site(5)
            require(time.monotonic() < deadline, '후보 없는 Progman handle 시간이 초과했습니다')
            handle = self.kernel.OpenProcess(0x1000, False, process['processId'])
            handed_off = False
            try:
                require(time.monotonic() < deadline and handle, '후보 없는 Progman held handle을 열지 못했습니다')
                site(5, returned=True); site(6)
                baseline(1, window, process, handle)
                site(6, returned=True); site(7)
                image = self.bound_image(path, deadline=deadline)
                site(7, returned=True); site(8)
                require(image['bytes'] == process['imageBytes'] and image['sha256'] == process['imageSha256']
                        and image['signature'] == process['signature'], '후보 없는 Progman PE/파일/서명이 다릅니다')
                site(8, returned=True); site(9)
                baseline(2, window, process, handle)
                site(9, returned=True); site(10)
                require(int(call(self.user.GetForegroundWindow) or 0) == foreground,
                        '후보 없는 Progman foreground가 검증 중 변경됐습니다')
                site(10, returned=True); site(11)
                selection['noCandidateBaseline'] = {'window': window, 'process': process, 'liveImage': image}
                self._startup_activation_guard = {'deadline': deadline, 'allowed': (0, owned_hwnd, foreground),
                    'baseline': (window, process, handle), 'retired': None}
                handed_off = True
                note(handedOff=1); site(11, returned=True)
            except BaseException:
                failed()
                raise
            finally:
                if handle and not handed_off:
                    note(cleanupEntered=1)
                    try:
                        self.kernel.CloseHandle(handle)
                        note(cleanupCallReturned=1, cleanupRaised=0)
                    except BaseException:
                        note(cleanupCallReturned=0, cleanupRaised=1)
                        raise
        except BaseException:
            failed()
            raise

    def startup_activation_guard(self, owned_hwnd):
        guard = self._startup_activation_guard; deadline = guard['deadline']
        call = lambda function, *arguments: self.startup_native_call(function, *arguments, deadline=deadline)
        foreground = int(call(self.user.GetForegroundWindow) or 0)
        require(foreground in guard['allowed'], 'owned 활성화 직전 알 수 없는 foreground입니다')
        if guard['retired'] is not None:
            require(not call(self.user.IsWindow, guard['retired']), 'owned 활성화 직전 retired WSL HWND가 다시 나타났습니다')
        if guard['baseline'] is not None:
            window, process, handle = guard['baseline']
            call(self.startup_baseline_state, window, process, handle)
            require(self.startup_same_window(window, self.startup_window(window['hwnd'], deadline=deadline)),
                    'owned 활성화 직전 Progman HWND 소유권이 변경됐습니다')
        if foreground == owned_hwnd:
            row = self.startup_window(owned_hwnd, deadline=deadline)
            pid = int(call(self.kernel.GetCurrentProcessId))
            require(row['processId'] == pid and row['className'] == f'OpenGeulRunnerReadyOwnedProbe_{pid}'
                    and row['title'] == 'OpenGeul CI owned focus probe', 'owned 활성화 직전 helper foreground 소유권이 다릅니다')
        require(int(call(self.user.GetForegroundWindow) or 0) == foreground,
                'owned 활성화 직전 foreground가 검증 중 변경됐습니다')

    def wait_startup_foreground(self, owned_hwnd, result):
        """첫 owned 활성화 전에 동일 WSL 시작 process의 자연 종료만 최대 65초 읽는다."""
        started = time.monotonic(); deadline = started + 65
        self._startup_activation_guard = None
        selection = {'readOnly': True, 'stage': 'windowObservation'}
        result['startupSelection'] = selection
        windows = self.windows(); validate_windows(windows)
        selection.update(stage='completeWindowObservation', windowCount=len(windows['windows']),
                         truncated=windows['truncated'], foregroundHwnd=windows['foregroundHwnd'])
        require(callable(getattr(getattr(self, 'user', None), 'EnumWindows', None)), 'WSL 시작 창 전체 관찰이 잘렸습니다')
        scoped = {}; result['startupCandidateObservation'] = scoped
        expected_path = ntpath.join(self.windows_directory(), 'System32', 'wsl.exe')
        self.startup_candidates(expected_path, deadline=deadline, observation=scoped)
        require(scoped['enumerationComplete'] is True, 'WSL 시작 후보 전체 관찰이 잘렸습니다')
        rows = ([scoped['foreground']] if scoped['foreground'] else []) + scoped['candidates']
        windows = {'foregroundHwnd': scoped['foregroundHwnd'], 'windows': rows, 'truncated': True}
        selection['stage'] = 'candidateSelection'
        candidates = scoped['candidates']
        require(len(candidates) <= 1, 'WSL 시작 창 후보가 여러 개입니다')
        if not candidates:
            self.startup_no_candidate_foreground(windows, owned_hwnd, deadline=deadline, selection=selection)
            selection['stage'] = 'noCandidate'
            return
        selection['stage'] = 'candidateBinding'
        foreground = candidates[0]
        require(self.startup_same_window(foreground, self.startup_window(foreground['hwnd'], deadline=deadline)),
                '선택한 WSL HWND가 binding 직전 변경됐습니다')
        current_foreground = int(self.startup_native_call(self.user.GetForegroundWindow, deadline=deadline) or 0)
        require(current_foreground == scoped['foregroundHwnd'] and self.startup_same_window(scoped['foreground'],
            self.startup_window(current_foreground, deadline=deadline) if current_foreground else None),
            '선택한 foreground가 binding 직전 변경됐습니다')
        process = self.startup_bound_process(foreground, expected_path, deadline=deadline)
        baseline = None; baseline_process = None; baseline_handle = None; baseline_path = None
        if windows['foregroundHwnd'] not in (0, foreground['hwnd'], owned_hwnd):
            selection['stage'] = 'baselineSelection'
            baseline = next((w for w in windows['windows'] if w['hwnd'] == windows['foregroundHwnd']), None)
            require(baseline and baseline['className'] == 'Progman' and baseline['title'] == 'Program Manager'
                and baseline['visible'] is True and baseline['enabled'] is True, 'WSL 관찰 전 알 수 없는 전경 창입니다')
            baseline_path = ntpath.join(self.windows_directory(), 'explorer.exe')
            selection['stage'] = 'baselineBinding'
            baseline_process = self.startup_bound_process(baseline, baseline_path, deadline=deadline)
        selection['stage'] = 'startupWait'
        trace = {'readOnly': True, 'timeoutSeconds': 65, 'boundWindow': foreground, 'boundProcess': process,
                 'samples': [], 'naturalProcessExitObserved': False, 'stage': 'heldIdentity'}
        result['startupWait'] = trace
        handle = self.kernel.OpenProcess(0x1000, False, process['processId'])
        require(handle, 'WSL held 조회 handle을 열지 못했습니다')
        try:
            if baseline:
                trace.update(boundBaselineWindow=baseline, boundBaselineProcess=baseline_process)
                baseline_handle = self.kernel.OpenProcess(0x1000, False, baseline_process['processId'])
                require(baseline_handle, 'Progman held 조회 handle을 열지 못했습니다')
                trace['stage'] = 'baselineHeldIdentity'
                self.startup_baseline_state(baseline, baseline_process, baseline_handle)
                trace['stage'] = 'baselineLiveImage'
                trace['baselineLiveImage'] = self.bound_image(baseline_path, deadline=deadline)
                require(trace['baselineLiveImage']['bytes'] == baseline_process['imageBytes']
                    and trace['baselineLiveImage']['sha256'] == baseline_process['imageSha256']
                    and trace['baselineLiveImage']['signature'] == baseline_process['signature'],
                    'live Progman process와 실제 PE/파일/서명이 다릅니다')
            trace['stage'] = 'heldIdentity'
            initial_observation = {}; trace['initialHeldObservation'] = initial_observation
            initial = self.startup_process_state(handle, process['processId'], observation=initial_observation)
            def matches(field, code, matched):
                initial_observation['validation'][field] = matched
                if not matched: initial_observation['failureCode'] = code
                return matched
            def same_session():
                if initial['sessionId'] != process['sessionId']: return False
                try: return process['sessionId'] == self.session_id()
                except Exception:
                    initial_observation['failureCode'] = 'controller_session_query_failed'
                    raise
            require(matches('createdFileTime', 'created_file_time_mismatch', initial['createdFileTime'] == process['createdFileTime'])
                and matches('processMachine', 'process_machine_mismatch', initial['processMachine'] == 0)
                and matches('nativeMachine', 'native_machine_mismatch', initial['nativeMachine'] == 0xAA64)
                and matches('sessionId', 'session_mismatch', same_session()), 'WSL held identity가 다릅니다')
            initial_live = matches('live', 'process_not_live', initial['exitCode'] == 259)
            require(initial_live or not self.startup_native_call(self.user.IsWindow, foreground['hwnd'], deadline=deadline),
                    'live WSL held identity가 다릅니다')
            if not initial_live:
                # A selected, identical process may retire while its handle is acquired.
                # This observation alone does not qualify the retirement or foreground.
                initial_observation['failureCode'] = None
                trace['initialProcessExitObserved'] = True
            image_key = 'liveBoundImage' if initial_live else 'initialExitBoundImage'
            trace['stage'] = image_key
            trace[image_key] = self.bound_image(expected_path, deadline=deadline)
            require(trace[image_key]['bytes'] == process['imageBytes']
                and trace[image_key]['sha256'] == process['imageSha256']
                and trace[image_key]['signature'] == process['signature'], 'WSL process와 실제 PE/파일/서명이 다릅니다')
            # Cached comparison prefix only: 1=PID, 2=TID, 4=title, 8=class.
            # API masks: 1=title read, 2=class read; counts and text are never copied.
            def window_match(bit, matched):
                try:
                    window_identity['knownMask'] |= bit
                    if matched: window_identity['successMask'] |= bit
                except BaseException: pass
                return matched
            def window_read(bit, returned):
                try:
                    if type(returned) is int:
                        window_identity['apiKnownMask'] |= bit
                        if returned > 0: window_identity['apiSuccessMask'] |= bit
                except BaseException: pass
            while True:
                window_identity = None
                try:
                    # Reset before the next source query, including a query that raises.
                    trace.pop('windowIdentityObservation', None)
                    window_identity = dict(schemaVersion=1, diagnosticOnly=1, acceptanceEligible=0,
                        knownMask=0, successMask=0, apiKnownMask=0, apiSuccessMask=0,
                        heldExitCodeKnown=0, heldExitCode=0)
                    trace['windowIdentityObservation'] = window_identity
                except BaseException: pass
                trace['stage'] = 'heldIdentity'
                state = self.startup_process_state(handle, process['processId'])
                try:
                    if type(state['exitCode']) is int and 0 <= state['exitCode'] < 2**32:
                        window_identity.update(heldExitCodeKnown=1, heldExitCode=state['exitCode'])
                except BaseException: pass
                require(state['createdFileTime'] == process['createdFileTime'] and state['processMachine'] == 0
                    and state['nativeMachine'] == 0xAA64 and state['sessionId'] == process['sessionId'] == self.session_id(),
                    'WSL held 생성시각/native/session이 다릅니다')
                require(initial_live or state == initial, '최초 종료 뒤 WSL held 상태가 변경됐습니다')
                if baseline: self.startup_baseline_state(baseline, baseline_process, baseline_handle)
                exists = bool(self.user.IsWindow(foreground['hwnd'])); owner = W.DWORD()
                thread = self.user.GetWindowThreadProcessId(foreground['hwnd'], ctypes.byref(owner)) if exists else 0
                current_foreground = int(self.user.GetForegroundWindow() or 0)
                if exists:
                    trace['stage'] = 'windowIdentity'
                    title = ctypes.create_unicode_buffer(257); cls = ctypes.create_unicode_buffer(257)
                    title_return = self.user.GetWindowTextW(foreground['hwnd'], title, 257); window_read(1, title_return)
                    class_return = self.user.GetClassNameW(foreground['hwnd'], cls, 257); window_read(2, class_return)
                    require(window_match(1, owner.value == process['processId']) and window_match(2, thread == foreground['threadId'])
                        and window_match(4, title.value == foreground['title']) and window_match(8, cls.value == foreground['className']), 'WSL HWND/PID/TID/class가 변경됐습니다')
                sample = {'elapsedMs': round((time.monotonic() - started) * 1000), 'windowExists': exists,
                          'foregroundHwnd': current_foreground, 'heldExitCode': state['exitCode']}
                trace['samples'].append(sample)
                if len(trace['samples']) > 32: del trace['samples'][16]
                require(time.monotonic() <= deadline, 'WSL 자연 종료 준비 시간이 초과했습니다')
                if state['exitCode'] != 259:
                    require(not exists, '종료된 WSL 창의 소유 상태가 남았습니다')
                    retired_foregrounds = (0, owned_hwnd, baseline['hwnd']) if baseline else (0, owned_hwnd)
                    require(current_foreground in retired_foregrounds, 'WSL 자연 종료 순간 알 수 없는 전경 창이 나타났습니다')
                    trace['postExitHeldIdentity'] = state
                    trace['stage'] = 'postExitBoundImage'
                    # Failure-only stage. No new API observation or deadline.
                    post_exit_step = 1
                    try:
                        trace['postExitImage'] = self.bound_image(expected_path, deadline=deadline)
                        post_exit_step = 2
                        require(trace['postExitImage'] == trace[image_key], 'WSL 종료 전후 bound PE/파일/hash/서명이 변경됐습니다')
                        if baseline:
                            post_exit_step = 3
                            trace['baselinePostExitImage'] = self.bound_image(baseline_path, deadline=deadline)
                            post_exit_step = 4
                            require(trace['baselinePostExitImage'] == trace['baselineLiveImage'], 'Progman bound PE/파일/hash/서명이 변경됐습니다')
                            post_exit_step = 5
                            self.startup_baseline_state(baseline, baseline_process, baseline_handle)
                        post_exit_step = 6
                        observed = self.startup_process_state(handle, process['processId'])
                        post_exit_step = 7
                        require(observed == state, 'WSL 종료 이미지 검증 뒤 held identity/창이 변경됐습니다')
                        post_exit_step = 8
                        require(not self.user.IsWindow(foreground['hwnd']), 'WSL 종료 이미지 검증 뒤 held identity/창이 변경됐습니다')
                        post_exit_step = 9
                        require(time.monotonic() <= deadline, 'WSL 자연 종료 검증 시간이 초과했습니다')
                        post_exit_step = 10
                        require(int(self.user.GetForegroundWindow() or 0) in retired_foregrounds, 'WSL 종료 검증 중 전경 창이 변경됐습니다')
                    except Exception:
                        try: trace['postExitFailureCode'] = post_exit_step
                        except BaseException: pass
                        raise
                    trace['naturalProcessExitObserved'] = True
                    trace['durationMs'] = round((time.monotonic() - started) * 1000)
                    trace['stage'] = 'naturalExitConfirmed'
                    self._startup_activation_guard = {'deadline': deadline, 'allowed': retired_foregrounds,
                        'baseline': (baseline, baseline_process, baseline_handle) if baseline else None,
                        'retired': foreground['hwnd']}
                    return
                trace['stage'] = 'foregroundIdentity'
                live_foregrounds = (0, foreground['hwnd'], owned_hwnd, baseline['hwnd']) if baseline else (0, foreground['hwnd'], owned_hwnd)
                require(exists and current_foreground in live_foregrounds, 'WSL 기다림 중 알 수 없는 전경/창 변경입니다')
                remaining = deadline - time.monotonic()
                require(remaining > 0, 'WSL 자연 종료 준비 시간이 초과했습니다')
                # 대기 중에도 이 helper 자신의 창만 응답한다. WSL/다른 창에는 메시지를 보내지 않는다.
                message = W.MSG()
                for _ in range(64):
                    if not self.user.PeekMessageW(ctypes.byref(message), owned_hwnd, 0, 0, 1): break
                    self.user.TranslateMessage(ctypes.byref(message)); self.user.DispatchMessageW(ctypes.byref(message))
                time.sleep(min(0.25, remaining))
        finally:
            guard = self._startup_activation_guard
            if baseline_handle and not (guard and guard['baseline'] and guard['baseline'][2] == baseline_handle):
                self.kernel.CloseHandle(baseline_handle)
            self.kernel.CloseHandle(handle)

    def focus_probe(self):
        """현재 helper 자신의 창 하나만 만들고 focus/제거를 검증한다."""
        wndproc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        class WindowClass(ctypes.Structure):
            _fields_ = [('style', W.UINT), ('proc', wndproc), ('classExtra', ctypes.c_int), ('windowExtra', ctypes.c_int),
                        ('instance', W.HINSTANCE), ('icon', W.HICON), ('cursor', W.HANDLE), ('brush', W.HBRUSH),
                        ('menu', W.LPCWSTR), ('name', W.LPCWSTR)]
        self.kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]; self.kernel.GetModuleHandleW.restype = W.HMODULE
        for name, args, result in [
            ('DefWindowProcW', [W.HWND, W.UINT, W.WPARAM, W.LPARAM], ctypes.c_ssize_t),
            ('RegisterClassW', [ctypes.POINTER(WindowClass)], W.WORD),
            ('UnregisterClassW', [W.LPCWSTR, W.HINSTANCE], W.BOOL),
            ('CreateWindowExW', [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID], W.HWND),
            ('ShowWindow', [W.HWND, ctypes.c_int], W.BOOL),
            ('SetForegroundWindow', [W.HWND], W.BOOL), ('DestroyWindow', [W.HWND], W.BOOL),
            ('PeekMessageW', [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT], W.BOOL),
            ('TranslateMessage', [ctypes.POINTER(W.MSG)], W.BOOL), ('DispatchMessageW', [ctypes.POINTER(W.MSG)], ctypes.c_ssize_t)]:
            api = getattr(self.user, name); api.argtypes = args; api.restype = result
        callback = wndproc(lambda hwnd, message, wparam, lparam: self.user.DefWindowProcW(hwnd, message, wparam, lparam))
        pid = int(self.kernel.GetCurrentProcessId()); instance = self.kernel.GetModuleHandleW(None)
        self.kernel.GetCurrentThreadId.argtypes = []; self.kernel.GetCurrentThreadId.restype = W.DWORD
        original_tid = int(self.kernel.GetCurrentThreadId())
        require(pid > 0 and original_tid > 0, 'probe 생성 PID/TID가 유효하지 않습니다')

        def require_owner(window):
            # A failed GetWindowThreadProcessId need not overwrite its PID out parameter.
            owner = W.DWORD()
            tid = int(self.user.GetWindowThreadProcessId(window, ctypes.byref(owner)))
            require(tid == original_tid and owner.value == pid, 'probe HWND PID/TID 소유권이 다릅니다')

        name = f'OpenGeulRunnerReadyOwnedProbe_{pid}'; window_class = WindowClass()
        window_class.proc = callback; window_class.instance = instance; window_class.name = name
        require(self.user.RegisterClassW(ctypes.byref(window_class)), '소유 focus probe class 생성 실패')
        hwnd = None; result = {'processId': pid, 'className': name, 'foregroundMatched': False, 'ownedWindowRemoved': False,
                               'firstFailure': None, 'cleanupFailure': None}
        self.last_focus_probe_result = result
        try:
            hwnd = self.user.CreateWindowExW(0, name, 'OpenGeul CI owned focus probe', 0x00CF0000,
                                            20, 20, 360, 180, None, None, instance, None)
            require(hwnd, '소유 focus probe 창 생성 실패'); hwnd = int(hwnd)
            require_owner(hwnd)
            result.update({'hwnd': hwnd, 'foregroundBefore': int(self.user.GetForegroundWindow() or 0), **self.host()})
            self.wait_startup_foreground(hwnd, result)
            require(self.user.IsWindow(hwnd), '기다림 뒤 probe HWND가 없습니다')
            require_owner(hwnd)
            self.startup_activation_guard(hwnd)
            # 처음에는 숨겨 둔다. 관찰/자연 종료가 끝난 뒤에도 표시 자체로 전경을 바꾸지 않는다.
            deadline = self._startup_activation_guard['deadline']
            self.startup_native_call(self.user.ShowWindow, hwnd, 4, deadline=deadline)  # SW_SHOWNOACTIVATE.
            result['foregroundAtActivation'] = int(self.startup_native_call(self.user.GetForegroundWindow, deadline=deadline) or 0)
            result['foregroundObservation'] = focus_observation_empty()
            result['focusOwnerObservation'] = focus_owner_observation_empty()
            result['foregroundPolicyObservation'] = foreground_policy_observation_empty()
            try:
                baseline = self._startup_activation_guard['baseline']
                observation_end = min(deadline, time.monotonic() + 5)
                result['foregroundObservation'] = focus_visibility_observation(hwnd, result['foregroundAtActivation'],
                    baseline[0]['hwnd'] if baseline is not None else None, observation_end)
                result['focusOwnerObservation'] = focus_owner_input_observation(hwnd, pid, original_tid, observation_end)
                result['foregroundPolicyObservation'] = foreground_policy_observation(observation_end)
            except Exception:
                pass
            require_owner(hwnd)
            self.startup_activation_guard(hwnd)
            # A later return to an allowed HWND cannot erase an earlier
            # unrecognized foreground observed immediately after ShowWindow.
            require(result['foregroundAtActivation'] in self._startup_activation_guard['allowed'],
                    'probe 표시 직후 확인되지 않은 전경 창을 관찰했습니다')
            require(time.monotonic() < deadline, 'owned foreground setter 직전 시작 시간이 초과했습니다')
            result['setForegroundReturned'] = bool(self.startup_native_call(self.user.SetForegroundWindow, hwnd, deadline=deadline))
            message = W.MSG(); deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                for _ in range(64):
                    if not self.user.PeekMessageW(ctypes.byref(message), hwnd, 0, 0, 1): break
                    self.user.TranslateMessage(ctypes.byref(message)); self.user.DispatchMessageW(ctypes.byref(message))
                if int(self.user.GetForegroundWindow() or 0) == hwnd: break
                remaining = deadline - time.monotonic()
                if remaining <= 0: break
                time.sleep(min(0.05, remaining))
            # Keep a late HWND for diagnostics, but never qualify it as a timely match.
            result['foregroundAfter'] = int(self.user.GetForegroundWindow() or 0)
            confirmed_in_time = time.monotonic() < deadline
            try:
                baseline = self._startup_activation_guard['baseline']
                observation = result['foregroundObservation']
                observation['afterForeground'] = focus_foreground_category(result['foregroundAfter'], hwnd,
                    baseline[0]['hwnd'] if baseline is not None else None)
                observation['knownMask'] |= 32
            except Exception:
                pass
            require_owner(hwnd)
            result['foregroundMatched'] = confirmed_in_time and result['foregroundAfter'] == hwnd
            try:
                result['desktopInputObservation'] = focus_desktop_input_observation_empty()
                result['desktopInputObservation'] = focus_desktop_input_observation(
                    hwnd, pid, original_tid, result['foregroundAfter'], self._startup_activation_guard['deadline'])
            except Exception:
                pass
        except Exception as error:
            result['firstFailure'] = {'errorType': bounded(type(error).__name__),
                'failureCode': result.get('startupWait', {}).get('initialHeldObservation', {}).get('failureCode')}
            raise
        finally:
            cleanup_stage = 'ownedWindowObservation'
            try:
                try:
                    if hwnd and self.user.IsWindow(hwnd):
                        cleanup_stage = 'ownedWindowOwnership'
                        require_owner(hwnd)
                        cleanup_stage = 'ownedWindowDestroy'
                        self.user.DestroyWindow(hwnd)
                    cleanup_stage = 'ownedWindowRemoved'
                    result['ownedWindowRemoved'] = not hwnd or not bool(self.user.IsWindow(hwnd))
                    cleanup_stage = 'unregisterClass'
                    require(self.user.UnregisterClassW(name, instance), '소유 focus probe class 제거 실패')
                finally:
                    guard = getattr(self, '_startup_activation_guard', None)
                    if guard and guard['baseline']:
                        try:
                            self.kernel.CloseHandle(guard['baseline'][2]); guard['baseline'] = None
                        except Exception:
                            cleanup_stage = 'baselineHandleRelease'
                            raise
            except Exception as error:
                result['cleanupFailure'] = {'errorType': bounded(type(error).__name__), 'stage': cleanup_stage}
                raise
        return result

    def screen(self, path):
        from PIL import ImageGrab
        screen = ImageGrab.grab(all_screens=False)
        require(screen.width <= 8192 and screen.height <= 8192 and screen.width * screen.height <= 20_000_000,
                '화면 픽셀 상한을 초과했습니다')
        screen.save(path, format='PNG')
        return {'width': screen.width, 'height': screen.height}


def prepare(probe, env, output):
    """검증된 OS 전경 창만 정상 닫고 helper 소유 focus probe로 준비 상태를 확인한다."""
    scope = binding(env); output = safe_output(output); output.mkdir()
    result = {'formatVersion': 1, **scope, 'diagnosticOnly': True, 'sourceQualified': False,
              'productExecuted': False, 'hostReadyQualified': False, 'readOnly': False,
              'scope': '공개 disposable ARM hosted OS 창의 정상 닫기와 helper 소유 focus만 검증',
              'helperSha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'actions': [], 'branchObservations': [], 'inputsPerformed': 0, 'consentInputsPerformed': 0, 'registryWrites': 0,
              'processTerminations': 0, 'focusProbe': None, 'stage': 'beforeObservation'}
    try:
        before = observe(probe, env, output / 'before')
        foreground = before['foreground']
        result['branchObservations'].append({'stage': 'privacySelection', 'foreground': foreground})
        if foreground and foreground['title'] == 'Microsoft account':
            result['stage'] = 'privacyOwnerValidation'
            candidate = privacy_candidate(before, probe.session_id(), probe.windows_directory())
            result['stage'] = 'privacyNormalClose'
            closed = probe.close_verified(candidate); result['actions'].append(closed); result['inputsPerformed'] += 1
            require(closed['messageDelivered'] and closed.get('surfaceDismissed', closed['windowDisappeared']), 'OS 개인정보 창의 정상 닫기가 완료되지 않았습니다')
        result['stage'] = 'osForegroundTransition'
        transition = foreground_transition(probe); result['foregroundTransition'] = transition['samples']
        windows = transition['windowObservation']
        foreground = next((w for w in windows['windows'] if w['hwnd'] == windows['foregroundHwnd']), None)
        result['branchObservations'].append({'stage': 'searchSelection', 'foreground': foreground})
        if foreground and foreground['title'] == 'Search' and foreground['className'] == 'Windows.UI.Core.CoreWindow':
            result['stage'] = 'searchOwnerValidation'
            candidate = search_candidate(probe.current(foreground['hwnd']), probe.session_id(), probe.windows_directory())
            result['stage'] = 'searchNormalClose'
            closed = probe.close_verified(candidate); result['actions'].append(closed); result['inputsPerformed'] += 1
            require(closed['messageDelivered'] and closed.get('surfaceDismissed', closed['windowDisappeared']), '관측된 Windows Search 창의 정상 닫기가 완료되지 않았습니다')
        # Known paging-file warning is handled only if it actually becomes foreground.
        windows = probe.windows(); validate_windows(windows)
        foreground = next((w for w in windows['windows'] if w['hwnd'] == windows['foregroundHwnd']), None)
        result['branchObservations'].append({'stage': 'pagingSelection', 'foreground': foreground})
        if foreground and foreground['title'] == 'System Properties' and foreground['className'] == '#32770':
            result['stage'] = 'pagingOwnerValidation'
            candidate = paging_candidate(probe.current(foreground['hwnd']), probe.session_id(), probe.windows_directory())
            result['stage'] = 'pagingNormalClose'
            closed = probe.close_verified(candidate); result['actions'].append(closed); result['inputsPerformed'] += 1
            require(closed['messageDelivered'] and closed.get('surfaceDismissed', closed['windowDisappeared']), '관측된 paging-file 경고의 정상 닫기가 완료되지 않았습니다')
        result['stage'] = 'ownedFocusProbe'
        windows = probe.windows(); validate_windows(windows)
        result['branchObservations'].append({'stage': 'beforeOwnedProbe', 'foregroundHwnd': windows['foregroundHwnd'],
            'foreground': next((w for w in windows['windows'] if w['hwnd'] == windows['foregroundHwnd']), None)})
        focus = probe.focus_probe(); result['focusProbe'] = focus
        require(focus['setForegroundReturned'] is True and focus['foregroundMatched'] is True and focus['ownedWindowRemoved'] is True,
                'helper 소유 창의 실제 foreground/cleanup 검증이 통과하지 않았습니다')
        result['hostReadyQualified'] = True; result['stage'] = 'complete'
    except Exception as error:
        result['errorType'] = bounded(type(error).__name__)
        if result['focusProbe'] is None:
            result['focusProbe'] = getattr(probe, 'last_focus_probe_result', None)
    finally:
        try:
            observe(probe, env, output / 'after')
            result['afterObservationRetained'] = True
        except Exception as error:
            result['afterObservationRetained'] = False; result['afterErrorType'] = bounded(type(error).__name__)
            result['hostReadyQualified'] = False
        raw = (json.dumps(result, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        require(len(raw) <= MAX_JSON, '준비 결과 JSON 상한을 초과했습니다')
        with (output / 'preparation.json').open('xb') as stream: stream.write(raw)
    require(result['hostReadyQualified'], 'ARM hosted runner 준비가 완료되지 않았습니다')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--prepare', action='store_true', help='검증된 OS 창만 WM_CLOSE로 정상 닫고 owned focus를 검증')
    args = parser.parse_args(); binding(os.environ)
    if args.prepare:
        value = prepare(WindowsProbe(), os.environ, args.output)
        print(json.dumps({'hostReadyQualified': value['hostReadyQualified'], 'inputsPerformed': value['inputsPerformed'],
                          'sourceQualified': False, 'productExecuted': False}, ensure_ascii=False))
        return
    value = observe(WindowsProbe(), os.environ, args.output)
    print(json.dumps({'observationCompleted': True, 'windows': len(value['windowObservation']['windows']),
                      'inputsPerformed': 0, 'sourceQualified': False}, ensure_ascii=False))


if __name__ == '__main__': main()
