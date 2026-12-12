"""Opt-in, contained service RPC observations. Never factory or GUI acceptance."""
import argparse
import ctypes
from ctypes import wintypes as wt
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import stat
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[2]
CASES=(6,1,4,5)
MODULES={6:'base',1:'writer',4:'draw',5:'math'}
ENV_NAMES=('SystemRoot','WINDIR','SystemDrive','ComSpec','PATH','PATHEXT','TEMP','TMP',
    'USERPROFILE','LOCALAPPDATA','APPDATA','ProgramData','ProgramFiles','ProgramFiles(x86)',
    'ProgramW6432','CommonProgramFiles','CommonProgramFiles(x86)','CommonProgramW6432',
    'OS','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE','GITHUB_ACTIONS','RUNNER_ENVIRONMENT',
    'RUNNER_OS','GITHUB_REPOSITORY','GITHUB_JOB','GITHUB_SHA','GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT')
SOURCES=('suite/e2e/engine_service_init_diagnostic.py','suite/e2e/calc_failure_actor.py',
    'suite/e2e/calc_early_cleanup.py','suite/e2e/engine_smoke.py','suite/e2e/fixture_desktop_lifetime.py',
    'suite/worker/native.py','suite/worker/native_windows.py','suite/scripts/engine-branding-control.py',
    'suite/source_contracts.py')
ERRORS={'DisposedException':1,'IOException':2,'DoubleInitializationException':3,
    'RuntimeException':4,'RuntimeError':5,'AssertionError':6,'OSError':7,'TimeoutError':8,'ValueError':9}
UNO_ERRORS={'com.sun.star.lang.DisposedException':'DisposedException',
    'com.sun.star.io.IOException':'IOException',
    'com.sun.star.frame.DoubleInitializationException':'DoubleInitializationException',
    'com.sun.star.uno.RuntimeException':'RuntimeException'}
MAX_JSON=16384
CASE_SECONDS=30
RESERVE_SECONDS=3
TOTAL_SECONDS=600


class Rejected(Exception):
    def __init__(self,code=10):self.code=code;super().__init__(code)


def require(value,code=10):
    if not value:raise Rejected(code)


def error_type_code(name):
    return ERRORS.get(UNO_ERRORS.get(name,name),99)if type(name)is str else 99


def exception_code(error):
    return error.code if type(error)is Rejected else error_type_code(type(error).__name__)


def child_environment(observed):
    result={name:value for name in ENV_NAMES if (value:=observed.get(name))is not None}
    require(all(type(value)is str for value in result.values()))
    require(result.get('PATH')and result.get('SystemRoot'))
    result.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
    return result


def python_layout(suite,source_pin,tree,inventory):
    """Select bytes only after the caller's Full/runtime and tree admission."""
    from suite.source_contracts import contract_for_source_pin,core_python_reader_path
    from calc_early_cleanup import plain
    relative=core_python_reader_path(source_pin)
    version=contract_for_source_pin(source_pin).python_version.split('.')
    executable=suite/relative;program=suite/'Office/program';core=executable.parent.parent
    require(type(tree)is dict and type(inventory)is dict and type(inventory.get('schemaVersion'))is int
        and inventory['schemaVersion']==1 and inventory.get('architecture')=='arm64'
        and type(inventory.get('files'))is dict,16)
    require([name for name in tree if re.fullmatch(r'Office/program/python-core-\d+\.\d+\.\d+/bin/python\.exe',name)]==[relative],16)
    names=(relative,'Office/program/fundamental.ini','Office/program/uno.py','Office/program/pyuno.pyd',
        'Office/program/python'+''.join(version[:2])+'.dll',
        (core/'lib/encodings/__init__.py').relative_to(suite).as_posix(),(core/'lib/os.py').relative_to(suite).as_posix())
    for name in names:
        path=plain(suite/name);info=path.lstat();record=inventory['files'].get(name)
        require(stat.S_ISREG(info.st_mode)and info.st_nlink==1
            and not getattr(info,'st_file_attributes',0)&0x400
            and type(record)is dict and set(record)=={'size','sha256'}
            and type(record['size'])is int and record['size']==info.st_size>0
            and type(record['sha256'])is str and re.fullmatch(r'[0-9a-f]{64}',record['sha256'])
            and tree.get(name)==record['sha256'],16)
    for path in (suite,program,core,core/'bin',core/'lib',core/'lib/encodings',core/'lib/site-packages'):
        plain(path);require(';'not in str(path)and '\0'not in str(path),16)
        for ancestor in (path,*path.parents):
            info=ancestor.lstat();require(stat.S_ISDIR(info.st_mode)
                and not stat.S_ISLNK(info.st_mode)and not getattr(info,'st_file_attributes',0)&0x400,16)
    return executable,program,core


def python_environment(observed,layout):
    _,program,core=layout;result=child_environment(observed)
    result.update(PATH=str(program)+';'+result['PATH'],PYTHONHOME=str(core),
        PYTHONPATH=';'.join(map(str,(program,core/'lib',core/'lib/site-packages'))),
        UNO_PATH=str(program),URE_BOOTSTRAP='vnd.sun.star.pathname:'+str(program/'fundamental.ini'))
    return result


def empty_case(code):
    require(type(code)is int and code in CASES)
    return dict(moduleCode=code,immediateJobKnown=0,immediateJobMatched=0,operationCode=0,intentMask=0,attemptKnownMask=0,attemptedMask=0,returnedMask=0,
        generationBeforeMask=0,generationAfterMask=0,interfaceKnown=0,interfacePresent=0,
        primaryErrorCode=0,componentErrorCode=0,engineErrorCode=0,engineErrorsKnown=0,
        engineErrorCount=0,engineRetired=0,engineGraceful=0)


def validate_case(row,code):
    expected=empty_case(code)
    require(type(row)is dict and row.keys()==expected.keys()
        and all(type(v)is int and 0<=v<=99 for v in row.values()))
    require(row['moduleCode']==code and 0<=row['operationCode']<=10)
    require(all(row[k]in(0,1)for k in ('immediateJobKnown','immediateJobMatched','interfaceKnown','interfacePresent','engineErrorsKnown','engineRetired','engineGraceful')))
    require(all(0<=row[k]<=31 for k in ('intentMask','attemptKnownMask','attemptedMask','returnedMask'))
        and not row['returnedMask']&~row['attemptedMask']
        and not row['attemptedMask']&~row['attemptKnownMask']
        and not row['attemptKnownMask']&~row['intentMask'])
    require(all(0<=row[k]<=7 for k in ('generationBeforeMask','generationAfterMask')))
    require(not row['generationBeforeMask']&~row['intentMask']
        and not row['generationAfterMask']&~row['returnedMask'])
    require(not row['interfacePresent']or row['interfaceKnown'])
    require(not row['immediateJobMatched']or row['immediateJobKnown'])
    require(not row['intentMask']&4 or(row['interfaceKnown']==row['interfacePresent']==1
        and row['returnedMask']&3==3))
    require(not row['engineRetired']or row['engineErrorsKnown']==1)
    require(not row['engineGraceful']or row['engineRetired']==1)
    require(row['engineErrorCount']<=64 and (row['engineErrorsKnown']or row['engineErrorCount']==0))
    require(all(row[key]in tuple(range(22))+(99,)for key in
        ('primaryErrorCode','componentErrorCode','engineErrorCode')))
    return row


def base_report(binding=None):
    return dict(schemaVersion=1,kindCode=33,diagnosticOnly=1,authority=0,acceptanceEligible=0,sourceQualified=0,guiVerified=0,
        fullEngineQualified=0,architectureCode=2,runId=binding['run']if binding else 0,
        runAttempt=1 if binding else 0,sourceCommitWords=binding['sourceWords']if binding else[0]*5,
        runtimeFingerprintWords=binding['runtimeWords']if binding else[0]*8,wallClockHardBounded=0,
        caseLimitSeconds=CASE_SECONDS,cleanupReserveSeconds=RESERVE_SECONDS,
        observationCompleted=0,bindingVerified=int(binding is not None),
        bindingStable=0,fullRuntimeBeforeMatched=int(binding is not None),
        fullRuntimeAfterMatched=0,stopCode=0,cases=[],actors=[])


def natural_actor(owned):
    return (owned.get('deathProved')is True and owned.get('forced')is False
        and owned.get('timedOut')is False and type(owned.get('exitCode'))is int
        and owned['exitCode']==0 and owned.get('handlesReleased')is True and owned.get('errors')==[])


def actor_record(code,owned):
    flag=lambda value:2 if value is True else 1 if value is False else 0
    exit_code=owned.get('exitCode');known=type(exit_code)is int and 0<=exit_code<2**32
    errors=owned.get('errors');errors_known=type(errors)is list and len(errors)<=64
    return dict(moduleCode=code,naturalRetirementProved=int(natural_actor(owned)),
        terminationRequested=int(owned.get('forced')is True),terminationReturnedCode=flag(owned.get('terminateReturned')),
        timedOutCode=flag(owned.get('timedOut')),deathProvedCode=flag(owned.get('deathProved')),
        handlesReleasedCode=flag(owned.get('handlesReleased')),exitCodeKnown=int(known),exitCode=exit_code if known else 0,
        errorCountKnown=int(errors_known),errorCount=len(errors)if errors_known else 0,
        caseRecordKnown=0,caseRecordFinal=0)


def collect(binding,*,launch,retire,read_case,verify,finalize,clock=time.monotonic):
    report=base_report(binding)
    for code in CASES:
        try:
            verify()
            started=clock();end=started+CASE_SECONDS
            actor=launch(code,end-RESERVE_SECONDS,end)
            owned=retire(actor,end-RESERVE_SECONDS,end)
            actor_state=actor_record(code,owned);report['actors'].append(actor_state)
            safe=natural_actor(owned)
            try:
                row=validate_case(read_case(code),code);report['cases'].append(row)
                actor_state.update(caseRecordKnown=1,caseRecordFinal=int(safe and row['operationCode']==10))
            except BaseException:
                if safe:raise
            if not safe:raise Rejected(17)
            verify()
            require(row['operationCode']==10 and row['engineRetired']==1
                and row['immediateJobKnown']==row['immediateJobMatched']==1,18)
            require(row['primaryErrorCode']in(0,1,2,3,4,11,12),row['primaryErrorCode'])
            require(row['componentErrorCode']!=99 and row['engineErrorCode']!=99,99)
            require(row['generationBeforeMask']&1 and row['intentMask']&1,18)
            require(row['primaryErrorCode']!=0 or(row['returnedMask']&7==7
                and row['generationBeforeMask']==row['generationAfterMask']==7),18)
            require(not row['interfaceKnown']or row['interfacePresent'],11)
            if code==6:
                require(row['primaryErrorCode']==0 and row['returnedMask']&7==7
                    and row['engineGraceful']==row['engineErrorsKnown']==1 and row['engineErrorCount']==0
                    and row['componentErrorCode']==row['engineErrorCode']==0,19)
        except BaseException as error:
            report['stopCode']=exception_code(error)
            if report['stopCode']in(15,16):report['bindingStable']=0
            break
    else:
        try:
            finalize();report.update(fullRuntimeAfterMatched=1,bindingStable=1,observationCompleted=1)
        except BaseException as error:
            report.update(stopCode=exception_code(error),bindingStable=0)
    return report


def owner(engine,original=None):
    engine.fixture_lifetime.require_active()
    rows=engine._capture_members('service-diagnostic-boundary')
    from fixture_desktop_lifetime import require_fixture_members
    expected=engine.cleanup_evidence['expectedEngineImage']
    require_fixture_members(rows,expected)
    image=lambda value:os.path.normcase(str(Path(value).resolve()))
    found=[r for r in rows if image(r['image'])==image(expected)]
    require(len(found)==1 and found[0].get('alive')is True,14)
    row=found[0];identity=tuple(row.get(k)for k in ('pid','creationTime','handleValue'))
    require(all(type(v)is int and v>0 for v in identity),14)
    require(original is None or original==identity,14)
    return identity


def retired_engine(engine):
    from native_cleanup_receipt import _image,_members
    proof=engine.cleanup_evidence
    require(type(proof.get('schemaVersion'))is int and proof['schemaVersion']==1
        and proof.get('kind')=='owned-engine-job-cleanup'
        and type(proof.get('jobHandleValue'))is int and 0<proof['jobHandleValue']<2**64)
    require(proof.get('forcedTermination')is False and proof.get('jobEmptyVerified')is True
        and proof.get('finalJobPids')==[] and type(proof.get('launcherExitCode'))is int
        and proof['launcherExitCode']==0)
    initial=_members(proof.get('initialMembers'),final=False);final=_members(proof.get('finalMembers'),final=True)
    expected=_image(proof.get('expectedEngineImage'))
    require(expected==_image(str(engine.suite/'Office/program/soffice.bin')))
    require(initial<=final and any(r['alive']is True and _image(r['image'])==expected for r in proof['initialMembers']))
    require(not engine.profile or not Path(engine.profile.name).exists())
    require(engine.process is not None and engine.process.handle is None and engine.process.job is None)
    require(not engine._job_witness or(not engine._job_witness.members and not engine._job_witness.failed_members))
    return 1


def immediate_job(*,record=None):
    def note(**fields):
        if record is not None:
            try:record(fields)
            except Exception:pass
    note(stageCode=3)
    from calc_failure_actor import native_module,ExtendedLimits
    note(stageCode=4,actorImportReturned=1)
    api=native_module().ProcessDiagnosticsApi()
    note(stageCode=4,apiConstructed=1)
    limits=ExtendedLimits();used=wt.DWORD()
    size=ctypes.sizeof(limits);note(stageCode=5,bufferBytes=size)
    queried=api.query_job(0,9,ctypes.byref(limits),size,ctypes.byref(used))
    error=-1
    if record is not None:
        try:error=0 if queried else int(ctypes.get_last_error())
        except Exception:pass
    note(stageCode=5,queryKnown=1,querySucceeded=int(bool(queried)),usedLength=int(used.value),
         flagsObserved=int(limits.basic.flags),queryWin32Error=error)
    require(queried and used.value==size,21)
    matched=False
    if limits.basic.flags&0x2000:
        note(stageCode=6,censusEntered=1)
        def census(value):
            try:
                row=value['calls'][-1]
                fields={target:row[source] for target,source in (
                    ('censusReturnLength','returnLength'),('censusAssigned','assigned'),
                    ('censusCount','count'),('censusWin32Error','lastError'))}
                if type(row['result'])is not bool or any(type(v)is not int or not 0<=v<2**32 for v in fields.values()):return
                note(stageCode=6,censusKnown=1,censusSucceeded=int(row['result']),**fields)
            except Exception:pass
        pids=api.job_pids(0)if record is None else api.job_pids(0,record=census)
        matched=pids==[os.getpid()]
    note(stageCode=7,matchedKnown=1,matched=int(matched))
    return matched


def observe(engine,code,emit,*,check=lambda:None,containment=None):
    row=empty_case(code);document=None;original=None
    def publish():emit(dict(row))
    def guard():
        check();owner(engine,original);check()
    try:
        row['operationCode']=1;publish();check()
        matched=(containment or immediate_job)()
        require(type(matched)is bool,21)
        row.update(immediateJobKnown=1,immediateJobMatched=int(matched));publish()
        require(matched,21)
        row['operationCode']=2;publish();check();engine.start();check()
        row['operationCode']=3;publish();check();engine.acquire_fixture_lifetime();check()
        row['operationCode']=4;original=owner(engine);publish()
        from engine_smoke import FACTORIES
        from native import UI_MODULE_SERVICES
        service=UI_MODULE_SERVICES[FACTORIES[MODULES[code]]]
        def call(stage,bit,operation):
            row['operationCode']=stage;guard();row['generationBeforeMask']|=bit
            row['intentMask']|=bit;publish()
            try:
                guard();row['attemptedMask']|=bit
                value=operation();row['returnedMask']|=bit
            finally:
                row['attemptKnownMask']|=bit;publish()
            guard();row['generationAfterMask']|=bit;publish()
            return value
        def create_document():
            nonlocal document
            document=engine.service(service)
            return document
        call(5,1,create_document);require(document is not None,12)
        interface=call(6,2,lambda:document.queryInterface(engine.uno.getTypeByName('com.sun.star.frame.XLoadable')))
        row.update(interfaceKnown=1,interfacePresent=int(interface is not None));publish()
        require(interface is not None,11)
        call(7,4,lambda:interface.initNew())
    except BaseException as error:row['primaryErrorCode']=exception_code(error)
    finally:
        if document is not None:
            row['operationCode']=8;row['intentMask']|=8;publish()
            try:
                row['attemptedMask']|=8
                if row['returnedMask']&4:engine.close_document(document)
                else:
                    component=document.queryInterface(engine.uno.getTypeByName('com.sun.star.lang.XComponent'))
                    require(component is not None,11);component.dispose()
                row['returnedMask']|=8
            except BaseException as error:row['componentErrorCode']=exception_code(error)
            row['attemptKnownMask']|=8;publish()
        row['operationCode']=9;row['intentMask']|=16;publish()
        try:
            row['attemptedMask']|=16;engine.cleanup();row['returnedMask']|=16
            errors=engine.cleanup_evidence.get('errors')
            require(type(errors)is list and len(errors)<=64)
            row.update(engineErrorsKnown=1,engineErrorCount=len(errors))
            if errors:
                require(all(type(error)is dict for error in errors))
                row['engineErrorCode']=error_type_code(errors[0].get('type'))
            row['engineRetired']=retired_engine(engine)
            row['engineGraceful']=int(engine.cleanup_evidence.get('gracefulQualified')is True)
        except BaseException as error:row['engineErrorCode']=exception_code(error)
        row['attemptKnownMask']|=16;row['operationCode']=10;publish()
    return row


def branding_module():
    path=ROOT/'suite/scripts/engine-branding-control.py'
    spec=importlib.util.spec_from_file_location('service_boundary_existing_binding',path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def source_pins():
    return {name:hashlib.sha256(bounded(ROOT/name,1024*1024)).hexdigest()for name in SOURCES}


def checkout(source):
    env={'PATH':os.environ.get('PATH',''),'GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_NOSYSTEM':'1','GIT_NO_LAZY_FETCH':'1'}
    for argv in (['rev-parse','HEAD'],['status','--porcelain=v1','-z','--untracked-files=normal'],
                 ['ls-tree','-r','-z',source,'--',*SOURCES]):
        run=subprocess.run(['git',*argv],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        require(run.returncode==0,15)
        if argv[0]=='rev-parse':require(run.stdout.strip()==source.encode(),15)
        elif argv[0]=='status':require(run.stdout==b'',15)
        else:
            seen=set();require(len(run.stdout)<=8192,15)
            for entry in run.stdout.split(b'\0'):
                if not entry:continue
                metadata,name=entry.split(b'\t');mode,kind,digest=metadata.split(b' ')
                name=name.decode('utf-8');require(name in SOURCES and name not in seen,15);seen.add(name)
                raw=bounded(ROOT/name,1024*1024)
                require(mode in(b'100644',b'100755')and kind==b'blob'
                    and hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest().encode()==digest,15)
            require(seen==set(SOURCES),15)


def admission(source,run):
    branding=branding_module();branding.context(source,run);checkout(source)
    paths=branding.layout(run);state=branding.state_for(paths,source,run);report=state['report']
    for key in ('applicable','setupCompleted','bControllerReturned','uControllerReturned',
                'bSummaryValidated','uSummaryValidated','bQuiescent','uQuiescent','ownedQuiescenceVerified'):
        require(report[key]is True,16)
    require(report['diagnosticIncomplete']is False,16)
    suite=branding.adapter(paths,'U');lock=branding.read_json(ROOT/'suite/config/runtime.arm64.lock.json')
    runtime=lock['runtime'];pins=source_pins();fingerprints=state['fingerprints'];selected=[]
    def verify_sources():
        checkout(source);require(source_pins()==pins,15)
    def verify_full():
        verify_sources()
        snapshots={name:branding.tree(path)for name,path in
            (('U',suite),('unbranded',paths['unbranded']),('branded',paths['branded']))}
        require(all(branding.digest(branding.canonical(tree))==fingerprints[name]
            for name,tree in snapshots.items()),16)
        require(branding.digest(branding.read(ROOT/'suite/e2e/engine_smoke.py'))==fingerprints['entry'],15)
        office={name[7:]:digest for name,digest in snapshots['U'].items()if name.startswith('Office/')}
        workers={name[7:]:digest for name,digest in snapshots['U'].items()if name.startswith('worker/')}
        require(office==snapshots['unbranded']and workers=={name[7:]:digest
            for name,digest in snapshots['branded'].items()if name.startswith('worker/')},16)
        for name,digest in workers.items():
            require(branding.digest(branding.read(ROOT/'suite/worker'/name))==digest,15)
        require(snapshots['U']['suite-product.json']==snapshots['branded']['suite-product.json'],16)
        proof=branding.prepare.validate_source_build_receipt(runtime,
            paths['unbranded']/'opengeul-source-build.json',architecture='arm64')
        branding.prepare.validate_source_build_runtime(paths['unbranded'],proof,architecture='arm64',runtime=runtime)
        layout=python_layout(suite,proof['sourcePin'],snapshots['U'],
            branding.read_json(paths['branded']/'suite-inventory.json',16*1024*1024))
        require(not selected or selected[0]==layout,16)
        if not selected:selected.append(layout)
    verify_full()
    return dict(sourceWords=branding.publisher.words(source),runtimeWords=branding.publisher.words(fingerprints['U']),
        suite=suite,pins=pins,source=source,run=run,python=selected[0]),verify_sources,verify_full


def write(path,value):
    raw=json.dumps(value,separators=(',',':'),allow_nan=False).encode('ascii')+b'\n'
    require(len(raw)<=MAX_JSON)
    with path.open('xb')as stream:stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def bounded(path,cap):
    from calc_early_cleanup import plain
    path=plain(path);before=path.stat()
    identity=lambda info:(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)
    require(stat.S_ISREG(before.st_mode)and before.st_nlink==1 and 0<before.st_size<=cap)
    with path.open('rb')as stream:
        held=os.fstat(stream.fileno());require(identity(held)==identity(before))
        raw=stream.read(cap+1)
        require(identity(os.fstat(stream.fileno()))==identity(held))
    require(len(raw)==before.st_size and identity(path.stat())==identity(before))
    return raw


def read(path):
    from calc_early_cleanup import read_json
    raw=bounded(path,MAX_JSON)
    return read_json(raw),raw


def child(path,digest,nonce):
    require(sys.platform=='win32'and __debug__,21)
    require(path.is_absolute()and path.name=='request.json'
        and path.parent.parent==ROOT/'.work/suite-engine-service-init'
        and path.parent.name in tuple('case-'+str(code)for code in CASES))
    require(type(digest)is str and len(digest)==64 and all(c in '0123456789abcdef'for c in digest))
    request,raw=read(path);require(hashlib.sha256(raw).hexdigest()==digest)
    require(set(request)=={'suite','pins','source','run','moduleCode','deadline','actionDeadline','nonce'}
        and request['moduleCode']in CASES and type(request['moduleCode'])is int
        and type(nonce)is int and 0<nonce<2**128 and request['nonce']==nonce
        and type(request['nonce'])is int)
    end=request['deadline'];require(type(end)in(int,float)and math.isfinite(end)
        and type(request['actionDeadline'])in(int,float)and math.isfinite(request['actionDeadline'])
        and 0<end-time.monotonic()<=CASE_SECONDS and request['actionDeadline']==end-RESERVE_SECONDS)
    require(path.parent.name=='case-'+str(request['moduleCode']))
    require(source_pins()==request['pins'],15);checkout(request['source'])
    suite=Path(request['suite']);branding=branding_module()
    require(suite==branding.adapter(branding.layout(request['run']),'U'),16)
    sequence=[0]
    def emit(row):
        validate_case(row,request['moduleCode']);sequence[0]+=1;require(sequence[0]<=20)
        write(path.parent/('%02d.json'%sequence[0]),row)
    def check():
        require(time.monotonic()<request['actionDeadline'],13)
        require(source_pins()==request['pins'],15)
    from engine_smoke import Engine
    observe(Engine(suite),request['moduleCode'],emit,check=check)
    require(source_pins()==request['pins'],15)
    return 0


def run_owned_cases(source,run,work):
    started=time.monotonic();deadline=started+TOTAL_SECONDS
    binding,verify,verify_full=admission(source,run)
    def checked():
        require(time.monotonic()<deadline,13);verify();require(time.monotonic()<deadline,13)
    def launch(code,action,end):
        require(end<=deadline,13);folder=work/('case-'+str(code));folder.mkdir()
        request=dict(suite=str(binding['suite']),pins=binding['pins'],source=source,run=run,
            moduleCode=code,deadline=end,actionDeadline=action,nonce=uuid.uuid4().int)
        path=folder/'request.json';digest=write(path,request)
        from calc_failure_actor import ActorProcess
        executable,program,_=binding['python']
        return ActorProcess([str(executable),'-B',str(Path(__file__).resolve()),'--child-request',str(path),
            '--request-sha256',digest,'--request-nonce',str(request['nonce'])],program,
            environment=python_environment(os.environ,binding['python']),without_console=True)
    def read_case(code):
        folder=work/('case-'+str(code));paths=sorted(folder.glob('[0-9][0-9].json'))
        require(0<len(paths)<=20);return read(paths[-1])[0]
    from calc_early_cleanup import await_actor
    def finalized():
        require(time.monotonic()<deadline,13);verify_full();require(time.monotonic()<deadline,13)
    return collect(binding,launch=launch,retire=await_actor,read_case=read_case,verify=checked,finalize=finalized)


def validate_report(report):
    require(type(report)is dict and report.keys()==base_report().keys())
    for key in ('sourceCommitWords','runtimeFingerprintWords'):
        words=report[key]
        require(type(words)is list and len(words)==(5 if key=='sourceCommitWords'else 8)
            and all(type(value)is int and 0<=value<2**32 for value in words))
    require(type(report['runId'])is int and 0<=report['runId']<2**64)
    for key,value in report.items():
        if key not in ('cases','actors','sourceCommitWords','runtimeFingerprintWords','runId'):
            require(type(value)is int and 0<=value<=TOTAL_SECONDS)
    require(report['schemaVersion']==1 and report['kindCode']==33 and report['architectureCode']==2
        and report['caseLimitSeconds']==CASE_SECONDS and report['cleanupReserveSeconds']==RESERVE_SECONDS)
    require(report['stopCode']in tuple(range(22))+(99,))
    require(report['diagnosticOnly']==1 and all(report[k]==0 for k in
        ('authority','acceptanceEligible','sourceQualified','guiVerified','fullEngineQualified','wallClockHardBounded')))
    require(type(report['cases'])is list and len(report['cases'])<=len(CASES))
    for row,code in zip(report['cases'],CASES):validate_case(row,code)
    require(type(report['actors'])is list and len(report['cases'])<=len(report['actors'])<=4)
    for row,code in zip(report['actors'],CASES):
        require(type(row)is dict and row.keys()==actor_record(code,{}).keys()and row['moduleCode']==code
            and all(type(value)is int and 0<=value<2**32 for value in row.values()))
        require(all(row[key]in(0,1)for key in ('naturalRetirementProved','terminationRequested',
            'exitCodeKnown','errorCountKnown','caseRecordKnown','caseRecordFinal')))
        require(all(row[key]in(0,1,2)for key in ('terminationReturnedCode','timedOutCode','deathProvedCode','handlesReleasedCode')))
        require(row['errorCount']<=64 and(row['errorCountKnown']or row['errorCount']==0)
            and(row['exitCodeKnown']or row['exitCode']==0))
        require(row['caseRecordFinal']<=row['caseRecordKnown']and row['caseRecordFinal']<=row['naturalRetirementProved'])
    require(report['observationCompleted']in(0,1)and report['bindingVerified']in(0,1)
        and report['bindingStable']in(0,1)and report['fullRuntimeBeforeMatched']in(0,1)
        and report['fullRuntimeAfterMatched']in(0,1))
    require(report['runAttempt']==report['bindingVerified']
        and (report['runId']>0 if report['bindingVerified']else report['runId']==0))
    require(not report['observationCompleted']or(len(report['cases'])==4 and report['stopCode']==0
        and report['bindingVerified']==report['bindingStable']==report['fullRuntimeBeforeMatched']
        ==report['fullRuntimeAfterMatched']==1))
    return report


def controller(source,run):
    require(sys.platform=='win32'and __debug__)
    from calc_early_cleanup import plain
    work=plain(ROOT/'.work/suite-engine-service-init')
    public=plain(ROOT/'.work/suite-engine-service-init-public')
    require(not work.exists()and not public.exists());work.mkdir();public.mkdir()
    report=base_report()
    try:report=run_owned_cases(source,run,work)
    except BaseException as error:report['stopCode']=exception_code(error)
    write(public/'receipt.numeric.json',validate_report(report))
    return report


class Parser(argparse.ArgumentParser):
    def error(self,message):raise Rejected(20)


def main(argv=None):
    try:
        parser=Parser(add_help=False)
        parser.add_argument('--run-service-init-diagnostic',action='store_true')
        parser.add_argument('--source');parser.add_argument('--run',type=int)
        parser.add_argument('--child-request',type=Path);parser.add_argument('--request-sha256')
        parser.add_argument('--request-nonce',type=int)
        args=parser.parse_args(argv)
        if args.child_request:
            require(not args.run_service_init_diagnostic and args.source is None and args.run is None)
            return child(args.child_request,args.request_sha256,args.request_nonce)
        require(args.run_service_init_diagnostic and args.source is not None and args.run is not None
            and args.request_sha256 is None and args.request_nonce is None)
        result=controller(args.source,args.run)
        print(json.dumps(dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,
            observationCompleted=result['observationCompleted'],stopCode=result['stopCode'])),flush=True)
        return 0 if result['observationCompleted']else 1
    except BaseException as error:
        print(json.dumps(dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,
            observationCompleted=0,stopCode=exception_code(error))),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
