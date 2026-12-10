"""Closed numeric wire for an owned-thread TSF query; no readiness substitution."""
from __future__ import annotations

import ctypes as C
import json
import re
import uuid

VERSION = 2
MAGIC = 0x4F475446
MAX_BYTES = 4096
MAX_RUNTIME_MS = 30000
WIRE_BYTES = 312
UNKNOWN_HRESULT = -(2**31)
MACHINES = (0x8664, 0xAA64)
REQUEST_FIELDS = ('schemaVersion', 'machine', 'rootPid', 'rootTid', 'rootCreated', 'rootHwnd',
    'focusPid', 'focusTid', 'focusCreated', 'focusThreadCreated', 'focusHwnd',
    'startedTick', 'deadlineTick', 'nonce0', 'nonce1', *(f'dllHash{i}' for i in range(8)))
MODE_SIGNED = ('modeStatus', 'modeManagerHresult', 'modeCompartmentManagerHresult',
    'modeEnumerationHresult', 'modeEnumerationNextHresult', 'modeOpenCompartmentHresult',
    'modeConversionCompartmentHresult', 'modeOpenValueHresult', 'modeConversionValueHresult', 'modeVariantClearHresult')
MODE_FIELDS = (*MODE_SIGNED, 'modeEnumerationCount', 'modeInstalledMask', 'modeOpenType',
    'modeConversionType', 'modeOpen', 'modeConversion', 'modeKnown', 'modeReferencesAcquired', 'modeReferencesReleased')
MODE_OWNER_FIELDS = ('rootPid', 'rootTid', 'rootCreated', 'rootHwnd', 'focusPid', 'focusTid',
    'focusCreated', 'focusThreadCreated', 'focusHwnd', 'callbackPid', 'callbackTid', 'preChecked', 'postChecked')
RESPONSE_FIELDS = (*REQUEST_FIELDS, 'status', 'workerPid', 'workerTid', 'workerCreated', 'finishedTick',
    'nativeStatus', 'nativeAck', 'nativePhase', 'callbackCount', 'rejectionCount', 'activeCallbacks',
    'callbackPid', 'callbackTid', 'preChecked', 'postChecked', 'workerPreChecked', 'workerPostChecked',
    'managerHresult', 'activeHresult', 'profileType', 'languageId', 'layout', 'profileLayout',
    *(f'clsid{i}' for i in range(4)), *(f'profile{i}' for i in range(4)),
    'hookInstalled', 'dispatchReturned', 'hookRemoved', 'quiescent', 'mappingClosed',
    'dllReleased', 'handlesClosed', 'targetCleanupAck', 'cleanupAck',
    'win32ApiCode', 'win32ErrorKnown', 'win32Error', *MODE_FIELDS)
# Hook API diagnostics: 0/0/0 is unobserved, 0/1/0 is observed success.
# First failure freezes API 1 (SetWindowsHookExW) or 2 (UnhookWindowsHookEx),
# with a captured DWORD when known. API 1/2 rejects even when that DWORD is zero.


class WireConfig(C.Structure):
    _fields_ = [(key, C.c_uint32) for key in ('magic', 'version', 'bytes', 'machine',
        'workerPid', 'rootPid', 'rootTid', 'focusPid', 'focusTid', 'workerTid')] + [
        (key, C.c_uint64) for key in ('workerCreated', 'rootCreated', 'focusCreated',
        'focusThreadCreated', 'rootHwnd', 'focusHwnd', 'startedTick', 'deadlineTick', 'nonce0', 'nonce1')]


class WireMode(C.Structure):
    _fields_ = [(key, C.c_int32 if key in (*MODE_SIGNED, 'modeOpen', 'modeConversion') else C.c_uint32)
        for key in MODE_FIELDS]


class WireState(C.Structure):
    _fields_ = [('config', WireConfig)] + [(key, C.c_int32) for key in
        ('phase', 'activeCallbacks', 'callbackCount', 'rejectionCount', 'status', 'managerHresult', 'activeHresult')] + [
        (key, C.c_uint32) for key in ('preChecked', 'postChecked', 'callbackPid', 'callbackTid', 'profileType', 'languageId')] + [
        ('clsid', C.c_uint32 * 4), ('profile', C.c_uint32 * 4), ('reserved1', C.c_uint32),
        ('layout', C.c_uint64), ('profileLayout', C.c_uint64), ('ack', C.c_uint32), ('reserved2', C.c_uint32), ('mode', WireMode)]


def _reject(): raise ValueError('Native TSF numeric contract rejected')


def guid_words(value):
    if type(value) is not str or not re.fullmatch(r'\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}', value): _reject()
    raw = uuid.UUID(value).bytes_le
    return tuple(int.from_bytes(raw[i:i+4], 'little') for i in range(0,16,4))


def sha256_words(value):
    if type(value) is str and re.fullmatch('[0-9a-fA-F]{64}', value): value = bytes.fromhex(value)
    if type(value) is not bytes or len(value) != 32: _reject()
    return tuple(int.from_bytes(value[i:i+4], 'big') for i in range(0,32,4))


_U64 = frozenset(('rootCreated','rootHwnd','focusCreated','focusThreadCreated','focusHwnd',
    'startedTick','deadlineTick','nonce0','nonce1','workerCreated','finishedTick','layout','profileLayout'))
_SIGNED = frozenset(('managerHresult','activeHresult','nativeStatus',*MODE_SIGNED,'modeOpen','modeConversion'))
_FLAGS = ('preChecked','postChecked','workerPreChecked','workerPostChecked','hookInstalled',
    'dispatchReturned','hookRemoved','quiescent','mappingClosed','dllReleased','handlesClosed','targetCleanupAck','cleanupAck','win32ErrorKnown')


def _fields(value, fields):
    if type(value) is not dict or set(value) != set(fields): _reject()
    for key, number in value.items():
        if type(number) is not int: _reject()
        low, high = (-(2**31),2**31) if key in _SIGNED else (0,2**64 if key in _U64 else 2**32)
        if not low <= number < high: _reject()


def _request(value):
    _fields(value, REQUEST_FIELDS)
    if value['schemaVersion'] != VERSION or value['machine'] not in MACHINES: _reject()
    if any(value[key] == 0 for key in ('rootPid','rootTid','rootCreated','rootHwnd','focusPid','focusTid',
            'focusCreated','focusThreadCreated','focusHwnd')): _reject()
    if value['focusCreated'] < value['rootCreated'] or value['focusThreadCreated'] < value['focusCreated']: _reject()
    if value['rootPid'] == value['focusPid'] and value['rootCreated'] != value['focusCreated']: _reject()
    if not value['nonce0'] and not value['nonce1']: _reject()
    if not any(value[f'dllHash{i}'] for i in range(8)): _reject()
    if not 0 < value['deadlineTick'] - value['startedTick'] <= MAX_RUNTIME_MS: _reject()
    return value


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result: _reject()
        result[key] = value
    return result


def _decode(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES: _reject()
    try: return json.loads(raw.decode('ascii'), object_pairs_hook=_pairs, parse_constant=lambda unused: _reject())
    except (UnicodeError, json.JSONDecodeError, RecursionError): _reject()


def _encode(value):
    data = json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    if not 0 < len(data) <= MAX_BYTES: _reject()
    return data


def encode_request(value):
    return _encode(_request(value))


def decode_request(raw, *, now_tick):
    value = _request(_decode(raw))
    if type(now_tick) is not int or not value['startedTick'] <= now_tick < value['deadlineTick']: _reject()
    return value


def _response(value):
    _fields(value, RESPONSE_FIELDS)
    _request({key:value[key] for key in REQUEST_FIELDS})
    if value['status'] > 10 or any(value[key] not in (0,1) for key in _FLAGS): _reject()
    if value['win32ApiCode'] not in (0,1,2): _reject()
    if (not value['win32ErrorKnown'] or value['win32ApiCode']==0) and value['win32Error']!=0: _reject()
    _mode({key:value[key] for key in MODE_FIELDS})
    return value


def _mode(value):
    _fields(value, MODE_FIELDS)
    if (value['modeKnown'] not in (0,1) or not 0<=value['modeStatus']<=13
            or value['modeEnumerationCount']>64 or value['modeInstalledMask']>3
            or value['modeReferencesAcquired']>5 or value['modeReferencesReleased']>value['modeReferencesAcquired']): _reject()
    if value['modeKnown']:
        if (any(value[key]!=0 for key in MODE_SIGNED) or value['modeInstalledMask']!=3
                or not 2<=value['modeEnumerationCount']<=64
                or value['modeOpenType']!=3 or value['modeConversionType']!=3
                or value['modeOpen'] not in (0,1)
                or value['modeReferencesAcquired']!=5 or value['modeReferencesReleased']!=5): _reject()
    elif value['modeStatus']==0: _reject()
    return value


def mode_observation(response):
    return dict(schemaVersion=VERSION, sourceQualified=0, acceptanceEligible=0,
        **_mode({key:response[key] for key in MODE_FIELDS}),
        **{key:response[key] for key in MODE_OWNER_FIELDS})


def empty_mode():
    row={key:0 for key in MODE_FIELDS}
    row.update({key:UNKNOWN_HRESULT for key in MODE_SIGNED if key!='modeStatus'})
    row['modeStatus']=1
    return row


def require_current_mode(value):
    _fields(value, ('schemaVersion','sourceQualified','acceptanceEligible',*MODE_FIELDS,*MODE_OWNER_FIELDS))
    if value['schemaVersion']!=VERSION or value['sourceQualified'] or value['acceptanceEligible']: _reject()
    if (any(value[key]==0 for key in MODE_OWNER_FIELDS)
            or value['preChecked']!=1 or value['postChecked']!=1
            or value['callbackPid']!=value['focusPid'] or value['callbackTid']!=value['focusTid']
            or value['focusCreated']<value['rootCreated'] or value['focusThreadCreated']<value['focusCreated']
            or (value['rootPid']==value['focusPid'] and value['rootCreated']!=value['focusCreated'])): _reject()
    mode=_mode({key:value[key] for key in MODE_FIELDS})
    if mode['modeKnown']!=1: raise ValueError('Native TSF current mode is unknown; typed open/conversion observation failed')
    return bool(mode['modeOpen'] and mode['modeConversion']&1)


def encode_response(value): return _encode(_response(value))
def parse_response(raw): return _response(_decode(raw))


def require_success(value, request, *, worker_pid, worker_created, expected_clsid_words, expected_profile_words, now_tick):
    _request(request); _response(value)
    if any(value[key] != request[key] for key in REQUEST_FIELDS): _reject()
    if type(worker_pid) is not int or type(worker_created) is not int or worker_pid <= 0 or worker_created <= 0: _reject()
    if (value['workerPid'], value['workerCreated']) != (worker_pid,worker_created): _reject()
    if worker_pid in (request['rootPid'],request['focusPid']): _reject()
    if not value['workerTid'] or value['workerTid'] in (request['rootTid'],request['focusTid']): _reject()
    if type(now_tick) is not int or not request['startedTick'] <= value['finishedTick'] <= now_tick < request['deadlineTick']: _reject()
    if any(value[key] != 0 for key in ('status','nativeStatus','managerHresult','activeHresult','rejectionCount','activeCallbacks')): _reject()
    if value['win32ApiCode']!=0 or value['win32Error']!=0: _reject()
    if any(value[key] != 1 for key in (*_FLAGS,'nativeAck','callbackCount')) or value['nativePhase'] != 2: _reject()
    if (value['callbackPid'],value['callbackTid']) != (request['focusPid'],request['focusTid']): _reject()
    if value['profileType'] != 1 or value['languageId'] != 0x0412 or value['layout'] & 0xffff != 0x0412: _reject()
    for prefix, expected in (('clsid',expected_clsid_words),('profile',expected_profile_words)):
        if type(expected) not in (tuple,list) or len(expected) != 4: _reject()
        if any(type(word) is not int or not 0 <= word < 2**32 for word in expected): _reject()
        if not any(expected): _reject()
        if tuple(value[f'{prefix}{i}'] for i in range(4)) != tuple(expected): _reject()
    return value
