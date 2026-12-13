"""Failure-only live generation/PPID prefix; never cohort or print authority.

The caller supplies one absolute two-second query deadline. Synchronous Win32
calls cannot be preempted: late results are discarded, new queries stop, and
owned handles are closed even after expiry. Image identity remains unknown.
"""
import ctypes as C
import json
import math
from pathlib import Path
import re
import time

OUTPUT=Path('paired-print-live-prefix.numeric.json')
MAX_BYTES=4096


class ApiFailure(Exception):
    def __init__(self,api,error=0):self.api,self.error=api,error


class _Stop(Exception):
    def __init__(self,code):self.code=code


class _Time(C.Structure):
    _fields_=[('low',C.c_uint32),('high',C.c_uint32)]


class _Entry(C.Structure):
    _fields_=[('size',C.c_uint32),('usage',C.c_uint32),('pid',C.c_uint32),
        ('heap',C.c_size_t),('module',C.c_uint32),('threads',C.c_uint32),
        ('parent',C.c_uint32),('priority',C.c_int32),('flags',C.c_uint32),
        ('unusedName',C.c_uint16*260)]


class NativeApi:
    """Typed query-only API. Process names, paths and command lines are unread."""
    def __init__(self,check):
        self.check=check;self.check()
        self.kernel=C.WinDLL('kernel32',use_last_error=True);self.check()
        H,U,B=C.c_void_p,C.c_uint32,C.c_int32
        for name,args,result in (
            ('OpenProcess',[U,B,U],H),('GetProcessId',[H],U),
            ('GetProcessTimes',[H,*[C.POINTER(_Time)]*4],B),('WaitForSingleObject',[H,U],U),
            ('IsWow64Process2',[H,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16)],B),
            ('ProcessIdToSessionId',[U,C.POINTER(U)],B),
            ('CreateToolhelp32Snapshot',[U,U],H),('Process32FirstW',[H,C.POINTER(_Entry)],B),
            ('Process32NextW',[H,C.POINTER(_Entry)],B),('CloseHandle',[H],B)):
            self.check();fn=getattr(self.kernel,name);fn.argtypes=args;fn.restype=result;self.check()
    def call(self,code,fn,*args):
        self.check();result=fn(*args);self.check()
        return result
    def require(self,result,code):
        if not result:raise ApiFailure(code,C.get_last_error())
        return result
    def open(self,pid):
        self.check()
        # Caller registers this new handle before performing the post-call check.
        handle=self.kernel.OpenProcess(0x101000,False,pid)
        if not handle:self.check();self.require(handle,1)
        return handle
    def identity(self,handle):
        pid=self.require(self.call(2,self.kernel.GetProcessId,handle),2)
        values=[_Time() for _ in range(4)]
        self.require(self.call(3,self.kernel.GetProcessTimes,handle,*[C.byref(x) for x in values]),3)
        birth=int(values[0].high)<<32|int(values[0].low)
        state=self.call(4,self.kernel.WaitForSingleObject,handle,0)
        if state not in (0,258):raise ApiFailure(4,C.get_last_error())
        process,native=C.c_uint16(),C.c_uint16()
        self.require(self.call(5,self.kernel.IsWow64Process2,handle,C.byref(process),C.byref(native)),5)
        session=C.c_uint32()
        self.require(self.call(6,self.kernel.ProcessIdToSessionId,pid,C.byref(session)),6)
        return pid,birth,state,process.value,native.value,session.value
    def snapshot(self,wanted):
        handle=None
        try:
            self.check();handle=self.kernel.CreateToolhelp32Snapshot(2,0)
            if handle in (None,C.c_void_p(-1).value):
                handle=None;self.check();raise ApiFailure(7,C.get_last_error())
            self.check()  # Handle ownership precedes this potentially expired check.
            entry=_Entry();entry.size=C.sizeof(entry)
            self.require(self.call(8,self.kernel.Process32FirstW,handle,C.byref(entry)),8)
            selected={};seen=set()
            while True:
                self.check();pid,parent=int(entry.pid),int(entry.parent)
                if pid in seen or len(seen)>=10000:raise _Stop(6)
                seen.add(pid)
                if pid in wanted:selected[pid]=parent
                more=self.call(9,self.kernel.Process32NextW,handle,C.byref(entry))
                if not more:
                    if C.get_last_error()!=18:raise ApiFailure(9,C.get_last_error())
                    break
            self.check();return selected,len(seen)
        finally:
            if handle and not self.kernel.CloseHandle(handle):raise ApiFailure(10,C.get_last_error())
    def close(self,handle):return bool(self.kernel.CloseHandle(handle))


def _empty():
    return dict(complete=0,failureCode=0,stageCode=0,apiCode=0,win32Error=0,expired=0,knownMask=0,
        elapsedMs=0,budgetMs=2000,wallClockHardBounded=0,nonAtomic=1,
        rootPid=0,rootBirth=0,parentPid=0,parentBirth=0,targetPid=0,targetBirth=0,
        snapshotsComplete=0,parentMatches=0,rootRechecked=0,parentRechecked=0,targetRechecked=0,
        architectureMatches=0,sessionMatches=0,cleanupAttempted=0,cleanupSucceeded=0,
        currentGenerationRechecked=0,originalCensusGenerationProved=0,generationQualified=0,
        lateAdoption=0,acceptanceEligible=0,loadedCodeIntegrityProved=0,ownershipDecisionUnchanged=1,
        imagePathMatchesKnown=-1,imageFileMatchesKnown=-1)


def observe(held,*,started,deadline,clock=time.monotonic,factory=NativeApi):
    """Observe one selected PID while original root/parent handles remain held."""
    row=_empty();owned=None;api=None
    def check():
        now=clock()
        if type(now)not in (int,float) or not math.isfinite(now) or not started<=now<deadline:raise _Stop(2)
    def call(stage,operation,*args):
        check();row['stageCode']=stage;value=operation(*args);check();return value
    def identity(stage,handle,pid,birth):
        value=call(stage,api.identity,handle)
        if type(value)is not tuple or len(value)!=6 or any(type(x)is not int for x in value):raise _Stop(4)
        actual,created,state,process,native,session=value
        if actual!=pid or created!=birth or state!=258:raise _Stop(4)
        if process!=0 or native!=held['machine'] or session!=held['session']:raise _Stop(5)
        return created
    try:
        if (type(started)not in(int,float) or type(deadline)not in(int,float)
                or not math.isfinite(started) or not math.isfinite(deadline)
                # Match the caller's absolute deadline across binary rounding boundaries.
                or (type(started)is float and math.ulp(started)>2)
                or not started<deadline or deadline!=started+2):raise _Stop(1)
        check()
        keys={'rootPid','rootBirth','rootHandle','parentPid','parentBirth','parentHandle','targetPid','session','machine'}
        if type(held)is not dict or set(held)!=keys or any(type(v)is not int or not 0<=v<2**64 for v in held.values()):raise _Stop(1)
        if (not all(held[k]>0 for k in keys-{'session'}) or held['targetPid'] in (held['rootPid'],held['parentPid'])
                or any(not 0<held[k]<2**32 for k in ('rootPid','parentPid','targetPid'))
                or not 0<=held['session']<2**32 or held['machine']!=0x8664
                or held['parentBirth']<held['rootBirth']
                or (held['rootPid']==held['parentPid'] and (held['rootBirth'],held['rootHandle'])!=(held['parentBirth'],held['parentHandle']))):raise _Stop(1)
        row.update({key:held[key]for key in ('rootPid','rootBirth','parentPid','parentBirth','targetPid')})
        api=factory(check);check()
        identity(1,held['rootHandle'],held['rootPid'],held['rootBirth']);row['knownMask']|=1
        if held['parentPid']!=held['rootPid']:identity(2,held['parentHandle'],held['parentPid'],held['parentBirth'])
        row['knownMask']|=2
        check();row['stageCode']=3;owned=api.open(held['targetPid']);check()
        if type(owned)is not int or owned<=0:raise _Stop(3)
        value=call(4,api.identity,owned)
        if type(value)is not tuple or len(value)!=6 or any(type(x)is not int for x in value):raise _Stop(4)
        pid,birth,state,process,native,session=value
        if pid!=held['targetPid'] or birth<held['parentBirth'] or state!=258:raise _Stop(4)
        if process!=0 or native!=held['machine'] or session!=held['session']:raise _Stop(5)
        row.update(targetBirth=birth,architectureMatches=1,sessionMatches=1);row['knownMask']|=4
        wanted={held['rootPid'],held['parentPid'],held['targetPid']}
        for stage in (5,6):
            rows,count=call(stage,api.snapshot,wanted)
            if (type(rows)is not dict or set(rows)!=wanted or type(count)is not int or not 0<count<=10000
                    or any(type(k)is not int or type(v)is not int or not 0<=v<2**32 for k,v in rows.items())
                    or rows[held['targetPid']]!=held['parentPid']):raise _Stop(6)
            row['snapshotsComplete']+=1;row['parentMatches']+=1
        row['knownMask']|=8
        identity(7,held['rootHandle'],held['rootPid'],held['rootBirth']);row['rootRechecked']=1
        identity(8,held['parentHandle'],held['parentPid'],held['parentBirth']);row['parentRechecked']=1
        identity(9,owned,held['targetPid'],birth);row['targetRechecked']=1
        check();row.update(currentGenerationRechecked=1,complete=1);row['knownMask']|=16
    except _Stop as error:row['failureCode']=error.code;row['expired']=int(error.code==2)
    except ApiFailure as error:
        try:check()
        except _Stop:row.update(failureCode=2,expired=1)
        else:
            row['failureCode']=7 if error.api==10 else 3
            row['apiCode']=error.api if type(error.api)is int and 0<=error.api<=10 else 0
            row['win32Error']=error.error if type(error.error)is int and 0<=error.error<2**32 else 0
    except BaseException:row['failureCode']=8
    finally:
        if owned is not None:
            row['cleanupAttempted']=1
            try:row['cleanupSucceeded']=int(api.close(owned)is True)
            except BaseException:pass
            if not row['cleanupSucceeded'] or row['apiCode']==10:row.update(complete=0,failureCode=7,cleanupSucceeded=0)
        try:
            finished=clock();row['elapsedMs']=min(2**31-1,max(0,int((finished-started)*1000)))
            if finished>=deadline:row.update(complete=0,failureCode=2,expired=1)
        except BaseException:row.update(complete=0,failureCode=8)
    if row['failureCode']:row['complete']=0
    return row


def _words(source):
    if type(source)is not str or not re.fullmatch('[0-9a-f]{40}',source):raise ValueError('Invalid live prefix source')
    return [int(source[i:i+8],16)for i in range(0,40,8)]


class LiveObserver:
    """Caller-owned one-shot; retirement never invokes this observer."""
    def __init__(self,renderer,case,*,clock=time.monotonic,factory=NativeApi):
        self.binding=(renderer['roleCode'],_words(renderer['harnessSourceCommit']),
                      renderer['harnessRunId'],renderer['harnessRunAttempt'],case)
        self.clock,self.factory=clock,factory;self.used=False
    def capture(self,lease,error,phase):
        if self.used:return
        self.used=True;started=self.clock();deadline=started+2
        from paired_print_contract import Rejected
        if not isinstance(error,Rejected):return
        fields=BaseException.__getattribute__(error,'__dict__')
        if type(fields.get('code'))is not int or fields['code']!=15:return
        c=fields.get('pairedCensusObservation')
        from paired_print_failure_sidecar import _validate_census
        _validate_census(c)
        if (type(c)is not dict or c.get('requireLiveRoot')is not True or c.get('guardUnexpectedCount')!=1
                or c.get('rootSnapshotReachableCount')!=1 or type(c.get('rows'))is not list or len(c['rows'])!=1):return
        candidate=c['rows'][0];target,parent=candidate['pid'],candidate['parentPid']
        records=object.__getattribute__(lease,'__dict__');handles=records['handles'];root=records['root_pid']
        if (target in handles or parent not in handles or root not in handles or phase not in(1,2)
                or c['rootPid']!=root or c['originalRootCreationFileTime']!=handles[root]['creation']
                or c['sealed']!=(phase==2)):return
        root_record,parent_record=handles[root],handles[parent]
        original=records['probe'].handles
        known=original[parent][2];bound=original[parent][3]
        root_known,root_bound=original[root][2],original[root][3]
        if (type(known)is not dict or type(bound)is not dict or type(root_known)is not dict or type(root_bound)is not dict
                or any(type(v.get('processMachine'))is not int or v['processMachine']!=0
                    or type(v.get('nativeMachine'))is not int or v['nativeMachine']!=0x8664 for v in (root_bound,bound))
                or root_known.get('creation')!=root_record['creation'] or known.get('creation')!=parent_record['creation']
                or root_known.get('session')!=known.get('session')):return
        held=dict(rootPid=root,rootBirth=root_record['creation'],rootHandle=root_record['handle'],
            parentPid=parent,parentBirth=parent_record['creation'],parentHandle=parent_record['handle'],
            targetPid=target,session=known['session'],machine=bound['nativeMachine'])
        observation=observe(held,started=started,deadline=deadline,clock=self.clock,factory=self.factory)
        role,words,run,attempt,case=self.binding
        packet=dict(schemaVersion=1,kindCode=1,phaseCode=phase,roleCode=role,caseCode=case,
            sourceWords=list(words),harnessRunId=run,harnessRunAttempt=attempt,observation=observation)
        encode(packet)
        error.pairedLivePrefix=packet


def observe_live_failure(lease,error,phase):
    try:
        observer=object.__getattribute__(lease,'__dict__').get('_live_observer')
        if type(observer)is LiveObserver:observer.capture(lease,error,phase)
    except BaseException:pass  # Original rejection and cleanup have priority.


def copy_failure(source,destination):
    """Move only the closed cached prefix alongside the original census error."""
    fields=BaseException.__getattribute__(source,'__dict__')
    target=BaseException.__getattribute__(destination,'__dict__')
    value=fields.get('pairedLivePrefix')
    if value is not None and 'pairedLivePrefix'not in target:
        encode(value);destination.pairedLivePrefix=value


def encode(value):
    keys={'schemaVersion','kindCode','phaseCode','roleCode','caseCode','sourceWords','harnessRunId','harnessRunAttempt','observation'}
    if type(value)is not dict or set(value)!=keys:raise ValueError('Invalid live prefix shape')
    if any(type(value[k])is not int for k in keys-{'sourceWords','observation'}):raise ValueError('Invalid live prefix number')
    if (value['schemaVersion']!=1 or value['kindCode']!=1 or value['phaseCode']not in(1,2)
            or value['roleCode']not in(1,2) or value['caseCode']not in(1,6)
            or not 0<value['harnessRunId']<2**63 or not 0<value['harnessRunAttempt']<2**31):raise ValueError('Invalid live prefix binding')
    words=value['sourceWords']
    if type(words)is not list or len(words)!=5 or any(type(x)is not int or not 0<=x<2**32 for x in words):raise ValueError('Invalid live prefix source')
    row=value['observation'];empty=_empty()
    if type(row)is not dict or set(row)!=set(empty) or any(type(x)is not int or not -1<=x<2**64 for x in row.values()):raise ValueError('Invalid live observation')
    fixed={k:v for k,v in empty.items()if k in ('budgetMs','wallClockHardBounded','nonAtomic','originalCensusGenerationProved',
        'generationQualified','lateAdoption','acceptanceEligible','loadedCodeIntegrityProved','ownershipDecisionUnchanged',
        'imagePathMatchesKnown','imageFileMatchesKnown')}
    if any(row[k]!=v for k,v in fixed.items()):raise ValueError('Invalid live scope')
    if not 0<=row['failureCode']<=8 or not 0<=row['stageCode']<=9 or not 0<=row['apiCode']<=10 or not 0<=row['win32Error']<2**32:raise ValueError('Invalid live status')
    if not 0<=row['knownMask']<=31 or not 0<=row['elapsedMs']<2**31:raise ValueError('Invalid live observation bound')
    for key in ('complete','expired','rootRechecked','parentRechecked','targetRechecked','architectureMatches','sessionMatches',
                'cleanupAttempted','cleanupSucceeded','currentGenerationRechecked'):
        if row[key]not in(0,1):raise ValueError('Invalid live flag')
    if row['snapshotsComplete']not in(0,1,2) or row['parentMatches']!=row['snapshotsComplete']:raise ValueError('Invalid live snapshots')
    if (any(not 0<=row[k]<2**32 for k in ('rootPid','parentPid','targetPid'))
            or any(not 0<=row[k]<2**64 for k in ('rootBirth','parentBirth','targetBirth'))):raise ValueError('Invalid live identities')
    if row['complete'] and (row['failureCode'] or row['expired'] or row['apiCode'] or row['win32Error']
            or row['stageCode']!=9 or not 0<row['rootBirth']<=row['parentBirth']<=row['targetBirth']
            or (row['rootPid']==row['parentPid'] and row['rootBirth']!=row['parentBirth'])
            or row['knownMask']!=31 or row['snapshotsComplete']!=2
            or row['elapsedMs']>=2000 or any(row[k]!=1 for k in ('rootRechecked','parentRechecked','targetRechecked',
                'architectureMatches','sessionMatches','cleanupAttempted','cleanupSucceeded','currentGenerationRechecked'))):raise ValueError('Incomplete live scope')
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
    if len(raw)>MAX_BYTES:raise ValueError('Live prefix exceeds bound')
    return raw


def write_failure(error,*,path=OUTPUT):
    fields=BaseException.__getattribute__(error,'__dict__');value=fields.get('pairedLivePrefix')
    data=encode(value)
    with path.open('xb')as stream:stream.write(data)


def validate(data,original,source,run,attempt):
    if type(data)is not bytes or not 0<len(data)<=MAX_BYTES:raise ValueError('Invalid live bytes')
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError('Duplicate live field')
            result[k]=v
        return result
    value=json.loads(data,object_pairs_hook=pairs)
    if encode(value)!=data:raise ValueError('Noncanonical live bytes')
    from paired_print_failure_sidecar import validate_sidecar
    previous=validate_sidecar(original,source,run,attempt)
    row=value['observation'];c=previous['failure']['censusObservation']
    if (not row['complete'] or previous['failure']['errorCode']!=15 or type(c)is not dict
            or not c['requireLiveRoot'] or c['guardUnexpectedCount']!=1 or c['rootSnapshotReachableCount']!=1
            or len(c['rows'])!=1):raise ValueError('Missing live failure context')
    cached=c['rows'][0]
    if (value['sourceWords']!=_words(source) or (value['harnessRunId'],value['harnessRunAttempt'])!=(run,attempt)
            or (value['roleCode'],value['caseCode'])!=(previous['roleCode'],previous['caseCode'])
            or value['phaseCode']!=(2 if c['sealed']else 1)
            or (row['rootPid'],row['rootBirth'])!=(c['rootPid'],c['originalRootCreationFileTime'])
            or (row['targetPid'],row['parentPid'])!=(cached['pid'],cached['parentPid'])
            or not 0<row['rootBirth']<=row['parentBirth']<=row['targetBirth']
            or (row['rootPid']==row['parentPid'] and row['rootBirth']!=row['parentBirth'])):raise ValueError('Live failure binding differs')
    return value


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--expected-source',required=True)
    parser.add_argument('--expected-run',type=int,required=True);parser.add_argument('--expected-attempt',type=int,required=True)
    args=parser.parse_args()
    try:
        from paired_print_windows import read_regular
        from paired_print_failure_sidecar import OUTPUT as OLD,MAX_BYTES as OLD_CAP
        raw,_=read_regular(OUTPUT,MAX_BYTES);original,_=read_regular(OLD,OLD_CAP)
        validate(raw,original,args.expected_source,args.expected_run,args.expected_attempt)
    except Exception:
        print('{"admitted":false,"qualification":false,"errorCode":1}');return 1
    print('{"admitted":true,"qualification":false,"errorCode":0}');return 0


if __name__=='__main__':raise SystemExit(main())
