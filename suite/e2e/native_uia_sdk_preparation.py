"""Fixed private host-SDK preparation before Suite startup, never inside a gesture."""
from __future__ import annotations
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import struct
import sys
import tempfile

import ascii_message_preparation as shared
from native_compiler_tools import pin_native_tool

ROOT=Path(__file__).resolve().parent
SOURCES=('native_uia_sdk.cpp','native_uia_sdk_protocol.h')
EXPORTS={'OpenGeulUiSdkAbi','OpenGeulUiSdkCompare','OpenGeulUiSdkRuntime'}
ENVIRONMENT_KEYS=('SystemRoot','ProgramFiles','ProgramFiles(x86)','ProgramW6432',
    'PROCESSOR_ARCHITECTURE','PROCESSOR_ARCHITEW6432')
_CACHE=None
_ATTEMPTED=False
_TERMINAL=False
_LAST_NUMERIC=None

# BEGIN OPTIONAL HOST SDK COMPILE BOUNDARY V1
_LAST_COMPILE_BOUNDARY=None
_BOUNDARY_CAP = 8192
_BOUNDARY_COUNTERS = {'stageKind': (1, 2), 'queryCount': (0, 4096), 'droppedSamples': (0, 4096), 'natural': (0, 1), 'handlesClosed': (0, 1), 'forcedOwnedCleanup': (0, 1), 'cleanupErrorCount': (0, 2), 'rootWait': (0, 258), 'rootExit': (-(1 << 31), (1 << 32) - 1), 'jobQuerySucceeded': (0, 1), 'jobReturnLength': (0, (1 << 32) - 1), 'remainingCensusClass': (1, 2), 'remainingCensusCallCount': (0, 3), 'remainingIdentityComplete': (0, 1), 'remainingNaturalExitProved': (0, 0), 'remainingIdentityCap': (8, 8), 'remainingMemberCount': (0, 8), 'primaryCategory': (0, 8)}
_BOUNDARY_MEMBER_NUMBERS = {'classificationCode': (1, 2), 'handlePresent': (0, 1), 'handleClosed': (0, 1), 'membershipBeforeSucceeded': (0, 1), 'membershipBeforeInOwnedJob': (0, 1), 'membershipAfterSucceeded': (0, 1), 'membershipAfterInOwnedJob': (0, 1), 'waitResult': (0, 258), 'exitCode': (0, (1 << 32) - 1), 'reportedPinnedPathRole': (1, 3)}

class _boundary_BoundaryError(ValueError):

    def __init__(self):
        super().__init__(1)

def _boundary_need(value):
    if not value:
        raise _boundary_BoundaryError()

def _boundary_integer(value, low, high):
    return type(value) is int and low <= value <= high

def _boundary_unknown():
    value = dict(schemaVersion=1, diagnosticOnly=1, sourceReportedOnly=1, authority=0, acceptanceEligible=0, naturalExitQualified=0, historicalIdentityOnly=1, mappedImageByteIdentityKnown=0, observationAttempted=0, stageKnown=0, sampleKnown=0, jobCountsKnown=0, jobActive=0, jobTotal=0, jobTerminated=0, remainingKnown=0, invalidFieldCount=0, memberRows=[])
    for name in _BOUNDARY_COUNTERS:
        value[name + 'Known'] = value[name] = 0
    return value

def _boundary__member():
    value = dict(ordinal=0, sourceScopeKnown=0, creationTimeKnown=0, identityConsistent=0)
    for name in _BOUNDARY_MEMBER_NUMBERS:
        value[name + 'Known'] = value[name] = 0
    return value

def _boundary__consistent(row):
    fields = ('handlePresent', 'membershipBeforeSucceeded', 'membershipBeforeInOwnedJob', 'membershipAfterSucceeded', 'membershipAfterInOwnedJob')
    return int(row['sourceScopeKnown'] == row['creationTimeKnown'] == 1 and row['classificationCodeKnown'] == 1 and (row['classificationCode'] == 2) and all((row[name + 'Known'] == row[name] == 1 for name in fields)) and (row['waitResultKnown'] == row['exitCodeKnown'] == 1))

def _boundary_validate(value):
    template = _boundary_unknown()
    _boundary_need(type(value) is dict and value.keys() == template.keys())
    fixed = ('schemaVersion', 'diagnosticOnly', 'sourceReportedOnly', 'authority', 'acceptanceEligible', 'naturalExitQualified', 'historicalIdentityOnly', 'mappedImageByteIdentityKnown')
    _boundary_need(all((type(value[k]) is int and value[k] == template[k] for k in fixed)))
    for name in ('observationAttempted', 'stageKnown', 'sampleKnown', 'jobCountsKnown', 'remainingKnown'):
        _boundary_need(_boundary_integer(value[name], 0, 1))
    _boundary_need(_boundary_integer(value['invalidFieldCount'], 0, 256))
    for name, (low, high) in _BOUNDARY_COUNTERS.items():
        _boundary_need(_boundary_integer(value[name + 'Known'], 0, 1))
        _boundary_need(_boundary_integer(value[name], low, high) if value[name + 'Known'] else type(value[name]) is int and value[name] == 0)
    stage_fields = ('stageKind', 'queryCount', 'droppedSamples', 'natural', 'handlesClosed', 'forcedOwnedCleanup', 'cleanupErrorCount')
    if not value['stageKnown']:
        _boundary_need(not any((value[name + 'Known'] for name in stage_fields)) and value['sampleKnown'] == value['remainingKnown'] == 0)
    if not value['sampleKnown']:
        _boundary_need(not any((value[name + 'Known'] for name in ('rootWait', 'rootExit', 'jobQuerySucceeded', 'jobReturnLength'))) and value['jobCountsKnown'] == 0)
    if not value['remainingKnown']:
        _boundary_need(not any((value[name + 'Known'] for name in _BOUNDARY_COUNTERS if name.startswith('remaining'))))
    _boundary_need(not value['rootWaitKnown'] or value['rootWait'] in (0, 258))
    _boundary_need(not value['rootExitKnown'] or (value['rootWaitKnown'] == 1 and value['rootWait'] == 0))
    _boundary_need(all((_boundary_integer(value[name], 0, (1 << 32) - 1) for name in ('jobActive', 'jobTotal', 'jobTerminated'))))
    if value['jobCountsKnown']:
        _boundary_need(value['jobQuerySucceededKnown'] == value['jobQuerySucceeded'] == 1 and value['jobReturnLengthKnown'] == 1 and (value['jobReturnLength'] == 48) and (value['jobActive'] <= value['jobTotal']))
    else:
        _boundary_need(value['jobActive'] == value['jobTotal'] == value['jobTerminated'] == 0)
    if value['naturalKnown'] and value['natural']:
        _boundary_need(value['sampleKnown'] == value['rootWaitKnown'] == value['rootExitKnown'] == value['jobCountsKnown'] == 1 and value['rootWait'] == value['rootExit'] == value['jobActive'] == 0)
    rows = value['memberRows']
    _boundary_need(type(rows) is list and len(rows) <= 8)
    _boundary_need(len(rows) == value['remainingMemberCount'] if value['remainingMemberCountKnown'] else not rows)
    for ordinal, row in enumerate(rows, 1):
        template = _boundary__member()
        _boundary_need(type(row) is dict and row.keys() == template.keys() and (type(row['ordinal']) is int) and (row['ordinal'] == ordinal))
        for name in ('sourceScopeKnown', 'creationTimeKnown', 'identityConsistent'):
            _boundary_need(_boundary_integer(row[name], 0, 1))
        for name, (low, high) in _BOUNDARY_MEMBER_NUMBERS.items():
            _boundary_need(_boundary_integer(row[name + 'Known'], 0, 1))
            _boundary_need(_boundary_integer(row[name], low, high) if row[name + 'Known'] else type(row[name]) is int and row[name] == 0)
        _boundary_need(not row['waitResultKnown'] or row['waitResult'] in (0, 258))
        _boundary_need(row['identityConsistent'] == _boundary__consistent(row))
    if value['remainingIdentityCompleteKnown'] and value['remainingIdentityComplete']:
        _boundary_need(value['remainingCensusClassKnown'] == 1 and value['remainingCensusClass'] == 1 and (value['remainingMemberCountKnown'] == 1) and all((row['identityConsistent'] == row['handleClosedKnown'] == row['handleClosed'] == 1 for row in rows)))
    _boundary_need(len(json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')) <= _BOUNDARY_CAP)
    return {**value, 'memberRows': [dict(row) for row in rows]}

def _boundary_closed_cached(value):
    try:
        return _boundary_validate(value)
    except BaseException:
        return _boundary_unknown()

def _boundary_capture(receipt, primary, preparation_error_type):
    """Only fixed keys in already-retained built-in containers are inspected."""
    value = _boundary_unknown()
    value['observationAttempted'] = 1
    missing = object()

    def invalid():
        value['invalidFieldCount'] = min(256, value['invalidFieldCount'] + 1)

    def put(target, name, item, low=0, high=1, boolean=False):
        if item is missing:
            return
        if type(item) is bool if boolean else _boundary_integer(item, low, high):
            target[name + 'Known'] = 1
            target[name] = int(item)
        else:
            invalid()

    def primary_category():
        if primary is None:
            return 0
        if type(preparation_error_type) is type and type(primary) is preparation_error_type:
            return 3
        for code, kind in ((2, TimeoutError), (1, AssertionError), (4, OSError), (5, RuntimeError), (6, ValueError), (7, TypeError)):
            if isinstance(primary, kind):
                return code
        return 8
    try:
        value['primaryCategoryKnown'] = 1
        value['primaryCategory'] = primary_category()
        if type(receipt) is not dict:
            return _boundary_validate(value)
        stages = receipt.get('stages')
        if type(stages) is not list or not 0 < len(stages) <= 2:
            return _boundary_validate(value)
        row = stages[-1]
        if type(row) is not dict:
            invalid()
            return _boundary_validate(value)
        value['stageKnown'] = 1
        kind = row.get('stage')
        if type(kind) is str and kind in ('discover', 'compile'):
            value['stageKindKnown'] = 1
            value['stageKind'] = 1 if kind == 'discover' else 2
        else:
            invalid()
        for name in ('queryCount', 'droppedSamples'):
            put(value, name, row.get(name, missing), 0, 4096)
        for name, key in (('natural', 'natural'), ('handlesClosed', 'handlesClosed'), ('forcedOwnedCleanup', 'forcedOwnedJobCleanup')):
            put(value, name, row.get(key, missing), boolean=True)
        errors = row.get('cleanupErrors', missing)
        if errors is not missing:
            if type(errors) is list and len(errors) <= 2:
                put(value, 'cleanupErrorCount', len(errors), 0, 2)
            else:
                invalid()
        samples = row.get('samples')
        if type(samples) is list and 0 < len(samples) <= 64 and (type(samples[-1]) is dict):
            sample = samples[-1]
            value['sampleKnown'] = 1
            root = sample.get('root')
            if type(root) is dict:
                wait = root.get('waitResult', missing)
                if type(wait) is int and wait in (0, 258):
                    put(value, 'rootWait', wait, 0, 258)
                elif wait is not missing:
                    invalid()
                if value['rootWaitKnown'] and value['rootWait'] == 0:
                    put(value, 'rootExit', root.get('exitCode', missing), -(1 << 31), (1 << 32) - 1)
            put(value, 'jobQuerySucceeded', sample.get('querySucceeded', missing), boolean=True)
            put(value, 'jobReturnLength', sample.get('returnLength', missing), 0, (1 << 32) - 1)
            counts = [sample.get(name) for name in ('activeProcesses', 'totalProcesses', 'terminatedProcesses')]
            if value['jobQuerySucceededKnown'] == value['jobQuerySucceeded'] == 1 and value['jobReturnLengthKnown'] and (value['jobReturnLength'] == 48):
                if all((_boundary_integer(n, 0, (1 << 32) - 1) for n in counts)) and counts[0] <= counts[1]:
                    value.update(jobCountsKnown=1, jobActive=counts[0], jobTotal=counts[1], jobTerminated=counts[2])
                else:
                    invalid()
        if value['naturalKnown'] and value['natural']:
            if not (value['sampleKnown'] == value['rootWaitKnown'] == value['rootExitKnown'] == value['jobCountsKnown'] == 1 and value['rootWait'] == value['rootExit'] == value['jobActive'] == 0):
                value['naturalKnown'] = value['natural'] = 0
                invalid()
        diagnostic = row.get('remainingMemberDiagnostic')
        if type(diagnostic) is dict:
            value['remainingKnown'] = 1
            put(value, 'remainingIdentityCap', diagnostic.get('identityCap', missing), 8, 8)
            put(value, 'remainingIdentityComplete', diagnostic.get('identityEnumerationComplete', missing), boolean=True)
            proved = diagnostic.get('naturalExitProved', missing)
            if proved is False:
                put(value, 'remainingNaturalExitProved', 0, 0, 0)
            elif proved is not missing:
                invalid()
            census = diagnostic.get('census')
            if type(census) is dict:
                classification = census.get('classification')
                if type(classification) is str and classification in ('complete', 'failed'):
                    put(value, 'remainingCensusClass', 1 if classification == 'complete' else 2, 1, 2)
                calls = census.get('calls')
                if type(calls) is list and len(calls) <= 3:
                    put(value, 'remainingCensusCallCount', len(calls), 0, 3)
            members = diagnostic.get('members')
            if type(members) is list and len(members) <= 8:
                put(value, 'remainingMemberCount', len(members), 0, 8)
                command = receipt.get('command')
                compiler = receipt.get('compiler')
                command = command if type(command) is dict else {}
                compiler = compiler if type(compiler) is dict else {}
                before = compiler.get('before')
                before = before if type(before) is dict else {}
                roles = [command] + [before.get(name) for name in ('cl.exe', 'link.exe')]
                paths = [p.get('path') if type(p) is dict else None for p in roles]
                for ordinal, item in enumerate(members, 1):
                    member = _boundary__member()
                    member['ordinal'] = ordinal
                    value['memberRows'].append(member)
                    if type(item) is not dict:
                        invalid()
                        continue
                    scope = item.get('identityScope')
                    member['sourceScopeKnown'] = int(type(scope) is str and scope == 'newly-retained-diagnostic-samples-only')
                    classification = item.get('classification')
                    if type(classification) is str and classification in ('racy-or-unavailable', 'consistent-at-separate-diagnostic-samples'):
                        put(member, 'classificationCode', 1 if classification == 'racy-or-unavailable' else 2, 1, 2)
                    handle = item.get('handleValue')
                    if _boundary_integer(handle, 0, (1 << 64) - 1):
                        put(member, 'handlePresent', int(bool(handle)))
                    member['creationTimeKnown'] = int(_boundary_integer(item.get('creationTime'), 1, (1 << 64) - 1))
                    put(member, 'handleClosed', item.get('handleClosed', missing), boolean=True)
                    for prefix in ('membershipBefore', 'membershipAfter'):
                        membership = item.get(prefix)
                        if type(membership) is dict:
                            put(member, prefix + 'Succeeded', membership.get('apiSucceeded', missing), boolean=True)
                            put(member, prefix + 'InOwnedJob', membership.get('inOwnedJob', missing), boolean=True)
                    state = item.get('state')
                    if type(state) is dict:
                        waited = state.get('waitResult')
                        if type(waited) is int and waited in (0, 258):
                            put(member, 'waitResult', waited, 0, 258)
                        put(member, 'exitCode', state.get('exitCode', missing), 0, (1 << 32) - 1)
                    image = item.get('image')
                    if type(image) is str and 0 < len(image) <= 1024:
                        matches = [index for index, path in enumerate(paths, 1) if type(path) is str and 0 < len(path) <= 32768 and (PureWindowsPath(image) == PureWindowsPath(path))]
                        if len(matches) == 1:
                            put(member, 'reportedPinnedPathRole', matches[0], 1, 3)
                    member['identityConsistent'] = _boundary__consistent(member)
            elif members is not None:
                invalid()
            if value['remainingIdentityCompleteKnown'] and value['remainingIdentityComplete']:
                if not (value['remainingCensusClassKnown'] == 1 and value['remainingCensusClass'] == 1 and (value['remainingMemberCountKnown'] == 1) and all((r['identityConsistent'] == r['handleClosedKnown'] == r['handleClosed'] == 1 for r in value['memberRows']))):
                    value['remainingIdentityCompleteKnown'] = value['remainingIdentityComplete'] = 0
                    invalid()
        return _boundary_validate(value)
    except BaseException:
        return _boundary_unknown()

def _cache_compile_boundary(receipt,primary):
    global _LAST_COMPILE_BOUNDARY
    try:_LAST_COMPILE_BOUNDARY=_boundary_capture(receipt,primary,PreparationError)
    except BaseException:_LAST_COMPILE_BOUNDARY=None

def closed_cached_compile_boundary():
    return _boundary_closed_cached(_LAST_COMPILE_BOUNDARY)
# END OPTIONAL HOST SDK COMPILE BOUNDARY V1

# BEGIN OPTIONAL HOST SDK COMPILE TAIL V1
_BOUNDARY_TAIL = None


def _boundary_tail(receipt, boundary):
    """Classify one historical image path, never the identity of the last active member."""
    if not (boundary['stageKind'] == 2 and boundary['rootExitKnown'] == 1
            and boundary['rootExit'] == 0 and boundary['jobCountsKnown'] == 1
            and boundary['jobActive'] > 0 and boundary['forcedOwnedCleanup'] == 1
            and boundary['remainingIdentityComplete'] == 1 and len(boundary['memberRows']) == 1):
        return None
    member = boundary['memberRows'][0]
    if not (member['identityConsistent'] and member['handleClosed']
            and member['waitResult'] == 258 and member['exitCode'] == 259):
        return None
    row = receipt['stages'][-1]
    diagnostic = row['remainingMemberDiagnostic']
    trigger = diagnostic['triggerSample']
    _boundary_need(type(trigger) is dict and type(trigger['root']) is dict)
    _boundary_need(trigger['querySucceeded'] is True and _boundary_integer(trigger['returnLength'], 48, 48))
    _boundary_need(all(_boundary_integer(trigger['root'][k], 0, 0) for k in ('waitResult', 'exitCode')))
    _boundary_need(_boundary_integer(trigger['activeProcesses'], 1, 1))
    _boundary_need(_boundary_integer(trigger['totalProcesses'], 1, boundary['jobTotal']))
    start, end = trigger['observedAt'], row['samples'][-1]['observedAt']
    _boundary_need(type(start) is float and type(end) is float and 0 <= start <= end and end - start <= 27)

    def path(value):
        _boundary_need(type(value) is str and 0 < len(value) <= 1024)
        p = PureWindowsPath(value)
        _boundary_need(len(p.drive) == 2 and p.is_absolute() and '..' not in p.parts and str(p) == value)
        return p

    _boundary_need(type(receipt['command']) is dict and type(receipt['compiler']) is dict)
    tools = receipt['compiler']['before']
    _boundary_need(type(tools) is dict and all(type(tools[k]) is dict for k in ('cl.exe', 'link.exe')))
    cl, link = (path(tools[name]['path']) for name in ('cl.exe', 'link.exe'))
    cmd = path(receipt['command']['path'])
    _boundary_need(cl == link.with_name('cl.exe') and link.name.lower() == 'link.exe')
    _boundary_need(cmd.name.lower() == 'cmd.exe' and cmd.parent.name.lower() == 'system32')
    name = diagnostic['members'][0]['image']
    _boundary_need(type(name) is str and 0 < len(name) <= 1024)
    image = PureWindowsPath(name)
    # These siblings are NOT pinned or trusted. Only a lexical match is reported.
    roles = {cl.with_name('vctip.exe'): 1, cl.with_name('mspdbsrv.exe'): 2, cmd.with_name('conhost.exe'): 3}
    code = roles.get(image, 0) if str(image) == name else 0
    return code, boundary['jobActive'], int((end - start) * 1000)


def _boundary_cache_tail(receipt):
    global _BOUNDARY_TAIL
    try:
        _BOUNDARY_TAIL = _boundary_tail(receipt, _LAST_COMPILE_BOUNDARY)
    except BaseException:
        _BOUNDARY_TAIL = None


def _boundary_closed_tail():
    value = dict(schemaVersion=1, diagnosticOnly=1, authority=0, acceptanceEligible=0,
                 sampleKnown=0, reportedPathCode=0, firstActive=0, lastActive=0, elapsedMs=0)
    row = _BOUNDARY_TAIL
    if (type(row) is tuple and len(row) == 3 and _boundary_integer(row[0], 0, 3)
            and _boundary_integer(row[1], 1, (1 << 32) - 1) and _boundary_integer(row[2], 0, 27000)):
        value.update(sampleKnown=1, reportedPathCode=row[0], firstActive=1, lastActive=row[1], elapsedMs=row[2])
    return value


def closed_cached_compile_tail():
    return _boundary_closed_tail()
# END OPTIONAL HOST SDK COMPILE TAIL V1


def _numeric():
    return dict(schemaVersion=1,diagnosticOnly=1,authority=0,acceptanceEligible=0,cacheValid=0,
        attempted=0,fixtureMode=0,statusCode=0,phaseCode=0,knownMask=0,hostMachine=0,targetMachine=0,
        exitCode=0,errno=0,winerror=0,cleanupFailed=0,loaded=0,compilerKnown=0,compilerOverflow=0,
        sourceRows=[],dllRow=[],compilerRows=[])


def _closed_numeric(value):
    unknown=_numeric()
    try:
        need(type(value)is dict and value.keys()==unknown.keys(),7)
        need(all(type(value[k])is int for k,v in unknown.items()if type(v)is int),7)
        need((value['schemaVersion'],value['diagnosticOnly'],value['authority'],value['acceptanceEligible'])==(1,1,0,0),7)
        bits=('cacheValid','attempted','fixtureMode','cleanupFailed','loaded','compilerKnown','compilerOverflow')
        need(all(value[k]in(0,1)for k in bits)and 0<=value['knownMask']<=255
            and 0<=value['statusCode']<=2 and 0<=value['phaseCode']<=12,7)
        for key,mask in (('hostMachine',1),('targetMachine',2)):
            need(value[key]in(0x8664,0xaa64)if value['knownMask']&mask else value[key]==0,7)
        for key,mask in (('exitCode',4),('errno',8),('winerror',16),('cleanupFailed',128)):
            need((-(1<<31)<=value[key]<1<<32)if value['knownMask']&mask else value[key]==0,7)
        rows=value['sourceRows'];dll=value['dllRow'];codes=value['compilerRows']
        need(type(rows)is list and len(rows)<=4 and type(dll)is list and len(dll)in(0,9)
            and type(codes)is list and len(codes)<=20,7)
        need(all(type(row)is list and len(row)==10 and type(row[0])is int and 1<=row[0]<=4
            and all(type(n)is int and 0<=n<1<<32 for n in row)and 0<row[1]<=8*1024*1024 for row in rows),7)
        need([row[0]for row in rows]==sorted({row[0]for row in rows})and bool(value['knownMask']&64)==(len(rows)==4),7)
        need(all(type(n)is int and 0<=n<1<<32 for n in dll)and bool(value['knownMask']&32)==bool(dll),7)
        if dll:need(0<dll[0]<=8*1024*1024,7)
        need(all(type(row)is list and len(row)==5 and all(type(n)is int for n in row)
            and row[0]in(1,2)and 1000<=row[1]<=99999 and 0<=row[2]<=3
            and 0<=row[3]<1<<31 and 0<=row[4]<1<<31
            and (row[2]!=0 or row[3]==row[4]==0)for row in codes),7)
        if not value['attempted']:need(value==unknown,7)
        if value['statusCode']==1:need(value['attempted']==value['loaded']==1 and value['knownMask']&99==99,7)
        raw=json.dumps(value,ensure_ascii=True,allow_nan=False,separators=(',',':'));need(len(raw)<4096,7)
        return json.loads(raw)
    except BaseException:return unknown


def closed_cached_packet():
    """Only cached numeric data; no filesystem/provider call and no authority."""
    return _closed_numeric(_LAST_NUMERIC)


def _phase(numeric,code):
    if numeric is not None:numeric['phaseCode']=code


def _hash_row(value):
    if not(type(value)is dict and type(value.get('bytes'))is int and 0<value['bytes']<=8*1024*1024
        and type(value.get('sha256'))is str and re.fullmatch('[0-9a-f]{64}',value['sha256'])):return []
    return [value['bytes']]+[int(value['sha256'][i:i+8],16)for i in range(0,64,8)]


def _compiler_prefix(folder,check):
    rows=[];remaining=65536;complete=True;overflow=0
    names=('native_uia_sdk.cpp','native_uia_sdk_protocol.h','native_uia_sdk_fixture.cpp')
    for name in ('compiler.stdout','compiler.stderr'):
        try:
            check();path=folder/name
            if not path.is_file()or path.is_symlink():complete=False;continue
            with path.open('rb')as stream:raw=stream.read(remaining+1)
            check()
            if len(raw)>remaining:raw=raw[:remaining];overflow=1;complete=False
            remaining-=len(raw)
            for index,line in enumerate(raw.decode('utf-8',errors='replace').splitlines()):
                if index>=1024:overflow=1;complete=False;break
                if len(line)>4096:overflow=1;complete=False;continue
                match=re.search(r'(?:fatal error|error|warning)\s+(C|LNK)([0-9]{4,5})\s*:',line)
                if match is None:continue
                if len(rows)==20:overflow=1;complete=False;break
                role=line_no=column=0
                location=re.fullmatch(r'(.+)\(([0-9]{1,10})(?:,([0-9]{1,10}))?\)\s*:',line[:match.start()].strip())
                if location:
                    source=location[1].strip('"');line_value=int(location[2]);column_value=int(location[3]or 0)
                    for code,filename in enumerate(names,1):
                        if (source==filename or PureWindowsPath(source)==PureWindowsPath(str(folder/filename)))and line_value<1<<31 and column_value<1<<31:
                            role,line_no,column=code,line_value,column_value;break
                rows.append([1 if match[1]=='C'else 2,int(match[2]),role,line_no,column])
        except BaseException:complete=False;break
    return rows,int(complete),overflow


def _capture_numeric(numeric,receipt,folder,check):
    if numeric is None:return
    try:
        python=receipt.get('hostPython',{});binary=receipt.get('binary',{})
        if python.get('machine')in(0x8664,0xaa64):numeric.update(hostMachine=python['machine'],knownMask=numeric['knownMask']|1)
        if binary.get('machine')in(0x8664,0xaa64):numeric.update(targetMachine=binary['machine'],knownMask=numeric['knownMask']|2)
        combined=dict(receipt.get('sourcePins',{}),**receipt.get('supportPins',{}));numeric['sourceRows']=[]
        for code,name in enumerate((*SOURCES,'native_uia_sdk.py','native_uia_sdk_preparation.py'),1):
            row=_hash_row(combined.get(name))
            if row:numeric['sourceRows'].append([code]+row)
        if len(numeric['sourceRows'])==4:numeric['knownMask']|=64
        row=_hash_row(binary)
        if row:numeric.update(dllRow=row,knownMask=numeric['knownMask']|32)
        stages=receipt.get('stages',[])
        if stages:
            samples=stages[-1].get('samples',[])
            exit_code=samples[-1].get('root',{}).get('exitCode')if samples else None
            if type(exit_code)is int and -(1<<31)<=exit_code<1<<32:numeric.update(exitCode=exit_code,knownMask=numeric['knownMask']|4)
        rows,known,overflow=_compiler_prefix(folder,check)
        numeric.update(compilerRows=rows,compilerKnown=known,compilerOverflow=overflow)
    except BaseException:pass  # Optional numeric observation never replaces the primary.


def _error_numeric(numeric,error):
    numeric['statusCode']=2
    for key,mask in (('errno',8),('winerror',16),('sdkCleanupFailed',128)):
        try:number=getattr(error,key,None)
        except BaseException:continue
        if type(number)is int and 0<=number<1<<31:
            numeric['cleanupFailed'if key=='sdkCleanupFailed'else key]=number;numeric['knownMask']|=mask


class PreparationError(AssertionError):
    def __init__(self,code):self.code=int(code);super().__init__(self.code)


def need(condition,code=1):
    if not condition:raise PreparationError(code)


def pin(path,*,check=None):
    check=check or (lambda:None);check()
    result=shared._pin(shared._absolute(Path(path)));check();return result


def pe(path,*,dll,check=None):
    check=check or (lambda:None);check()
    path=shared._absolute(Path(path));proof=pin(path,check=check);raw=path.read_bytes();check()
    need(len(raw)>=256 and raw[:2]==b'MZ',2)
    offset=struct.unpack_from('<I',raw,60)[0]
    need(64<=offset<=1024*1024 and offset+264<=len(raw) and raw[offset:offset+4]==b'PE\0\0',2)
    machine,sections,_,_,_,optional_size,flags=struct.unpack_from('<HHIIIHH',raw,offset+4)
    need(machine in(0x8664,0xaa64)and 1<=sections<=96 and flags&2 and bool(flags&0x2000)is dll,2)
    need(112<=optional_size<=4096 and offset+24+optional_size+sections*40<=len(raw)
        and struct.unpack_from('<H',raw,offset+24)[0]==0x20b,2)
    need(pin(path,check=check)==proof,2)
    return dict(path=str(path),**proof,machine=machine)


def host_python(path=None,*,pointer_bytes=None,check=None):
    pointer=C.sizeof(C.c_void_p)if pointer_bytes is None else pointer_bytes
    need(type(pointer)is int and pointer==8,2)
    result=pe(Path(sys.executable if path is None else path),dll=False,check=check)
    return dict(result,architecture='x64'if result['machine']==0x8664 else'arm64',pointerBytes=pointer)


def exported_names(path,*,check=None):
    """Closed PE export names, with no forwarders or alternate entry points."""
    check=check or (lambda:None);check()
    proof=pe(path,dll=True,check=check);raw=Path(path).read_bytes();check();base=struct.unpack_from('<I',raw,60)[0]
    sections=struct.unpack_from('<H',raw,base+6)[0];optional=struct.unpack_from('<H',raw,base+20)[0]
    need(optional>=120 and struct.unpack_from('<I',raw,base+24+108)[0]>=1,2)
    start,size=struct.unpack_from('<II',raw,base+24+112);need(start and 40<=size<=65536,2)
    def offset(rva,length):
        hits=[]
        for index in range(sections):
            record=base+24+optional+40*index
            virtual,address,length_raw,pointer=struct.unpack_from('<IIII',raw,record+8)
            if address<=rva and rva+length<=address+length_raw:
                physical=pointer+rva-address
                need(physical+length<=len(raw),2);hits.append(physical)
        need(len(hits)==1,2);return hits[0]
    directory=offset(start,40)
    functions,names,addresses,name_table,ordinals=struct.unpack_from('<IIIII',raw,directory+20)
    need(functions==names==3,2);result=set()
    for index in range(names):
        rva=struct.unpack_from('<I',raw,offset(name_table+4*index,4))[0]
        position=offset(rva,1);end=raw.find(b'\0',position,position+65)
        need(end>position,2);name=raw[position:end].decode('ascii');need(name not in result,2);result.add(name)
        ordinal=struct.unpack_from('<H',raw,offset(ordinals+2*index,2))[0];need(ordinal<functions,2)
        target=struct.unpack_from('<I',raw,offset(addresses+4*ordinal,4))[0]
        need(not start<=target<start+size,2);offset(target,1)
    need(result==EXPORTS and pe(path,dll=True,check=check)==proof,2);return result


def fixed_command(original,derived):
    need(type(original)is str and 0<len(original)<=4096,3)
    actual,expected=PureWindowsPath(original),PureWindowsPath(derived)
    need(actual.is_absolute()and not actual.drive.startswith('\\\\')and actual==expected,3)
    return original


def finite_environment(original,windows,temporary):
    # Do not enumerate/copy the inherited mapping; credentials never reach tools.
    value={}
    for key in ENVIRONMENT_KEYS:
        item=original.get(key)
        if item is not None:
            need(type(item)is str and 0<len(item)<=32768 and '\0'not in item,3);value[key]=item
    from ntpath import join,splitdrive
    value.update(SystemRoot=str(windows),COMSPEC=join(str(windows),'System32','cmd.exe'),
        SystemDrive=splitdrive(str(windows))[0],PATH=join(str(windows),'System32')+';'+str(windows),
        TEMP=str(temporary),TMP=str(temporary),VSCMD_SKIP_SENDTELEMETRY='1')
    return value


class PrivateRuntime(shared._Runtime):
    def __init__(self,environment):
        super().__init__();self.environment=environment;self.command=environment['COMSPEC']
    def start(self,argv,folder):
        need(type(argv)is list and argv and argv[0]==self.command,3)
        return self.native.OwnedOfficeProcess(argv,folder,environment=self.environment)


def _arm_llvm_tools():
    # No PATH, alternate installation, bundled x64 tools or per-attempt fallback.
    root=os.environ.get('ProgramFiles')
    native=os.environ.get('ProgramW6432',root)
    need(type(root)is str and re.fullmatch(r'[a-z]:\\Program Files',root,re.I|re.ASCII)
        and type(native)is str and native.casefold()==root.casefold(),4)
    folder=shared._absolute(Path(root)/'LLVM/bin')
    return [folder/'clang-cl.exe',folder/'lld-link.exe']


def _arm_llvm_pins(python,check):
    need(python['machine']==0xaa64 and python==host_python(check=check),4)
    shared.native_arch.validate_native_architecture(shared.native_arch.observe_native_architecture(),'arm64')
    check()
    tools=_arm_llvm_tools();pins={}
    for tool in tools:
        facts={}
        pin_row=pin_native_tool(tool,'arm64',check=check,facts=facts,compiler_mode='clang-lld')
        # The generic LLVM path and FD observations are stable separately.
        # Require their join too, just as for the original MSVC pair.
        path,fd=facts['pathBefore'],facts['fdBefore']
        need(path==facts['pathAfter'] and fd==facts['fdAfter'] and path['st_size']==pin_row['bytes']
            and all(path[k]==fd[k] for k in ('st_dev','st_ino','st_size')),4)
        pins[tool.name]=dict(pin=pin_row,stat=facts)
    check()
    return tools,pins


def compile_recipe(architecture,toolset,sdk_version,*,fixture=False):
    need(architecture in('x64','arm64')and type(fixture)is bool,4)
    need(type(toolset)is str and re.fullmatch(r'\d{2}\.\d{2}\.\d{4,6}',toolset),4)
    need(type(sdk_version)is str and re.fullmatch(r'\d{1,3}(?:\.\d{1,6}){3}',sdk_version),4)
    flags='/nologo /c /O2 /MT /EHsc /std:c++17 /W4 /WX /utf-8 /guard:cf'
    if architecture=='arm64':flags='--no-default-config --target=aarch64-pc-windows-msvc '+flags
    text='@echo off\nset "VSCMD_SKIP_SENDTELEMETRY=1"\ncall "%~1" '+architecture+' '+sdk_version+' -vcvars_ver='+toolset+' >nul 2>&1\nif errorlevel 1 exit /b 1\n'
    text+='"%~2" '+flags+' native_uia_sdk.cpp /Fonative_uia_sdk.obj >compiler.stdout 2>compiler.stderr\nif errorlevel 1 exit /b 1\n'
    objects='native_uia_sdk.obj'
    if fixture:
        text+='"%~2" '+flags+' native_uia_sdk_fixture.cpp /Fonative_uia_sdk_fixture.obj >>compiler.stdout 2>>compiler.stderr\nif errorlevel 1 exit /b 1\n'
        objects+=' native_uia_sdk_fixture.obj'
    name='native-uia-sdk-fixture.exe'if fixture else'native-uia-sdk.dll'
    mode='/SUBSYSTEM:CONSOLE'if fixture else'/DLL'
    if architecture=='arm64':mode+=' /WX'
    text+='"%~3" /NOLOGO '+mode+' /MACHINE:'+('X64'if architecture=='x64'else'ARM64')+' /guard:cf /DYNAMICBASE /NXCOMPAT /OUT:'+name+' '+objects+' OleAut32.lib kernel32.lib >>compiler.stdout 2>>compiler.stderr\nif errorlevel 1 exit /b 1\n'
    if fixture:text+=name+' >fixture.stdout 2>fixture.stderr\n'
    return text+'exit /b %errorlevel%\n'


def _support(*,check=None):
    worker=ROOT.parent/'worker'
    return {name:pin(path,check=check)for name,path in (
        ('native_uia_sdk.py',ROOT/'native_uia_sdk.py'),
        ('native_uia_sdk_preparation.py',ROOT/'native_uia_sdk_preparation.py'),
        ('ascii_message_preparation.py',ROOT/'ascii_message_preparation.py'),
        ('native_compiler_tools.py',ROOT/'native_compiler_tools.py'),
        ('native_suite_architecture.py',ROOT/'native_suite_architecture.py'),
        ('native_windows.py',worker/'native_windows.py'))}


def _sdk(architecture,budget):
    import winreg
    root=None
    for view in(winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
        budget.now()
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\Microsoft\Windows Kits\Installed Roots',0,winreg.KEY_READ|view)as key:
                value,kind=winreg.QueryValueEx(key,'KitsRoot10')
            need(kind in(winreg.REG_SZ,winreg.REG_EXPAND_SZ)and type(value)is str,4)
            root=shared._absolute(Path(value));break
        except FileNotFoundError:continue
    need(root is not None,4)
    versions=[]
    for index,item in enumerate((root/'Include').iterdir()):
        budget.now();need(index<128,4)
        if item.is_dir()and re.fullmatch(r'\d{1,3}(?:\.\d{1,6}){3}',item.name):versions.append(item.name)
    need(versions,4);version=max(versions,key=lambda s:tuple(map(int,s.split('.'))))
    paths={name:root/'Include'/version/'um'/name for name in('UIAutomation.h','UIAutomationClient.h','OleAuto.h','OAIdl.h')}
    paths.update({name:root/'Lib'/version/'um'/architecture/name for name in('OleAut32.lib','kernel32.lib')})
    pins={}
    for name,path in paths.items():budget.now();pins[name]=dict(path=str(path),**pin(path,check=budget.now))
    return dict(root=str(root),version=version,files=pins)


def _prepare(output_folder,python_executable,fixture,*,budget=None,numeric=None):
    need(os.name=='nt',1);budget=shared._Budget()if budget is None else budget
    need(budget.deadline==budget.started+30 and budget.work_deadline==budget.deadline-3,1)
    budget.now();folder=shared._absolute(Path(output_folder));folder.mkdir(parents=True,exist_ok=False);budget.now()
    checked_pin=lambda path:pin(path,check=budget.now)
    _phase(numeric,1);python=host_python(python_executable,check=budget.now);architecture=python['architecture']
    _phase(numeric,2);support=_support(check=budget.now)
    windows=shared._absolute(Path(os.environ.get('SystemRoot',r'C:\Windows')))
    temporary=folder/'temporary';temporary.mkdir();environment=finite_environment(os.environ,windows,temporary)
    # shared Job runner reads only COMSPEC from the parent; admit that same fixed path before it records/launches it.
    environment['COMSPEC']=fixed_command(os.environ.get('COMSPEC',r'C:\Windows\System32\cmd.exe'),environment['COMSPEC'])
    _phase(numeric,3);command=pe(Path(environment['COMSPEC']),dll=False,check=budget.now)
    runtime=PrivateRuntime(environment);source_pins={}
    originals={name:ROOT/name for name in SOURCES}
    if fixture:originals['native_uia_sdk_fixture.cpp']=ROOT.parent/'tests/native_uia_sdk_fixture.cpp'
    receipt=dict(schemaVersion=1,kind='host-uia-sdk-preparation',startedAt=budget.started,
        deadline=budget.deadline,workDeadline=budget.work_deadline,stages=[],success=False,
        hostPython=python,supportPins=support,sourcePins=source_pins,command=command,fixtureMode=fixture)
    primary=None
    try:
        _phase(numeric,4)
        for name,path in originals.items():
            budget.now();source_pins[name]=checked_pin(path);(folder/name).write_bytes(path.read_bytes());need(checked_pin(folder/name)==source_pins[name],4)
        vswhere=shared._absolute(Path(os.environ.get('ProgramFiles(x86)',r'C:\Program Files (x86)'))/'Microsoft Visual Studio/Installer/vswhere.exe')
        receipt['vswhere']=dict(path=str(vswhere),**checked_pin(vswhere))
        component='Microsoft.VisualStudio.Component.VC.Tools.x86.x64'if architecture=='x64'else'Microsoft.VisualStudio.Component.VC.Tools.ARM64'
        script=folder/'discover.cmd';script.write_text('@echo off\n"%~1" -utf8 -latest -products * -requires '+component+' -property installationPath >selection.txt\nexit /b %errorlevel%\n',encoding='ascii')
        _phase(numeric,5);shared._run_stage(runtime,folder,'discover',script,budget,receipt,[vswhere])
        found=shared._selection_read(folder/'selection.txt',4096,budget.now).decode('utf-8-sig').strip();need(found and '\n'not in found and '\r'not in found,4)
        _phase(numeric,6);selection,tools=shared._msvc_selection(found,architecture,budget.now)
        _phase(numeric,7);sdk=_sdk(architecture,budget)
        compiler=dict(selection=selection,before={},after={},statBefore={},statAfter={});receipt.update(compiler=compiler,sdk=sdk)
        for tool in tools:
            facts={};compiler['before'][tool.name]=pin_native_tool(tool,architecture,check=budget.now,facts=facts,compiler_mode='msvc');compiler['statBefore'][tool.name]=facts
        selected=tools
        if architecture=='arm64':
            selected,compiler['llvmBefore']=_arm_llvm_pins(python,budget.now)
        compile_script=folder/'compile.cmd';compile_script.write_text(compile_recipe(architecture,selection['toolsetVersion'],sdk['version'],fixture=fixture),encoding='ascii')
        _phase(numeric,8);shared._run_stage(runtime,folder,'compile',compile_script,budget,receipt,[Path(selection['vcvars']['path']),*selected])
        _phase(numeric,9)
        if architecture=='arm64':
            _,compiler['llvmAfter']=_arm_llvm_pins(python,budget.now)
            need(compiler['llvmBefore']==compiler['llvmAfter'],4)
            need(receipt['stages'][1]['command']==[command['path'],'/d','/c','compile.cmd',
                selection['vcvars']['path'],*map(str,selected)],4)
        for tool in tools:
            facts={};compiler['after'][tool.name]=pin_native_tool(tool,architecture,check=budget.now,facts=facts,compiler_mode='msvc');compiler['statAfter'][tool.name]=facts
        need(compiler['before']==compiler['after']and compiler['statBefore']==compiler['statAfter'],4)
        for name,path in originals.items():budget.now();need(checked_pin(path)==checked_pin(folder/name)==source_pins[name],4)
        need(_support(check=budget.now)==support and host_python(python_executable,check=budget.now)==python,4)
        binary=pe(folder/('native-uia-sdk-fixture.exe'if fixture else'native-uia-sdk.dll'),dll=not fixture,check=budget.now);need(binary['machine']==python['machine'],4)
        if not fixture:exported_names(Path(binary['path']),check=budget.now)
        receipt['binary']=binary
        if fixture:
            raw=(folder/'fixture.stdout').read_bytes();need(0<len(raw)<=4096,4);result=json.loads(raw.decode('ascii'))
            need(type(result)is dict and set(result)=={'schemaVersion','checks','failures'}and all(type(v)is int for v in result.values())
                and result['schemaVersion']==1 and 0<result['checks']<100000 and result['failures']==0,4)
            receipt['fixture']=result
        receipt.update(success=True,finishedAt=budget.now())
    except BaseException as error:
        primary=error
        receipt['failureCode']=1
        raise
    finally:
        # BEGIN OPTIONAL HOST SDK COMPILE BOUNDARY CAPTURE V1
        _cache_compile_boundary(receipt,primary)
        # END OPTIONAL HOST SDK COMPILE BOUNDARY CAPTURE V1
        _boundary_cache_tail(receipt)
        _capture_numeric(numeric,receipt,folder,lambda:budget.now(cleanup=primary is not None))
        try:
            budget.now(cleanup=primary is not None);shared._write_json(folder/'preparation.json',receipt)
            budget.now(cleanup=primary is not None)
        except BaseException:
            if primary is None:raise
    descriptor=dict(schemaVersion=1,kind='host-uia-sdk-fixture'if fixture else'host-uia-sdk',
        hostPython=python,sourcePins=source_pins,supportPins=support,binary=binary,
        preparationReceipt=dict(path=str(folder/'preparation.json'),**checked_pin(folder/'preparation.json')))
    if fixture:descriptor['fixture']=receipt['fixture']
    return descriptor


def prepare_backend(output_folder,*,python_executable=None,budget=None,numeric=None):return _prepare(output_folder,python_executable,False,budget=budget,numeric=numeric)
def prepare_fixture(output_folder,*,python_executable=None):
    numeric=_numeric();numeric.update(cacheValid=1,attempted=1,fixtureMode=1)
    try:return _prepare(output_folder,python_executable,True,numeric=numeric)
    except BaseException as primary:
        _error_numeric(numeric,primary);packet=_closed_numeric(numeric)
        try:primary.sdkPreparationNumeric=packet
        except BaseException:pass
        try:print(json.dumps(packet,ensure_ascii=True,allow_nan=False,separators=(',',':')),flush=True)
        except BaseException:pass
        raise


def require_prepared(descriptor,*,python_executable=None,check=None,preparation_deadline=None):
    check=check or (lambda:None);check()
    checked_pin=lambda path:pin(path,check=check)
    need(type(descriptor)is dict and set(descriptor)=={'schemaVersion','kind','hostPython','sourcePins','supportPins','binary','preparationReceipt'},6)
    need(type(descriptor['schemaVersion'])is int and descriptor['schemaVersion']==1 and descriptor['kind']=='host-uia-sdk',6)
    python=host_python(python_executable,check=check);need(descriptor['hostPython']==python,6)
    library=Path(descriptor['binary']['path']);need(library.name=='native-uia-sdk.dll',6)
    need(pe(library,dll=True,check=check)==descriptor['binary']and descriptor['binary']['machine']==python['machine'],6)
    exported_names(library,check=check)
    need(set(descriptor['sourcePins'])==set(SOURCES)and descriptor['supportPins']==_support(check=check),6)
    for name in SOURCES:need(checked_pin(ROOT/name)==checked_pin(library.parent/name)==descriptor['sourcePins'][name],6)
    receipt_path=Path(descriptor['preparationReceipt']['path']);need(receipt_path.parent==library.parent and receipt_path.name=='preparation.json',6)
    need(dict(path=str(receipt_path),**checked_pin(receipt_path))==descriptor['preparationReceipt'],6)
    def closed(pairs):
        value={}
        for key,item in pairs:need(key not in value,6);value[key]=item
        return value
    check();raw=receipt_path.read_bytes();check();need(len(raw)<=1024*1024,6);receipt=json.loads(raw.decode('utf-8'),object_pairs_hook=closed)
    need(receipt['success']is True and receipt['kind']=='host-uia-sdk-preparation'and receipt['fixtureMode']is False
        and receipt['hostPython']==python and receipt['binary']==descriptor['binary']
        and receipt['sourcePins']==descriptor['sourcePins']and receipt['supportPins']==descriptor['supportPins'],6)
    need(all(type(receipt[k])in(int,float)and math.isfinite(receipt[k])for k in ('startedAt','deadline','workDeadline','finishedAt'))
        and receipt['deadline']==receipt['startedAt']+30 and receipt['workDeadline']==receipt['deadline']-3
        and receipt['startedAt']<=receipt['finishedAt']<receipt['workDeadline'],6)
    need(len(receipt['stages'])==2 and all(r.get('natural')is True and r.get('handlesClosed')is True and not r.get('cleanupErrors')for r in receipt['stages']),6)
    need(receipt['compiler']['before']==receipt['compiler']['after']and receipt['compiler']['statBefore']==receipt['compiler']['statAfter'],6)
    if preparation_deadline is not None:need(receipt['deadline']==preparation_deadline,6)
    shared._validate_msvc_stat_facts(dict(before=receipt['compiler']['statBefore'],after=receipt['compiler']['statAfter']),receipt['compiler']['before'])
    selection,tools=shared._msvc_selection(receipt['compiler']['selection']['installationRoot'],python['architecture'],check)
    need(selection==receipt['compiler']['selection'],6)
    if python['architecture']=='arm64':
        selected,pins=_arm_llvm_pins(python,check)
        need(pins==receipt['compiler']['llvmBefore']==receipt['compiler']['llvmAfter'],6)
        need(receipt['stages'][1]['command']==[receipt['command']['path'],'/d','/c','compile.cmd',
            selection['vcvars']['path'],*map(str,selected)],6)
    for tool in tools:need(pin_native_tool(tool,python['architecture'],check=check,compiler_mode='msvc')==receipt['compiler']['before'][tool.name],6)
    check()
    need((library.parent/'compile.cmd').read_text(encoding='ascii')==compile_recipe(python['architecture'],selection['toolsetVersion'],receipt['sdk']['version']),6)
    check()
    for item in receipt['sdk']['files'].values():need(dict(path=item['path'],**checked_pin(Path(item['path'])))==item,6)
    check()
    return library


def load_backend(descriptor,*,budget,python_executable=None):
    from native_uia_sdk import Backend
    budget.now();library=require_prepared(descriptor,python_executable=python_executable,
        check=budget.now,preparation_deadline=budget.deadline)
    before=pin(library,check=budget.now);need(callable(getattr(C,'WinDLL',None)),6);budget.now()
    loaded=C.WinDLL(str(library),winmode=0x1100)
    try:
        budget.now();need(pin(library,check=budget.now)==before,6)
        backend=Backend(loaded,descriptor['hostPython']['machine']);budget.now();backend.preparation=descriptor
    except BaseException as primary:
        try:
            from _ctypes import FreeLibrary
            FreeLibrary(loaded._handle)
        except BaseException:
            try:primary.sdkCleanupFailed=1
            except BaseException:pass
        raise
    return backend


def acquire_backend():
    """Only startup may call this; never invoked from a provider/read/input method."""
    global _CACHE,_ATTEMPTED,_TERMINAL,_LAST_NUMERIC
    need(not _TERMINAL and (_CACHE is not None or not _ATTEMPTED),7)
    if _CACHE is None:
        _ATTEMPTED=True;_LAST_NUMERIC=_numeric();_LAST_NUMERIC.update(cacheValid=1,attempted=1)
    numeric=_LAST_NUMERIC
    try:
        budget=shared._Budget();budget.now()
        if _CACHE is None:
            root=Path(tempfile.mkdtemp(prefix='opengeul-host-uia-sdk-'));budget.now()
            descriptor=prepare_backend(root/'build',budget=budget,numeric=numeric);budget.now()
            _phase(numeric,10);backend=load_backend(descriptor,budget=budget);budget.now();_CACHE=(descriptor,backend)
        else:
            _phase(numeric,11);require_prepared(_CACHE[0],check=budget.now)
        budget.now();numeric.update(statusCode=1,phaseCode=12,loaded=1)
        return _CACHE[1]
    except BaseException as primary:
        _TERMINAL=True
        if numeric is not None:_error_numeric(numeric,primary)
        raise


def prepared_backend():
    """Gesture-time access is cache-only: compilation and admission never happen here."""
    need(_CACHE is not None and not _TERMINAL,6);backend=_CACHE[1];backend.snapshot();return backend
