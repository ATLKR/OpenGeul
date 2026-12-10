"""Owned native-thread TSF attestation; prerequisites never supply an active result."""
from __future__ import annotations

import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from korean_ime_readiness import validate_record
from native_tsf_profile import build, protocol

CONFIG_NAMES = ('E2E_TSF_PROFILE_RECEIPT', 'E2E_TSF_NATIVE_PYTHON', 'E2E_TSF_READINESS')
WORKER_ENV_NAMES = ('SystemRoot', 'WINDIR', 'TEMP', 'TMP')
# A retired worker does not prove an old target callback has left COM. Keep a
# failed original root generation unusable, including through a new adapter.
_UNPROVED_ROOTS = set()
_ROOT_LOCK = threading.Lock()
MAX_UNPROVED_ROOTS = 64


class TsfProfileError(RuntimeError):
    def __init__(self, code):
        self.code = int(code)
        super().__init__('native_tsf_profile_'+str(self.code))


def need(value, code):
    if not value: raise TsfProfileError(code)


class Budget:
    def __init__(self, *, clock=time.monotonic):
        self.clock = clock; self.deadline = clock()+30
        self.tick_reader = None; self.tick_limit = None
    def check(self):
        need(self.clock() < self.deadline, 12)
        if self.tick_reader is not None:
            now = self.tick_reader()
            need(type(now) is int and 0 <= now < self.tick_limit, 12)
        need(self.clock() < self.deadline, 12)
    def remaining(self):
        self.check()
        remaining = self.deadline-self.clock()
        if self.tick_reader is not None:
            remaining = min(remaining, (self.tick_limit-self.tick_reader())/1000)
        need(remaining > 0, 12)
        return remaining


def require_registered_readiness(row, binding):
    need(type(binding) is dict and set(binding) == {'sourceCommit','sourceRun','runAttempt','job','repository','architecture'}, 2)
    need(binding['repository'] == 'ATLKR/OpenGeul' and
        (binding['job'], binding['architecture']) in (('native-e2e','x64'),('native-e2e-arm64','arm64')), 2)
    return validate_record(row, binding)


def require_active_reply(response, *, request, worker_pid, worker_created, before, readiness, binding, now_tick):
    registered = require_registered_readiness(readiness, binding)['profile']
    actual = protocol.require_success(response, request, worker_pid=worker_pid, worker_created=worker_created,
        expected_clsid_words=protocol.guid_words(registered['providerClsid']),
        expected_profile_words=protocol.guid_words(registered['profileGuid']), now_tick=now_tick)
    need(type(before.get('layout')) is int and actual['layout'] == before['layout'], 9)
    # Every active identity below comes from the native callback, not readiness.
    return dict(profileBackend='native TSF active input thread', layout=actual['layout'],
        profileLayout=actual['profileLayout'], profileType=actual['profileType'], languageId=actual['languageId'],
        providerClsidWords=[actual['clsid'+str(i)] for i in range(4)],
        profileGuidWords=[actual['profile'+str(i)] for i in range(4)],
        registeredComponentSha256=registered['component']['sha256'],
        actualActiveProfileVerified=True, sourceQualified=False)


def _json(path, cap, check):
    def pairs(items):
        result = {}
        for key, value in items:
            need(key not in result, 2); result[key] = value
        return result
    return json.loads(build.read(path, cap, check).decode('utf-8'), object_pairs_hook=pairs,
        parse_constant=lambda unused: need(False, 2))


def worker_environment():
    # No environment iteration/copy and no credentials/PYTHONPATH/PYTHONHOME.
    return {name:value for name in WORKER_ENV_NAMES if (value:=os.environ.get(name)) is not None}


class _FileTime(C.Structure):
    _fields_ = [('low', C.c_uint32), ('high', C.c_uint32)]


class WindowsRuntime:
    def __init__(self, budget):
        need(os.name == 'nt', 1)
        self.budget = budget; self.kernel = C.WinDLL('kernel32', use_last_error=True)
        H, U, B, F = C.c_void_p, C.c_uint32, C.c_int32, C.POINTER(_FileTime)
        for name, args, result in (
            ('GetTickCount64', [], C.c_uint64), ('OpenThread', [U,B,U], H),
            ('GetThreadId', [H], U), ('GetProcessIdOfThread', [H], U), ('GetProcessId', [H], U),
            ('GetThreadTimes', [H,F,F,F,F], B), ('GetProcessTimes', [H,F,F,F,F], B),
            ('WaitForSingleObject', [H,U], U), ('CloseHandle', [H], B)):
            function = getattr(self.kernel, name); function.argtypes = args; function.restype = result
    def call(self, function, *arguments):
        self.budget.check(); result = function(*arguments); self.budget.check(); return result
    def tick(self): return int(self.call(self.kernel.GetTickCount64))
    def _created(self, function, handle):
        values = [_FileTime() for unused in range(4)]
        need(self.call(function, handle, *(C.byref(value) for value in values)), 5)
        return values[0].low | values[0].high << 32
    def hold_thread(self, tid, pid):
        self.budget.check()
        handle = self.kernel.OpenThread(0x100800, False, tid)
        try:
            self.budget.check(); need(handle, 5)
            created = self._created(self.kernel.GetThreadTimes, handle)
            self.check_thread(handle, tid, pid, created)
            return handle, created
        except BaseException:
            if handle: self.kernel.CloseHandle(handle)
            raise
    def check_thread(self, handle, tid, pid, created):
        need(self.call(self.kernel.WaitForSingleObject, handle, 0) == 258, 5)
        need(self.call(self.kernel.GetThreadId, handle) == tid and
             self.call(self.kernel.GetProcessIdOfThread, handle) == pid, 5)
        need(self._created(self.kernel.GetThreadTimes, handle) == created and created > 0, 5)
        need(self.call(self.kernel.WaitForSingleObject, handle, 0) == 258, 5)
    def worker_created(self, child):
        handle = int(child._handle)
        need(self.call(self.kernel.GetProcessId, handle) == child.pid, 6)
        created = self._created(self.kernel.GetProcessTimes, handle)
        need(created > 0, 6); return created
    def close_thread(self, handle):
        # Cleanup may still close our own handle after expiry; no target query.
        need(self.kernel.CloseHandle(handle), 11)


class NativeTsfProfileAdapter:
    def __init__(self, keyboard, *, receipt_path, native_python, readiness_path):
        def source_path(value):
            path = Path(value)
            return build.plain(path if path.is_absolute() else ROOT/path)
        self.keyboard = keyboard; self.receipt_path = source_path(receipt_path)
        self.native_python = source_path(native_python); self.readiness_path = source_path(readiness_path)
        self.architecture = keyboard.runtime['nativeArchitecture']['architecture']
        need(self.architecture in build.MACHINES and Path(keyboard.source_root).resolve() == ROOT, 1)
        self.binding = {**keyboard.binding, 'architecture':self.architecture}
        self.pending_worker = None; self.pending_thread = None; self.pending_directory = None
        self.unusable = False
    @classmethod
    def from_environment(cls, keyboard):
        values = [os.environ.get(name) for name in CONFIG_NAMES]
        need(all(type(value) is str and value for value in values), 1)
        result = cls(keyboard, receipt_path=values[0], native_python=values[1], readiness_path=values[2])
        # This is only registered-profile preparation before an official HKL
        # selection. active_profile revalidates it under the runtime deadline.
        result.registered(Budget().check)
        return result
    def registered(self, check):
        check(); row = _json(self.readiness_path, 128*1024, check)
        result = require_registered_readiness(row, self.binding); check(); return result
    def component(self, readiness, check):
        pin = readiness['profile']['component']
        raw = build.read(Path(pin['path']), 64*1024*1024, check)
        need(len(raw) == pin['bytes'] and hashlib.sha256(raw).hexdigest() == pin['sha256'], 3)
        from native_architecture import pe_machine
        pe_machine(raw[:4096], self.architecture); check()
    def prepared(self, check):
        return build.require_prepared(self.receipt_path, architecture=self.architecture,
            native_python=self.native_python, binding=self.keyboard.binding, check=check)
    def _retire(self, child, budget):
        if child is None or child.returncode is not None:
            if self.pending_worker is child: self.pending_worker = None
            return
        self.pending_worker = child  # Preserve uncertain ownership; never launch another query over it.
        child.kill()  # Windows Popen uses its original process handle, never an app PID.
        child.wait(timeout=budget.remaining())
        self.pending_worker = None; budget.check()
    def active_profile(self):
        need(not self.unusable and self.pending_worker is None and self.pending_thread is None
            and self.pending_directory is None, 11)
        budget = Budget(); runtime = WindowsRuntime(budget)
        started = runtime.tick(); budget.tick_reader = runtime.kernel.GetTickCount64
        budget.tick_limit = started+30000
        child = thread = directory = None; primary = None; result = None
        try:
            prepared = self.prepared(budget.check)
            registered = self.registered(budget.check); self.component(registered, budget.check)
            budget.check(); before = self.keyboard.ready(language=0x0412); budget.check()
            root = self.keyboard.processes[before['rootPid']]
            focus = self.keyboard.processes[before['focusPid']]
            root_generation = (before['rootPid'], root['creation'])
            need(root_generation not in _UNPROVED_ROOTS and len(_UNPROVED_ROOTS) < MAX_UNPROVED_ROOTS, 11)
            thread, thread_created = runtime.hold_thread(before['focusTid'], before['focusPid'])
            self.pending_thread = thread
            nonce = secrets.randbits(128)
            need(nonce != 0, 4)
            request = dict(schemaVersion=1, machine=build.MACHINES[self.architecture],
                rootPid=before['rootPid'], rootTid=self.keyboard.root_record['tid'], rootCreated=root['creation'],
                rootHwnd=before['root'], focusPid=before['focusPid'], focusTid=before['focusTid'],
                focusCreated=focus['creation'], focusThreadCreated=thread_created, focusHwnd=before['focus'],
                startedTick=started, deadlineTick=budget.tick_limit, nonce0=nonce & (2**64-1), nonce1=nonce >> 64)
            request.update({'dllHash'+str(i):word for i, word in enumerate(
                protocol.sha256_words(prepared['receipt']['library']['sha256']))})
            encoded = protocol.encode_request(request)
            directory = Path(tempfile.mkdtemp(prefix='opengeul-tsf-query-'))
            source = directory/'request.numeric.json'; target = directory/'response.numeric.json'
            source.write_bytes(encoded); budget.check()
            with source.open('rb') as incoming, target.open('xb') as outgoing:
                budget.check()
                with _ROOT_LOCK:
                    need(root_generation not in _UNPROVED_ROOTS
                        and len(_UNPROVED_ROOTS) < MAX_UNPROVED_ROOTS, 11)
                    self.unusable = True; _UNPROVED_ROOTS.add(root_generation)
                child = subprocess.Popen([prepared['nativePython'],'-I','-B','-X','utf8',
                    prepared['worker'], prepared['dll']], stdin=incoming, stdout=outgoing,
                    stderr=subprocess.DEVNULL, env=worker_environment(), close_fds=True)
                budget.check(); worker_created = runtime.worker_created(child)
                need(child.pid not in (before['rootPid'], before['focusPid']), 6)
                remaining = budget.remaining()-3
                need(remaining > 0, 12)
                child.wait(timeout=remaining); budget.check()
            need(child.returncode == 0, 7)
            response = protocol.parse_response(build.read(target, protocol.MAX_BYTES, budget.check))
            profile = require_active_reply(response, request=request, worker_pid=child.pid,
                worker_created=worker_created, before=before, readiness=registered, binding=self.binding,
                now_tick=runtime.tick())
            runtime.check_thread(thread, before['focusTid'], before['focusPid'], thread_created)
            budget.check(); after = self.keyboard.ready(language=0x0412); budget.check()
            need(after == before, 10)
            need(self.registered(budget.check) == registered, 2)
            self.component(registered, budget.check); self.prepared(budget.check)
            budget.check()
            result = dict(source=dict(self.keyboard.binding), focus=before, profile=profile,
                nativeObservation=dict(response), sourceQualified=False)
        except BaseException as error:
            primary = error
            raise
        finally:
            cleanup_failure = None
            try: self._retire(child, budget)
            except BaseException as error: cleanup_failure = error
            if thread is not None:
                try:
                    runtime.close_thread(thread); self.pending_thread = None
                except BaseException as error:
                    if cleanup_failure is None: cleanup_failure = error
            if child is not None and child.returncode is not None:
                try:
                    handle = getattr(child, '_handle', None)
                    if handle is not None: handle.Close()
                except BaseException as error:
                    if cleanup_failure is None: cleanup_failure = error
            if directory is not None:
                if child is None or child.returncode is not None:
                    try: shutil.rmtree(directory)
                    except BaseException as error:
                        if cleanup_failure is None: cleanup_failure = error
                else:
                    self.pending_directory = directory
            if primary is None and cleanup_failure is not None: raise cleanup_failure
        budget.check()
        with _ROOT_LOCK: _UNPROVED_ROOTS.remove(root_generation)
        self.unusable = False
        return result
