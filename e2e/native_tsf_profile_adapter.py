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


def failure_observation_empty():
    return dict(schemaVersion=2, stageCode=0, failureCode=0, request={}, workerPid=0,
        workerCreated=0, workerExitCodeKnown=0, workerExitCode=0, workerExitBeforeCleanup=0,
        responseAttempted=0, responseReasonCode=0, response={}, responseObservedTick=0,
        parentCleanupAttempted=0, parentCleanupCompleted=0, parentCleanupFailureCode=0)


def _observe(row, **values):
    # Optional diagnostics must never replace a primary exception or a guard.
    try: row.update(values)
    except BaseException: pass


def _bound_response(response, request, worker_pid, worker_created, now_tick):
    # Failed ACK/HRESULT fields are observations, not active-profile authority.
    need(all(response[key] == request[key] for key in protocol.REQUEST_FIELDS), 8)
    need((response['workerPid'], response['workerCreated']) == (worker_pid, worker_created)
        and worker_pid > 0 and worker_created > 0
        and worker_pid not in (request['rootPid'], request['focusPid']), 8)
    need(response['workerTid'] > 0 and response['workerTid'] not in
        (request['rootTid'], request['focusTid']), 8)
    need(type(now_tick) is int and request['startedTick'] <= response['finishedTick']
        <= now_tick < request['deadlineTick'], 8)


def profile_failure_packet(row, *, phase):
    """Format only a cached, per-call numeric prefix; never query an OS target."""
    need(type(phase) is int and phase in (1, 2), 8)
    empty = failure_observation_empty()
    need(type(row) is dict and set(row) == set(empty), 8)
    for key in set(empty)-{'request', 'response'}:
        need(type(row[key]) is int, 8)
    need(row['schemaVersion'] == 2 and 0 <= row['stageCode'] <= 12
        and 0 <= row['failureCode'] <= 12 and 0 <= row['responseReasonCode'] <= 3
        and 0 <= row['parentCleanupFailureCode'] <= 4, 8)
    for key in ('workerExitCodeKnown', 'workerExitBeforeCleanup', 'responseAttempted',
            'parentCleanupAttempted', 'parentCleanupCompleted'):
        need(row[key] in (0, 1), 8)
    need(0 <= row['workerPid'] < 2**32 and 0 <= row['workerCreated'] < 2**64
        and 0 <= row['responseObservedTick'] < 2**64
        and -(2**31) <= row['workerExitCode'] < 2**32, 8)
    need(bool(row['workerPid']) == bool(row['workerCreated']), 8)
    need(row['workerExitCodeKnown'] or row['workerExitCode'] == 0, 8)
    need(row['workerExitCodeKnown'] >= row['workerExitBeforeCleanup'], 8)
    need(row['parentCleanupCompleted'] <= row['parentCleanupAttempted']
        and not (row['parentCleanupCompleted'] and row['parentCleanupFailureCode']), 8)
    request, response = row['request'], row['response']
    need(type(request) is dict and type(response) is dict, 8)
    digest = (0,)*8
    if request:
        digest = protocol.sha256_words(hashlib.sha256(protocol.encode_request(request)).digest())
    if response:
        need(bool(request) and row['responseAttempted'] == 1 and row['responseReasonCode'] == 0, 8)
        response = protocol.parse_response(protocol.encode_response(response))
        _bound_response(response, request, row['workerPid'], row['workerCreated'], row['responseObservedTick'])
    else: need(row['responseObservedTick'] == 0, 8)
    packet = {key:row[key] for key in ('stageCode', 'failureCode', 'workerPid', 'workerCreated',
        'workerExitCode', 'workerExitBeforeCleanup', 'responseAttempted', 'responseReasonCode',
        'parentCleanupAttempted', 'parentCleanupCompleted', 'parentCleanupFailureCode')}
    packet.update(schemaVersion=2, phaseCode=phase,
        knownMask=int(bool(request)) | (2 if row['workerPid'] else 0)
            | (4 if response else 0) | (8 if row['workerExitCodeKnown'] else 0),
        sourceQualified=0, acceptanceEligible=0, nativeResponse=response)
    packet.update({'requestHash'+str(i):word for i, word in enumerate(digest)})
    data = json.dumps(packet, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
    if len(data) > protocol.MAX_BYTES:
        packet.update(nativeResponse={}, knownMask=packet['knownMask'] & ~4, responseReasonCode=1)
        data = json.dumps(packet, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
    need(len(data) <= protocol.MAX_BYTES, 8)
    return data


_MODE_READY_SEAL=object()


def _mode_ready_empty():
    return dict(schemaVersion=1,diagnosticOnly=1,sourceQualified=0,authority=0,acceptanceEligible=0,
        attemptCount=0,sampleCount=0,statusCode=0,errorCode=0,deadlineKnown=0,
        originalStartedTick=0,deadlineTick=0,firstModeKnown=0,lastModeKnown=0,
        firstModeStatus=0,lastModeStatus=0,inputCallAttempts=0,samples=[])


def _mode_ready_retryable(mode):
    try:
        values={key:mode[key]for key in protocol.MODE_FIELDS}
        protocol._mode(values)
        expected={key:0 for key in protocol.MODE_FIELDS}
        expected.update(modeKnown=0,modeStatus=10,modeOpenValueHresult=1,
            modeConversionValueHresult=protocol.UNKNOWN_HRESULT,modeInstalledMask=3,
            modeReferencesAcquired=5,modeReferencesReleased=5,
            modeEnumerationCount=values['modeEnumerationCount'])
        return values==expected and 2<=values['modeEnumerationCount']<=64
    except BaseException:return False


def _mode_ready_packet(state):
    """Only a cached numeric summary; no clock, target, input or file query."""
    def checked(value):
        empty=_mode_ready_empty()
        need(type(value)is dict and value.keys()==empty.keys(),8)
        fixed=('schemaVersion','diagnosticOnly','sourceQualified','authority','acceptanceEligible','inputCallAttempts')
        need(all(type(value[key])is int and value[key]==empty[key]for key in fixed),8)
        for key in set(empty)-set(fixed)-{'samples'}:need(type(value[key])is int,8)
        need(0<=value['sampleCount']<=value['attemptCount']<=3
            and 0<=value['statusCode']<=5 and 0<=value['errorCode']<=14
            and value['deadlineKnown']in(0,1),8)
        if value['deadlineKnown']:
            need(0<=value['originalStartedTick']<value['deadlineTick']<2**64
                and value['deadlineTick']==value['originalStartedTick']+30000,8)
        else:need(value['originalStartedTick']==value['deadlineTick']==0,8)
        rows=value['samples'];need(type(rows)is list and len(rows)==value['sampleCount'],8)
        prior=value['originalStartedTick']
        for ordinal,row in enumerate(rows,1):
            need(type(row)is dict and set(row)=={'ordinal','startedTick','finishedTick','transportRetired',
                'modeRefsBalanced','requestNonceFresh','sourceOwnerMatched','mode'},8)
            need(all(type(row[key])is int for key in set(row)-{'mode'})and row['ordinal']==ordinal
                and row['transportRetired']==row['requestNonceFresh']==row['sourceOwnerMatched']==1
                and row['modeRefsBalanced']in(0,1),8)
            need(value['deadlineKnown']==1 and prior<=row['startedTick']<=row['finishedTick']<value['deadlineTick'],8)
            prior=row['finishedTick']
            mode=protocol._mode(row['mode'])
            need(row['modeRefsBalanced']==int(mode['modeReferencesAcquired']==mode['modeReferencesReleased']==5),8)
        if rows:
            need((value['firstModeKnown'],value['lastModeKnown'],value['firstModeStatus'],value['lastModeStatus'])==(
                rows[0]['mode']['modeKnown'],rows[-1]['mode']['modeKnown'],
                rows[0]['mode']['modeStatus'],rows[-1]['mode']['modeStatus']),8)
        else:need(value['firstModeKnown']==value['lastModeKnown']==value['firstModeStatus']==value['lastModeStatus']==0,8)
        if value['statusCode']==1:need(bool(rows)and rows[-1]['mode']['modeKnown']==1 and value['errorCode']==0,8)
        if value['statusCode']==2:need(len(rows)==3 and all(_mode_ready_retryable(row['mode'])for row in rows),8)
        if value['statusCode']!=5:need(value['errorCode']==0,8)
        raw=json.dumps(value,ensure_ascii=True,allow_nan=False,separators=(',',':')).encode('ascii')
        need(len(raw)<=4096,8);return raw
    try:return checked(state)
    except BaseException:return checked(_mode_ready_empty())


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
        return self._active_profile_once()

    def current_mode_readiness_packet(self):
        return _mode_ready_packet(getattr(self,'_mode_ready_observation',None))

    def current_mode_ready_profile(self):
        """At most three fully retired callbacks share one original deadline."""
        state=_mode_ready_empty();self._mode_ready_observation=state
        context=dict(seal=_MODE_READY_SEAL,budget=None,runtime=None,firstTick=0,deadlineTick=0,
            monotonicDeadline=None,owner=None,profile=None,nonces=[])
        last=None
        try:
            for attempt in range(1,4):
                need(not self.unusable and self.pending_worker is None and self.pending_thread is None
                    and self.pending_directory is None,11)
                if context['budget']is not None:
                    budget=context['budget'];budget.check()
                    owner=context['owner']
                    if owner is not None:
                        with _ROOT_LOCK:need((owner[0]['rootPid'],owner[1])not in _UNPROVED_ROOTS,11)
                    if budget.remaining()<=3:
                        need(last is not None,12);state['statusCode']=4;return last
                # Keep the original external token, but the captured row must
                # describe this attempt, never a successful earlier callback.
                try:
                    pending=self._failure_observation
                    if type(pending)is tuple and len(pending)==2 and type(pending[0])is object:
                        self._failure_observation=(pending[0],None)
                except BaseException:pass
                state['attemptCount']=attempt
                last=self._active_profile_once(_ready=context)
                budget=context['budget'];budget.check()
                native=last['nativeObservation'];mode={key:last['mode'][key]for key in protocol.MODE_FIELDS}
                protocol._mode(mode)
                state['samples'].append(dict(ordinal=len(state['samples'])+1,
                    startedTick=native['startedTick'],finishedTick=native['finishedTick'],transportRetired=1,
                    modeRefsBalanced=int(mode['modeReferencesAcquired']==mode['modeReferencesReleased']==5),
                    requestNonceFresh=1,sourceOwnerMatched=1,mode=mode))
                state.update(sampleCount=len(state['samples']),firstModeKnown=state['samples'][0]['mode']['modeKnown'],
                    lastModeKnown=mode['modeKnown'],firstModeStatus=state['samples'][0]['mode']['modeStatus'],lastModeStatus=mode['modeStatus'])
                if mode['modeKnown']==1:
                    protocol.require_current_mode(last['mode']);state['statusCode']=1;return last
                if not _mode_ready_retryable(mode):state['statusCode']=3;return last
                if attempt==3:state['statusCode']=2;return last
                remaining=budget.remaining()
                if remaining<=3:state['statusCode']=4;return last
                pause=min(.05,remaining-3);need(pause>0,12)
                time.sleep(pause);budget.check()
        except BaseException as error:
            state['statusCode']=5
            state['errorCode']=error.code if type(error)is TsfProfileError and 1<=error.code<=12 else 13 if isinstance(error,ValueError)else 14
            raise
        finally:
            if context['budget']is not None:
                state.update(deadlineKnown=1,originalStartedTick=context['firstTick'],deadlineTick=context['deadlineTick'])

    def _active_profile_once(self, *, _ready=None):
        observation = failure_observation_empty()
        try:
            pending = self._failure_observation
            if type(pending) is tuple and len(pending) == 2 and type(pending[0]) is object and pending[1] is None:
                self._failure_observation = (pending[0], observation)
        except BaseException: pass
        _observe(observation, stageCode=1)
        need(not self.unusable and self.pending_worker is None and self.pending_thread is None
            and self.pending_directory is None, 11)
        if _ready is not None:need(type(_ready)is dict and _ready.get('seal')is _MODE_READY_SEAL,11)
        if _ready is None or _ready['budget']is None:
            budget = Budget(); runtime = WindowsRuntime(budget)
            started = runtime.tick(); budget.tick_reader = runtime.kernel.GetTickCount64
            budget.tick_limit = started+30000
            if _ready is not None:
                _ready.update(budget=budget,runtime=runtime,firstTick=started,deadlineTick=budget.tick_limit,
                    monotonicDeadline=budget.deadline)
        else:
            budget=_ready['budget'];runtime=_ready['runtime'];budget.check()
            need(budget.deadline==_ready['monotonicDeadline']and budget.tick_limit==_ready['deadlineTick']
                and runtime.budget is budget,12)
            started=runtime.tick();budget.check()
        if _ready is not None:need(budget.remaining()>3,12)
        child = thread = directory = None; primary = None; result = None
        try:
            _observe(observation, stageCode=2)
            prepared = self.prepared(budget.check)
            _observe(observation, stageCode=3)
            registered = self.registered(budget.check); self.component(registered, budget.check)
            _observe(observation, stageCode=4)
            budget.check(); before = self.keyboard.ready(language=0x0412); budget.check()
            root = self.keyboard.processes[before['rootPid']]
            focus = self.keyboard.processes[before['focusPid']]
            root_generation = (before['rootPid'], root['creation'])
            need(root_generation not in _UNPROVED_ROOTS and len(_UNPROVED_ROOTS) < MAX_UNPROVED_ROOTS, 11)
            if _ready is not None and _ready['owner']is not None:
                need((before,root['creation'],focus['creation'])==_ready['owner'][:3],10)
            _observe(observation, stageCode=5)
            thread, thread_created = runtime.hold_thread(before['focusTid'], before['focusPid'])
            self.pending_thread = thread
            if _ready is not None:
                owner=(dict(before),root['creation'],focus['creation'],thread_created)
                if _ready['owner']is None:_ready['owner']=owner
                else:need(owner==_ready['owner'],10)
            nonce = secrets.randbits(128)
            need(nonce != 0, 4)
            if _ready is not None:
                need(nonce not in _ready['nonces']and len(_ready['nonces'])<3,4)
                _ready['nonces'].append(nonce)
            request = dict(schemaVersion=protocol.VERSION, machine=build.MACHINES[self.architecture],
                rootPid=before['rootPid'], rootTid=self.keyboard.root_record['tid'], rootCreated=root['creation'],
                rootHwnd=before['root'], focusPid=before['focusPid'], focusTid=before['focusTid'],
                focusCreated=focus['creation'], focusThreadCreated=thread_created, focusHwnd=before['focus'],
                startedTick=started, deadlineTick=budget.tick_limit, nonce0=nonce & (2**64-1), nonce1=nonce >> 64)
            request.update({'dllHash'+str(i):word for i, word in enumerate(
                protocol.sha256_words(prepared['receipt']['library']['sha256']))})
            encoded = protocol.encode_request(request)
            _observe(observation, request=dict(request))
            directory = Path(tempfile.mkdtemp(prefix='opengeul-tsf-query-'))
            source = directory/'request.numeric.json'; target = directory/'response.numeric.json'
            source.write_bytes(encoded); budget.check()
            with source.open('rb') as incoming, target.open('xb') as outgoing:
                budget.check()
                with _ROOT_LOCK:
                    need(root_generation not in _UNPROVED_ROOTS
                        and len(_UNPROVED_ROOTS) < MAX_UNPROVED_ROOTS, 11)
                    self.unusable = True; _UNPROVED_ROOTS.add(root_generation)
                _observe(observation, stageCode=6)
                child = subprocess.Popen([prepared['nativePython'],'-I','-B','-X','utf8',
                    prepared['worker'], prepared['dll']], stdin=incoming, stdout=outgoing,
                    stderr=subprocess.DEVNULL, env=worker_environment(), close_fds=True)
                budget.check(); worker_created = runtime.worker_created(child)
                need(child.pid not in (before['rootPid'], before['focusPid']), 6)
                _observe(observation, workerPid=child.pid, workerCreated=worker_created, stageCode=7)
                remaining = budget.remaining()-3
                need(remaining > 0, 12)
                child.wait(timeout=remaining); budget.check()
            def read_response():
                budget.check(); _observe(observation, responseAttempted=1)
                try:
                    row = protocol.parse_response(build.read(target, protocol.MAX_BYTES, budget.check))
                except BaseException as error:
                    _observe(observation, responseReasonCode=3 if type(error) is TsfProfileError and error.code == 12 else 1)
                    raise
                try:
                    now = runtime.tick()
                    _bound_response(row, request, child.pid, worker_created, now)
                except BaseException as error:
                    _observe(observation, responseReasonCode=3 if type(error) is TsfProfileError and error.code == 12 else 2)
                    # Keep the original success validator and its exception;
                    # a diagnostic binding failure supplies no native evidence.
                    return row
                _observe(observation, response=dict(row), responseObservedTick=now)
                return row
            if child.returncode != 0:
                # Preserve the original exit failure even if the optional row
                # is missing, malformed, foreign or too late to read.
                try: read_response()
                except BaseException: pass
            need(child.returncode == 0, 7)
            _observe(observation, stageCode=8)
            response = read_response()
            _observe(observation, stageCode=9)
            profile = require_active_reply(response, request=request, worker_pid=child.pid,
                worker_created=worker_created, before=before, readiness=registered, binding=self.binding,
                now_tick=runtime.tick())
            _observe(observation, stageCode=10)
            runtime.check_thread(thread, before['focusTid'], before['focusPid'], thread_created)
            budget.check(); after = self.keyboard.ready(language=0x0412); budget.check()
            need(after == before, 10)
            need(self.registered(budget.check) == registered, 2)
            self.component(registered, budget.check); self.prepared(budget.check)
            budget.check()
            result = dict(source=dict(self.keyboard.binding), focus=before, profile=profile,
                mode=protocol.mode_observation(response), nativeObservation=dict(response), sourceQualified=False)
            if _ready is not None:
                profile_key=json.dumps(dict(source=result['source'],focus=result['focus'],profile=result['profile']),
                    sort_keys=True,ensure_ascii=True,allow_nan=False,separators=(',',':'))
                need(len(profile_key.encode('ascii'))<=4096,8)
                if _ready['profile']is None:_ready['profile']=profile_key
                else:need(profile_key==_ready['profile'],10)
        except BaseException as error:
            if type(error) is TsfProfileError: _observe(observation, failureCode=error.code)
            primary = error
            raise
        finally:
            if child is not None and type(child.returncode) is int:
                _observe(observation, workerExitCodeKnown=1, workerExitCode=child.returncode,
                    workerExitBeforeCleanup=1)
            _observe(observation, parentCleanupAttempted=1)
            cleanup_failure = None
            try: self._retire(child, budget)
            except BaseException as error:
                cleanup_failure = error; _observe(observation, parentCleanupFailureCode=1)
            if thread is not None:
                try:
                    runtime.close_thread(thread); self.pending_thread = None
                except BaseException as error:
                    if cleanup_failure is None:
                        cleanup_failure = error; _observe(observation, parentCleanupFailureCode=2)
            if child is not None and child.returncode is not None:
                try:
                    handle = getattr(child, '_handle', None)
                    if handle is not None: handle.Close()
                except BaseException as error:
                    if cleanup_failure is None:
                        cleanup_failure = error; _observe(observation, parentCleanupFailureCode=3)
            if directory is not None:
                if child is None or child.returncode is not None:
                    try: shutil.rmtree(directory)
                    except BaseException as error:
                        if cleanup_failure is None:
                            cleanup_failure = error; _observe(observation, parentCleanupFailureCode=4)
                else:
                    self.pending_directory = directory
            if child is not None and type(child.returncode) is int and not observation['workerExitCodeKnown']:
                _observe(observation, workerExitCodeKnown=1, workerExitCode=child.returncode)
            if cleanup_failure is None:
                _observe(observation, parentCleanupCompleted=1)
            if primary is None and cleanup_failure is not None:
                _observe(observation, stageCode=11)
                if type(cleanup_failure) is TsfProfileError: _observe(observation, failureCode=cleanup_failure.code)
                raise cleanup_failure
        try: budget.check()
        except BaseException as error:
            _observe(observation, stageCode=12)
            if type(error) is TsfProfileError: _observe(observation, failureCode=error.code)
            raise
        with _ROOT_LOCK: _UNPROVED_ROOTS.remove(root_generation)
        self.unusable = False
        return result
