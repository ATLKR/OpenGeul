"""Direct-core original factory control. Diagnostic authority is zero."""
import argparse
from io import BytesIO
from zipfile import ZipFile, ZipInfo
import ast
import contextlib
import copy
import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import types
import uuid

FILE=Path(__file__).absolute()
ROOT=FILE.parents[2]
SOURCE=None
OUTPUT_ROOT=None
_context=None
ARMED=True
BASELINE='68fdf1497bb9b4bdbcd52facc9ffb0a53cb6a634'
BASELINE_SHA='a9ffa3eb33dbb4092259eb6269040c25ec96943f4f5f115409fc28ad16252d37'
CASES=(1,4,5)
CASE_SECONDS=30
RESERVE_SECONDS=3
TOTAL_SECONDS=600
MAX_JSON=16384
KIND=34
FACTORY_RPC,DOCUMENT_CLOSE,ENGINE_CLEANUP=1,2,4

def ast_hash(node):
    # The controller's 3.12 pins include empty fields. The engine's 3.13
    # interpreter omits them by default, even for the identical source bytes.
    options={'show_empty':True} if sys.version_info>=(3,13) else {}
    return hashlib.sha256(ast.dump(node,include_attributes=False,**options).encode()).hexdigest()

class SourceContext:
    """Actual caller and baseline compatibility are separate admission predicates."""
    def __init__(self,*,file,expected,observed,runner=subprocess.run):
        require(type(expected)is str and re.fullmatch('[0-9a-f]{40}',expected),15)
        actual=observed.get('GITHUB_SHA')
        require(type(actual)is str and actual==expected,15)
        self.file=Path(file).absolute();self.root=self.file.parents[2]
        self.expected=expected;self.observed=observed;self.runner=runner
        self.tracked={};self.baseline={};self.loaded={};self.raw={};self._original_spec=None;self.active=False
        self.factory_callables={}

    def _plain(self,path):
        for item in (path,*path.parents):
            info=item.lstat()
            require(not stat.S_ISLNK(info.st_mode)and not getattr(info,'st_file_attributes',0)&0x400,15)

    def _read(self,path,cap=1024*1024):
        self._plain(path);before=path.stat()
        def identity(info):
            require(stat.S_ISREG(info.st_mode)and info.st_nlink==1,15)
            # On Windows CPython path stat can project creation time as ctime,
            # while fstat reports ChangeTime. Compare creation across views
            # and keep each view's own ctime invariant throughout the read.
            stamp=info.st_birthtime_ns if os.name=='nt' else info.st_ctime_ns
            return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,stamp
        def unchanged(current,original):
            return identity(current)==identity(original)and current.st_ctime_ns==original.st_ctime_ns
        require(stat.S_ISREG(before.st_mode)and before.st_nlink==1 and 0<before.st_size<=cap,15)
        with path.open('rb')as stream:
            held=os.fstat(stream.fileno());require(identity(held)==identity(before),15)
            raw=stream.read(cap+1);require(unchanged(os.fstat(stream.fileno()),held),15)
        require(len(raw)==before.st_size and unchanged(path.stat(),before),15)
        return raw

    def _git(self,args):
        env={'PATH':self.observed.get('PATH',''),'GIT_CONFIG_GLOBAL':os.devnull,
             'GIT_CONFIG_NOSYSTEM':'1','GIT_NO_LAZY_FETCH':'1'}
        require(type(env['PATH'])is str and env['PATH'],15)
        if sys.platform=='win32':
            env['SystemRoot']=self.observed.get('SystemRoot')
            require(type(env['SystemRoot'])is str and env['SystemRoot'],15)
        result=self.runner(['git','--no-replace-objects','-C',str(self.root),*args],env=env,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        require(result.returncode==0 and type(result.stdout)is bytes and len(result.stdout)<=2*1024*1024,15)
        return result.stdout

    def caller(self):
        same=lambda path:os.path.normcase(str(Path(path).resolve()))
        require(same(os.fsdecode(self._git(['rev-parse','--show-toplevel']).strip()))==same(self.root),15)
        require(self._git(['rev-parse','HEAD']).strip()==self.expected.encode(),15)
        require(self._git(['status','--porcelain=v1','-z','--untracked-files=normal'])==b'',15)

    def admit(self):
        try:
            self._plain(self.file)
            require(self.file.name=='engine_factory_control.py'and self.file.parent==self.root/'suite/e2e',15)
            self.caller()
            raw=self._git(['ls-tree','-r','-z',self.expected,'--','suite'])
            for entry in raw.split(b'\0'):
                if not entry:continue
                metadata,name=entry.split(b'\t');mode,kind,digest=metadata.split(b' ');name=name.decode('utf-8')
                require(name.startswith('suite/')and '\\'not in name and all(p not in('','.','..')for p in name.split('/'))
                    and name not in self.tracked,15)
                if kind==b'blob'and mode in(b'100644',b'100755'):
                    require(re.fullmatch(b'[0-9a-f]{40}',digest),15);self.tracked[name]=digest
            self.checked(self.file)
            path=self.file.with_name('engine_factory_control.baseline.json');data=self.checked(path)
            require(hashlib.sha256(data).hexdigest()==BASELINE_SHA,15)
            self.baseline=json.loads(data)
            require(self.baseline['sourceCommit']==BASELINE and len(self.baseline['sourceFiles'])==13,15)
            self.module_names={Path(name).stem:name for name in self.baseline['sourceFiles']
                if name!='suite/source_contracts.py'and '/scripts/'not in name}
            self.module_names['suite.source_contracts']='suite/source_contracts.py'
            self.verify_helpers();self.factory_method_ast()
            return self
        except (OSError,UnicodeError,ValueError,TypeError,KeyError):raise Rejected(15)from None

    def checked(self,path):
        path=Path(path).absolute();require(path.is_relative_to(self.root),15)
        name=path.relative_to(self.root).as_posix()
        require(all(part not in ('','.','..')for part in name.split('/'))and name in self.tracked,15)
        raw=self._read(path)
        require(hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest().encode()==self.tracked[name],15)
        return raw

    def verify_helpers(self):
        for name,pin in self.baseline['sourceFiles'].items():
            raw=self.checked(self.root/name)
            require(len(raw)==pin['bytes']and hashlib.sha256(raw).hexdigest()==pin['sha256'],15)
            self.raw[name]=raw
        return self.root

    def factory_method_ast(self):
        source=self.raw['suite/e2e/engine_smoke.py'];tree=ast.parse(source)
        engine=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='Engine')
        method=next(n for n in engine.body if isinstance(n,ast.FunctionDef)and n.name=='load')
        require(ast_hash(method)==self.baseline['factoryContract']['originalMethodAstSha256'],15)
        self._verified_factory_node = method
        return method

    def binding_proof(self,binding):
        words=lambda value:[int(value[i:i+8],16)for i in range(0,len(value),8)]
        require(type(binding)is dict and binding['source']==self.expected and binding['sourceWords']==words(self.expected)
            and type(binding['runtimeWords'])is list and len(binding['runtimeWords'])==8
            and all(uint(v)for v in binding['runtimeWords'])and uint(binding['run'],2**64)and binding['run']>0,16)
        return dict(schemaVersion=1,kindCode=KIND,diagnosticOnly=1,authority=0,acceptanceEligible=0,
            actualCallerSourceWords=words(self.expected),baselineSourceWords=words(BASELINE),
            baselineHelperCount=13,baselineCompatibilityMatched=1,originalFactoryAstMatched=1,
            runtimeFingerprintWords=binding['runtimeWords'],runId=binding['run'],sourceQualified=0)

    def _spec(self,name,path):
        require(self.active,15)
        context=self;raw=self.checked(path);relative=Path(path).relative_to(self.root).as_posix()
        if relative in self.baseline['sourceFiles']:
            pin=self.baseline['sourceFiles'][relative]
            require(len(raw)==pin['bytes']and hashlib.sha256(raw).hexdigest()==pin['sha256'],15)
        class Loader(importlib.abc.Loader):
            def create_module(self,spec):return None
            def is_package(self,fullname):return Path(path).name=='__init__.py'
            def exec_module(self,module):
                previous=sys.modules.get(name)
                require(previous is None or previous is module or previous is context.loaded.get(name),15)
                sys.modules[name]=module
                context.loaded[name]=module;module.__file__=str(path)
                exec(compile(raw,str(path),'exec',optimize=0),module.__dict__)
                if relative=='suite/e2e/engine_smoke.py':
                    context.factory_callables[name]=(module.Engine,module.Engine.load,module.Engine.load.__code__,
                        copy.deepcopy(module.FACTORIES))
        return self._original_spec(name,str(path),loader=Loader())

    def load_file(self,name,path):
        require(self.active,15)
        if name in self.loaded:return self.loaded[name]
        require(name not in sys.modules,15)
        spec=self._spec(name,Path(path));module=importlib.util.module_from_spec(spec);sys.modules[name]=module
        spec.loader.exec_module(module);return module

    @contextlib.contextmanager
    def imports(self):
        context=self;before_path=list(sys.path);self._original_spec=importlib.util.spec_from_file_location
        require(all(name not in sys.modules for name in self.module_names),15)
        require(not any(name=='suite'or name.startswith('suite.')for name in sys.modules),15)
        class Finder(importlib.abc.MetaPathFinder):
            def find_spec(self,fullname,path=None,target=None):
                relative=context.module_names.get(fullname)
                if relative:return context._spec(fullname,context.root/relative)
                worker='suite/worker/'+fullname+'.py'
                if '.'not in fullname and worker in context.tracked:return context._spec(fullname,context.root/worker)
                spec=importlib.machinery.PathFinder.find_spec(fullname,path)
                if spec and spec.origin and spec.origin.endswith('.py'):
                    source=Path(spec.origin).absolute()
                    if source.is_relative_to(context.root/'suite'):return context._spec(fullname,source)
                return None
        def source_spec(name,location,*args,**kwargs):
            if location is not None:
                path=Path(location).absolute()
                if path.suffix=='.py'and path.is_relative_to(context.root/'suite'):return context._spec(name,path)
            return self._original_spec(name,location,*args,**kwargs)
        finder=Finder();self.active=True;sys.meta_path.insert(0,finder);importlib.util.spec_from_file_location=source_spec
        sys.path[:0]=[str(self.root),str(self.root/'suite/e2e'),str(self.root/'suite/worker')]
        try:yield self
        finally:
            importlib.util.spec_from_file_location=self._original_spec
            sys.meta_path[:]=[item for item in sys.meta_path if item is not finder];sys.path[:]=before_path
            for name,module in self.loaded.items():
                if sys.modules.get(name)is module:sys.modules.pop(name)
            self.active=False

    def backend(self):
        module=self.load_file('factory_existing_service',self.root/'suite/e2e/engine_service_init_diagnostic.py')
        require(module.ROOT.resolve()==self.root.resolve(),15)
        tree=ast.parse(self.raw['suite/e2e/engine_service_init_diagnostic.py'])
        owner=copy.deepcopy(next(n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='owner'))
        require(ast_hash(owner)==self.baseline['ownerContract']['originalAstSha256'],15)
        calls=[n for n in ast.walk(owner)if isinstance(n,ast.Call)and isinstance(n.func,ast.Attribute)and n.func.attr=='_capture_members']
        require(len(calls)==1 and len(calls[0].args)==1 and isinstance(calls[0].args[0],ast.Constant),15)
        calls[0].args[0].value='direct-factory-diagnostic-boundary'
        require(ast_hash(owner)==self.baseline['ownerContract']['adaptedAstSha256'],15)
        exec(compile(ast.Module(body=[owner],type_ignores=[]),str(self.root/'suite/e2e/engine_service_init_diagnostic.py'),'exec',optimize=0),module.__dict__)
        return module

def source_pins():
    require(_context is not None,15);_context.verify_helpers();return _context.baseline

def verify_root_files(root):
    require(_context is not None and Path(root).resolve()==_context.root.resolve(),15)
    return _context.verify_helpers()

def _verified_loader(engine):
    require(_context is not None,20)
    _context.factory_method_ast()
    module=_context.load_file('engine_smoke',_context.root/'suite/e2e/engine_smoke.py')
    engine_type,method,body,factories=_context.factory_callables['engine_smoke']
    require(type(engine)is module.Engine is engine_type and engine.load.__func__ is method
        and module.Engine.load is method and method.__code__ is body and module.FACTORIES==factories,15)
    return method,factories


def factory_rpc(engine,code):
    require(type(code)is int and code in CASES and _context is not None,20)
    method,factories=_verified_loader(engine)
    return method(engine,factories[{1:'writer',4:'draw',5:'math'}[code]])

class Rejected(Exception):
    def __init__(self, code=10): self.code = int(code); super().__init__(self.code)

def require(value, code=10):
    if not value: raise Rejected(code)


def uint(value, limit=2**32): return type(value) is int and 0 <= value < limit


def error_code(backend, error):
    return error.code if type(error) is Rejected else backend.exception_code(error)


def empty_boundary():
    return dict(known=0, selectionCode=0, apiCode=0, waitBeforeKnown=0, waitBefore=0,
        exitApiSucceededKnown=0, exitApiSucceeded=0, exitCodeKnown=0, exitCode=0,
        waitAfterKnown=0, waitAfter=0, stateReadsAtomic=0, acceptanceEligible=0,
        sourceReportedOnly=1, originalMatchKnown=0, originalMatches=0)


def boundary(engine, original):
    out = empty_boundary(); value = engine.cleanup_evidence.get('factoryLoadFailure')
    keys = {'schemaVersion', 'rpcBoundaryCode', 'selectionCode', 'acceptanceEligible',
        'stateReadsAtomic', 'pid', 'creationTime', 'handleValue', 'apiCode', 'waitBefore',
        'exitApiSucceeded', 'exitCode', 'waitAfter'}
    if type(value) is not dict or set(value) != keys: return out
    if type(value['schemaVersion']) is not int or value['schemaVersion'] != 1 \
            or type(value['rpcBoundaryCode']) is not int or value['rpcBoundaryCode'] != 1 \
            or value['stateReadsAtomic'] is not False or value['acceptanceEligible'] is not False: return out
    if type(value['selectionCode']) is not int or value['selectionCode'] not in (0, 1, 2) \
            or type(value['apiCode']) is not int or value['apiCode'] not in (0, 1, 2, 3): return out
    out.update(known=1, selectionCode=value['selectionCode'], apiCode=value['apiCode'])
    identity = tuple(value[k] for k in ('pid', 'creationTime', 'handleValue'))
    if value['selectionCode'] == 1 and type(original) is tuple and len(original) == 3 \
            and all(type(v) is int and v > 0 for v in identity):
        out.update(originalMatchKnown=1, originalMatches=int(identity == original))
    for key in ('waitBefore', 'exitCode', 'waitAfter'):
        if uint(value[key]): out[key+'Known'] = 1; out[key] = value[key]
    if type(value['exitApiSucceeded']) is bool:
        out.update(exitApiSucceededKnown=1, exitApiSucceeded=int(value['exitApiSucceeded']))
    return out


def empty_case(code):
    require(type(code) is int and code in CASES, 20)
    return dict(schemaVersion=1, kindCode=KIND, moduleCode=code, diagnosticOnly=1,
        acceptanceEligible=0, sourceQualified=0, operationCode=0,
        immediateJobKnown=0, immediateJobMatched=0, intentMask=0,
        attemptKnownMask=0, attemptedMask=0, returnedMask=0,
        generationBeforeMask=0, generationAfterMask=0, documentReturned=0,
        primaryErrorCode=0, factoryErrorCode=0, ownerErrorCode=0,
        componentErrorCode=0, engineErrorCode=0, engineErrorsKnown=0, engineErrorCount=0,
        engineRetired=0, engineGraceful=0, forcedTerminationKnown=0, forcedTermination=0,
        jobEmptyKnown=0, jobEmpty=0, launcherExitKnown=0, launcherExit=0,
        emissionFault=0, factoryBoundary=empty_boundary())


def validate_case(row, code):
    template = empty_case(code)
    require(type(row) is dict and row.keys() == template.keys())
    require(type(row['factoryBoundary']) is dict and row['factoryBoundary'].keys() == empty_boundary().keys())
    require(all(uint(v) for k, v in row.items() if k != 'factoryBoundary'))
    require(all(uint(v) for v in row['factoryBoundary'].values()))
    require(row['schemaVersion'] == 1 and row['kindCode'] == KIND and row['moduleCode'] == code
        and row['diagnosticOnly'] == 1 and row['acceptanceEligible'] == row['sourceQualified'] == 0)
    require(row['operationCode'] <= 8 and all(row[k] <= 7 for k in
        ('intentMask', 'attemptKnownMask', 'attemptedMask', 'returnedMask')))
    require(not row['returnedMask'] & ~row['attemptedMask']
        and not row['attemptedMask'] & ~row['attemptKnownMask']
        and not row['attemptKnownMask'] & ~row['intentMask'])
    require(row['generationBeforeMask'] in (0, 1) and row['generationAfterMask'] in (0, 1)
        and not row['generationBeforeMask'] & ~row['intentMask']
        and not row['generationAfterMask'] & ~row['returnedMask'])
    flags = ('immediateJobKnown', 'immediateJobMatched', 'documentReturned', 'engineErrorsKnown',
        'engineRetired', 'engineGraceful', 'forcedTerminationKnown', 'forcedTermination',
        'jobEmptyKnown', 'jobEmpty', 'launcherExitKnown', 'emissionFault')
    require(all(row[k] in (0, 1) for k in flags) and row['engineErrorCount'] <= 64)
    require(row['immediateJobMatched'] <= row['immediateJobKnown']
        and (row['engineErrorsKnown'] or row['engineErrorCount'] == 0)
        and (row['launcherExitKnown'] or row['launcherExit'] == 0))
    require(not row['engineRetired'] or (row['forcedTerminationKnown'] == row['jobEmptyKnown']
        == row['jobEmpty'] == row['launcherExitKnown'] == 1
        and row['forcedTermination'] == row['launcherExit'] == 0))
    require(not row['engineGraceful'] or (row['engineRetired'] == row['engineErrorsKnown'] == 1
        and row['engineErrorCount'] == 0))
    require(all(row[k] in tuple(range(22))+(99,) for k in
        ('primaryErrorCode', 'factoryErrorCode', 'ownerErrorCode', 'componentErrorCode', 'engineErrorCode')))
    b = row['factoryBoundary']
    require(b['stateReadsAtomic'] == b['acceptanceEligible'] == 0 and b['sourceReportedOnly'] == 1
        and b['selectionCode'] <= 2 and b['apiCode'] <= 3)
    require(all(b[k] in (0, 1) for k in ('known', 'waitBeforeKnown', 'exitApiSucceededKnown',
        'exitApiSucceeded', 'exitCodeKnown', 'waitAfterKnown', 'originalMatchKnown', 'originalMatches')))
    require(b['originalMatches'] <= b['originalMatchKnown'])
    require(all(b[k+'Known'] or b[k] == 0 for k in ('waitBefore', 'exitCode', 'waitAfter')))
    return row


def observe(engine, code, emit, *, check=lambda: None, containment=None, backend=None):
    require(backend is not None, 20)
    row = empty_case(code); document = None; original = None
    def publish():
        try: emit(copy.deepcopy(row))
        except BaseException: row['emissionFault'] = 1
    def action_check():
        check(); require(row['emissionFault'] == 0)
    def guard():
        try: action_check(); backend.owner(engine, original); action_check()
        except BaseException as error:
            row['ownerErrorCode'] = error_code(backend, error); raise
    try:
        row['operationCode'] = 1; publish(); action_check()
        matched = (containment or backend.immediate_job)()
        require(type(matched) is bool, 21)
        row.update(immediateJobKnown=1, immediateJobMatched=int(matched)); publish()
        require(matched, 21)
        row['operationCode'] = 2; publish(); action_check(); engine.start(); action_check()
        row['operationCode'] = 3; publish(); action_check(); engine.acquire_fixture_lifetime(); action_check()
        row['operationCode'] = 4; original = backend.owner(engine); publish()
        row['operationCode'] = 5; row['intentMask'] |= FACTORY_RPC; guard()
        row['generationBeforeMask'] |= FACTORY_RPC; publish(); guard()
        row['attemptedMask'] |= FACTORY_RPC
        try:
            document = factory_rpc(engine, code)
            row['returnedMask'] |= FACTORY_RPC; row['documentReturned'] = 1
        except BaseException as error:
            row['factoryErrorCode'] = error_code(backend, error)
            row['factoryBoundary'] = boundary(engine, original)
            raise
        finally: row['attemptKnownMask'] |= FACTORY_RPC; publish()
        guard(); row['generationAfterMask'] |= FACTORY_RPC; publish()
    except BaseException as error:
        row['primaryErrorCode'] = error_code(backend, error) or 99
    finally:
        # 정리는 actionDeadline으로 막지 않는다. 기존 reserve/actor retirement가 담당한다.
        if document is not None:
            row['operationCode'] = 6; row['intentMask'] |= DOCUMENT_CLOSE; publish()
            try:
                row['attemptedMask'] |= DOCUMENT_CLOSE; engine.close_document(document)
                row['returnedMask'] |= DOCUMENT_CLOSE
            except BaseException as error: row['componentErrorCode'] = error_code(backend, error)
            row['attemptKnownMask'] |= DOCUMENT_CLOSE; publish()
        row['operationCode'] = 7; row['intentMask'] |= ENGINE_CLEANUP; publish()
        try:
            row['attemptedMask'] |= ENGINE_CLEANUP; engine.cleanup(); row['returnedMask'] |= ENGINE_CLEANUP
            proof = engine.cleanup_evidence; errors = proof.get('errors')
            require(type(errors) is list and len(errors) <= 64)
            row.update(engineErrorsKnown=1, engineErrorCount=len(errors))
            if errors:
                require(all(type(v) is dict for v in errors))
                row['engineErrorCode'] = backend.error_type_code(errors[0].get('type'))
            for key, prefix in (('forcedTermination', 'forcedTermination'), ('jobEmptyVerified', 'jobEmpty')):
                if type(proof.get(key)) is bool: row[prefix+'Known'] = 1; row[prefix] = int(proof[key])
            if uint(proof.get('launcherExitCode')): row.update(launcherExitKnown=1, launcherExit=proof['launcherExitCode'])
            row['engineRetired'] = backend.retired_engine(engine)
            row['engineGraceful'] = int(proof.get('gracefulQualified') is True)
        except BaseException as error: row['engineErrorCode'] = error_code(backend, error)
        row['attemptKnownMask'] |= ENGINE_CLEANUP; row['operationCode'] = 8; publish()
    return validate_case(row, code)


def base_report(binding=None):
    return dict(schemaVersion=1, kindCode=KIND, diagnosticOnly=1, authority=0, acceptanceEligible=0,
        sourceQualified=0, guiVerified=0, fullEngineQualified=0, architectureCode=2,
        runId=binding['run'] if binding else 0, runAttempt=1 if binding else 0,
        sourceCommitWords=binding['sourceWords'] if binding else [0]*5,
        runtimeFingerprintWords=binding['runtimeWords'] if binding else [0]*8,
        wallClockHardBounded=0, caseLimitSeconds=CASE_SECONDS, cleanupReserveSeconds=RESERVE_SECONDS,
        observationCompleted=0, bindingVerified=int(binding is not None), bindingStable=0,
        fullRuntimeBeforeMatched=int(binding is not None), fullRuntimeAfterMatched=0,
        stopCode=0, cases=[], actors=[])


def collect(binding, *, launch, retire, read_case, verify, finalize, clock=time.monotonic, backend=None):
    require(backend is not None, 20); report = base_report(binding)
    for code in CASES:
        try:
            verify(); started = clock(); end = started+CASE_SECONDS
            actor = launch(code, end-RESERVE_SECONDS, end)
            owned = retire(actor, end-RESERVE_SECONDS, end)
            state = backend.actor_record(code, owned); report['actors'].append(state)
            safe = backend.natural_actor(owned)
            try:
                row = validate_case(read_case(code), code); report['cases'].append(row)
                state.update(caseRecordKnown=1, caseRecordFinal=int(safe and row['operationCode'] == 8))
            except BaseException:
                if safe: raise
            require(safe, 17); verify()
            require(row['operationCode'] == 8 and row['engineRetired'] == 1
                and row['immediateJobKnown'] == row['immediateJobMatched'] == 1
                and row['emissionFault'] == 0, 18)
            require(row['primaryErrorCode'] in (0, 1, 2, 3, 4, 11, 12), row['primaryErrorCode'])
            require(row['ownerErrorCode'] == 0, row['ownerErrorCode'])
            require(row['componentErrorCode'] != 99 and row['engineErrorCode'] != 99, 99)
            require(row['generationBeforeMask'] & FACTORY_RPC and row['intentMask'] & FACTORY_RPC, 18)
            require(row['primaryErrorCode'] != 0 or (row['returnedMask'] == 7
                and row['generationBeforeMask'] == row['generationAfterMask'] == 1), 18)
        except BaseException as error:
            report['stopCode'] = error_code(backend, error)
            if report['stopCode'] in (15, 16): report['bindingStable'] = 0
            break
    else:
        try: finalize(); report.update(fullRuntimeAfterMatched=1, bindingStable=1, observationCompleted=1)
        except BaseException as error: report.update(stopCode=error_code(backend, error), bindingStable=0)
    return report


def validate_report(report):
    require(type(report) is dict and report.keys() == base_report().keys())
    for key in ('sourceCommitWords', 'runtimeFingerprintWords'):
        require(type(report[key]) is list and len(report[key]) == (5 if key == 'sourceCommitWords' else 8)
            and all(uint(v) for v in report[key]))
    require(uint(report['runId'], 2**64))
    require(all(uint(v) for k, v in report.items() if k not in
        ('sourceCommitWords', 'runtimeFingerprintWords', 'runId', 'cases', 'actors')))
    require(report['schemaVersion'] == 1 and report['kindCode'] == KIND and report['architectureCode'] == 2
        and report['caseLimitSeconds'] == CASE_SECONDS and report['cleanupReserveSeconds'] == RESERVE_SECONDS)
    require(report['diagnosticOnly'] == 1 and all(report[k] == 0 for k in
        ('authority', 'acceptanceEligible', 'sourceQualified', 'guiVerified', 'fullEngineQualified', 'wallClockHardBounded')))
    require(type(report['cases']) is list and type(report['actors']) is list
        and len(report['cases']) <= len(report['actors']) <= len(CASES))
    for row, code in zip(report['cases'], CASES): validate_case(row, code)
    actor_keys = {'moduleCode', 'naturalRetirementProved', 'terminationRequested', 'terminationReturnedCode',
        'timedOutCode', 'deathProvedCode', 'handlesReleasedCode', 'exitCodeKnown', 'exitCode',
        'errorCountKnown', 'errorCount', 'caseRecordKnown', 'caseRecordFinal'}
    for row, code in zip(report['actors'], CASES):
        require(type(row) is dict and set(row) == actor_keys and row['moduleCode'] == code and all(uint(v) for v in row.values()))
        require(all(row[k] in (0, 1) for k in ('naturalRetirementProved', 'terminationRequested',
            'exitCodeKnown', 'errorCountKnown', 'caseRecordKnown', 'caseRecordFinal')))
        require(all(row[k] in (0, 1, 2) for k in ('terminationReturnedCode', 'timedOutCode', 'deathProvedCode', 'handlesReleasedCode')))
        require(row['errorCount'] <= 64 and (row['errorCountKnown'] or row['errorCount'] == 0)
            and (row['exitCodeKnown'] or row['exitCode'] == 0)
            and row['caseRecordFinal'] <= row['caseRecordKnown'] and row['caseRecordFinal'] <= row['naturalRetirementProved'])
    require(report['stopCode'] in tuple(range(22))+(99,))
    require(all(report[k] in (0, 1) for k in ('observationCompleted', 'bindingVerified', 'bindingStable',
        'fullRuntimeBeforeMatched', 'fullRuntimeAfterMatched')))
    require(report['runAttempt'] == report['bindingVerified'] and (report['runId'] > 0 if report['bindingVerified'] else report['runId'] == 0))
    require(not report['observationCompleted'] or (len(report['cases']) == len(CASES) and report['stopCode'] == 0
        and report['bindingVerified'] == report['bindingStable'] == report['fullRuntimeBeforeMatched'] == report['fullRuntimeAfterMatched'] == 1))
    return report


def writer_sample():
    """A single unformatted paragraph with no external resources."""
    target = BytesIO()
    media = 'application/vnd.oasis.opendocument.text'
    manifest = ('<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{media}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                '</manifest:manifest>')
    body = ('<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
            '<office:body><office:text><text:p>Engine-OpenGeul-writer 한글</text:p>'
            '</office:text></office:body></office:document-content>')
    with ZipFile(target, 'w') as z:
        for name, value in (('mimetype',media),('META-INF/manifest.xml',manifest),('content.xml',body)):
            entry = ZipInfo(name)
            entry.create_system = 0
            z.writestr(entry, value.encode('utf-8'))
    return target.getvalue()


def _writer_input():
    return OUTPUT_ROOT / 'runtime-private' / 'writer-file' / 'probe.odt'


def _verify_writer_input():
    require(_context is not None, 15)
    # No caller-supplied path or bytes. Never open the stock runner's files.
    path = _writer_input()
    raw = _context._read(path, 1024)
    require(raw == writer_sample() and hashlib.sha256(raw).hexdigest() ==
            '7e7281df8ff7250353e2aeb551b4346e81a0aed4bbf951d171b1ef43beb32b73', 15)
    return path


def writer_file_rpc(engine, entered):
    method, _ = _verified_loader(engine)
    url = _verify_writer_input().as_uri()
    entered()  # Engine.load entry only. No claim of an observed UNO dispatch.
    return method(engine, url)


def _writer_load_site(error):
    """Pinned Python statement only. Even 3 does not prove a server-side call."""
    try:
        cls, method, body, _ = _context.factory_callables['engine_smoke']
        node = _context._verified_factory_node
        pin = _context.baseline['factoryContract']
        if not (_context.active and _context.loaded['engine_smoke'].Engine is cls
                and cls.load is method and method.__code__ is body
                and node.lineno == body.co_firstlineno == pin['sourceFirstLine']
                and node.end_lineno == pin['sourceLastLine'] and ast_hash(node) == pin['originalMethodAstSha256']):
            return 0
        props, getter, attempt = node.body[1:4]
        call, = attempt.body
        if not (props.end_lineno < getter.lineno == getter.end_lineno < call.lineno == call.end_lineno
                and ast_hash(props.value.args[0].generators[0].iter) == pin['propsAstSha256']
                and ast_hash(call.value) == pin['rpcAstSha256']):
            return 0
        # No exception formatting, traceback text, locals, arguments or other frames' lines.
        tb = BaseException.__traceback__.__get__(error, BaseException)
        for code in (writer_file_trial.__code__, writer_file_rpc.__code__, body):
            if tb is None or tb.tb_frame.f_code is not code:
                return 0
            if code is body:
                line = tb.tb_lineno
            tb = tb.tb_next
        for _ in range(13):  # At most 16 frames, including the required prefix.
            if tb is None: break
            if tb.tb_frame.f_code is body: return 0
            tb = tb.tb_next
        if tb is not None: return 0
        if props.lineno <= line <= props.end_lineno: return 1
        if line == getter.lineno: return 2
        if line == call.lineno: return 3
    except BaseException:
        pass
    return 0


def _trial_row():
    return dict(schemaVersion=1, kindCode=35, diagnosticOnly=1, authority=0,
                acceptanceEligible=0, observationComplete=0, contained=0, fileVerified=0,
                ownerBefore=0, rpcAttempted=0, documentReturned=0, rpcErrorCode=0,
                ownerAfter=0, contentMatched=0, closed=0, errorCode=0, closeErrorCode=0,
                cleanupErrorCode=0, engineRetired=0, engineGraceful=0, engineErrorsKnown=0,
                engineErrorCount=0, inputUnchanged=0, loadSiteCode=0)


def _trial_complete(row):
    if not all(row[k] == 1 for k in ('contained', 'fileVerified', 'ownerBefore', 'rpcAttempted',
                                      'engineRetired', 'engineGraceful', 'engineErrorsKnown', 'inputUnchanged')):
        return False
    if any(row[k] for k in ('errorCode', 'closeErrorCode', 'cleanupErrorCode', 'engineErrorCount')):
        return False
    if row['documentReturned']:
        return not row['rpcErrorCode'] and row['ownerAfter'] == row['contentMatched'] == row['closed'] == 1
    return row['rpcErrorCode'] in (1, 2, 3, 4) and not any(
        row[k] for k in ('ownerAfter', 'contentMatched', 'closed'))


def _validate_trial(row):
    template = _trial_row()
    require(type(row) is dict and row.keys() == template.keys())
    for key, value in row.items():
        require(type(value) is int)
        if key in ('schemaVersion','kindCode','diagnosticOnly','authority','acceptanceEligible'):
            require(value == template[key])
        elif key == 'loadSiteCode':
            require(value in (0, 1, 2, 3))
        elif key == 'engineErrorCount':
            require(0 <= value <= 64 and (not value or row['engineErrorsKnown'] == 1))
        elif key.endswith('ErrorCode') or key == 'errorCode':
            require(value in (*range(22), 99))
        else:
            require(value in (0, 1))
    require(row['contentMatched'] <= row['ownerAfter'] <= row['documentReturned'] <=
            row['rpcAttempted'] <= row['ownerBefore'] <= row['fileVerified'] <= row['contained'])
    require(row['closed'] <= row['documentReturned'] and row['inputUnchanged'] <= row['fileVerified'])
    require(not row['rpcErrorCode'] or (row['rpcAttempted'] and not row['documentReturned']))
    require(not row['loadSiteCode'] or (row['rpcErrorCode'] in (1, 2, 3, 4)
            and row['inputUnchanged'] and row['engineRetired'] and not row['errorCode']))
    require(row['observationComplete'] == int(_trial_complete(row)))
    return row


def writer_file_trial(engine, backend, *, check, containment):
    """One separate actor using the original load contract and a fixed file URI."""
    row = _trial_row()
    site = 0
    document = None
    path = _writer_input()
    try:
        check()
        require(containment() is True, 21)
        row['contained'] = 1
        _context._plain(path.parent)
        with path.open('xb') as stream:
            stream.write(writer_sample())
        _verify_writer_input()
        row['fileVerified'] = 1
        check()
        engine.start()
        check()
        engine.acquire_fixture_lifetime()
        check()
        original = backend.owner(engine)
        check()
        backend.owner(engine, original)
        check()
        def entered():
            check()
            row['rpcAttempted'] = 1
        row['ownerBefore'] = 1
        try:
            document = writer_file_rpc(engine, entered)
        except BaseException as error:
            if not row['rpcAttempted']:
                raise
            row['rpcErrorCode'] = error_code(backend, error) or 99
            if row['rpcErrorCode'] in (1, 2, 3, 4):
                site = _writer_load_site(error)
        else:
            require(document is not None, 11)
            row['documentReturned'] = 1
            check()
            backend.owner(engine, original)
            check()
            row['ownerAfter'] = 1
            require(document.supportsService('com.sun.star.text.TextDocument') is True, 11)
            check()
            require(document.getText().getString() == 'Engine-OpenGeul-writer 한글', 11)
            check()
            backend.owner(engine, original)
            check()
            row['contentMatched'] = 1
    except BaseException as error:
        row['errorCode'] = error_code(backend, error) or 99
    finally:
        if document is not None:
            try:
                engine.close_document(document)
                row['closed'] = 1
            except BaseException as error:
                row['closeErrorCode'] = error_code(backend, error) or 99
        try:
            engine.cleanup()
            row['engineRetired'] = backend.retired_engine(engine)
            proof = engine.cleanup_evidence
            row['engineGraceful'] = int(proof.get('gracefulQualified') is True)
            errors = proof.get('errors')
            require(type(errors) is list and len(errors) <= 64 and all(type(e) is dict for e in errors), 18)
            row.update(engineErrorsKnown=1, engineErrorCount=len(errors))
            if errors:
                row['cleanupErrorCode'] = backend.error_type_code(errors[0].get('type')) or 99
            elif not row['engineGraceful']:
                row['cleanupErrorCode'] = 18
        except BaseException as error:
            row['cleanupErrorCode'] = error_code(backend, error) or 99
        if row['fileVerified']:
            try:
                _verify_writer_input()
                row['inputUnchanged'] = 1
                if row['engineRetired'] and not row['errorCode']:
                    row['loadSiteCode'] = site
            except Exception:
                pass
    row['observationComplete'] = int(_trial_complete(row))
    return _validate_trial(row)


def writer_file_eligible(report):
    # Only after all original actors completed, with a retained engine match
    # for Writer's factory RPC failure. Never use this as a recovery route.
    if not validate_report(report)['observationCompleted']:
        return False
    for row, actor in zip(report['cases'], report['actors']):
        if not (row['operationCode'] == 8 and row['immediateJobMatched'] == row['engineRetired'] == 1
                and row['generationBeforeMask'] == 1 and row['emissionFault'] == row['ownerErrorCode'] == 0
                and actor['naturalRetirementProved'] == actor['caseRecordFinal'] == 1
                and actor['handlesReleasedCode'] == actor['deathProvedCode'] == 2
                and actor['timedOutCode'] == 1 and actor['terminationRequested'] == 0
                and actor['errorCountKnown'] == actor['exitCodeKnown'] == 1
                and actor['errorCount'] == actor['exitCode'] == 0):
            return False
    first = report['cases'][0]
    boundary = first['factoryBoundary']
    return (first['moduleCode'] == 1 and first['primaryErrorCode'] == first['factoryErrorCode'] == 1
            and first['intentMask'] == first['attemptKnownMask'] == first['attemptedMask'] == 5
            and first['returnedMask'] == 4 and first['documentReturned'] == 0
            and boundary['known'] == boundary['selectionCode'] == 1 and boundary['apiCode'] == 3
            and boundary['originalMatchKnown'] == boundary['originalMatches'] == 1)


def compare_writer_file(report, backend, launch, retire, read, check, finalize, *, clock=time.monotonic):
    require(writer_file_eligible(report), 18)
    row = dict(schemaVersion=1,kindCode=35,diagnosticOnly=1,authority=0,acceptanceEligible=0,
               completed=0,actorRetired=0,runtimeRechecked=0,errorCode=0,trial=_trial_row())
    try:
        check()
        end = clock() + CASE_SECONDS
        actor = launch(1, end-RESERVE_SECONDS, end, writer_file=True)
        owned = retire(actor, end-RESERVE_SECONDS, end)
        require(backend.natural_actor(owned), 17)
        row['actorRetired'] = 1
        row['trial'] = _validate_trial(read())
        finalize()
        row['runtimeRechecked'] = 1
        require(row['trial']['observationComplete'] == 1, 18)
        row['completed'] = 1
    except BaseException as error:
        row['errorCode'] = error_code(backend, error) or 99
    return row


def check_prior_file(backend, digest, source, run):
    path = OUTPUT_ROOT / 'runtime-public' / 'receipt.numeric.json'
    record, raw = backend.read(path)
    require(type(digest) is str and hashlib.sha256(raw).hexdigest() == digest, 15)
    require(writer_file_eligible(record) and record['runId'] == run
            and record['sourceCommitWords'] == [int(source[i:i+8], 16) for i in range(0, 40, 8)], 15)


def publish_writer_control(report, backend, digest, launch, retire, check, finalize):
    if not writer_file_eligible(report):
        return None
    public = OUTPUT_ROOT / 'runtime-public'
    private = OUTPUT_ROOT / 'runtime-private' / 'writer-file'

    def read_trial():
        return backend.read(private / 'trial.json')[0]

    def bound():
        check()
        prior, raw = backend.read(public / 'receipt.numeric.json')
        require(prior == report and hashlib.sha256(raw).hexdigest() == digest, 15)
        check()

    def stable():
        finalize()
        bound()

    row = compare_writer_file(report, backend, launch, retire, read_trial, bound, stable)
    row.update(runId=report['runId'], runAttempt=report['runAttempt'],
               sourceCommitWords=report['sourceCommitWords'],
               runtimeFingerprintWords=report['runtimeFingerprintWords'],
               originalSha256Words=[int(digest[i:i+8], 16) for i in range(0, 64, 8)])
    backend.write(public / 'writer-file.numeric.json', row)
    return row


def _writer_model():
    path = FILE.with_name('engine_writer_model_control.py')
    _context.checked(path)
    return _context.load_file('factory_writer_model', path)


def publish_controls(report, backend, launch, retire, check, finalize):
    # Finalize V1 first. V1 authority, cases and exit status refer only to
    # those three actors. Missing writer-file evidence is always unknown.
    public = OUTPUT_ROOT / 'runtime-public'
    digest = backend.write(public / 'receipt.numeric.json', validate_report(report))

    def launch_file(code, action, end, *, writer_file):
        require(writer_file is True and code == 1, 20)
        return launch(code, action, end, prior_digest=digest)

    try:
        writer = publish_writer_control(report, backend, digest, launch_file, retire, check, finalize)
    except Exception:
        # A failed exclusive write must not retry or rewrite the V1 receipt.
        # The independent consumer requires a complete source-bound record.
        try:
            print('{"kindCode":35,"diagnosticOnly":1,"authority":0,"completed":0}', flush=True)
        except OSError:
            pass
    else:
        try:
            if writer is not None and writer['trial']['loadSiteCode'] == 3 and writer['trial']['rpcErrorCode'] == 1:
                _writer_model().publish(sys.modules[__name__], backend, report, digest,
                                        writer, launch, retire, check, finalize)
        except Exception:
            # Missing evidence is unknown. Never retry or replace either prior result.
            pass
    return report


def child(core,backend,path,digest,nonce):
    require=sys.modules[__name__].require
    require(sys.platform=='win32'and __debug__,21)
    require(path.is_absolute()and path.name=='request.json'and path.parent.parent==OUTPUT_ROOT/'runtime-private'
        and path.parent.name in('case-1','case-4','case-5','writer-file','writer-model'))
    request,raw=backend.read(path)
    require(type(digest)is str and hashlib.sha256(raw).hexdigest()==digest)
    model = path.parent.name == 'writer-model'
    writer_file = model or path.parent.name == 'writer-file'
    fields = {'suite','pins','source','run','moduleCode','deadline','actionDeadline','nonce'}
    if model:
        fields.add('writerSha256')
    require(type(request) is dict and set(request) == (fields | {'priorSha256'} if writer_file else fields))
    code=request['moduleCode'];end=request['deadline'];action=request['actionDeadline']
    require(type(code)is int and code in CASES and (code == 1 if writer_file else path.parent.name=='case-'+str(code))
        and type(nonce)is int and 0<nonce<2**128 and type(request['nonce'])is int and request['nonce']==nonce)
    # Match the parent's deadline calculation. On the same clock tick,
    # subtracting now from that deadline can round above CASE_SECONDS.
    now=time.monotonic()
    require(type(end)in(int,float)and math.isfinite(end)and type(action)in(int,float)
        and math.isfinite(action)and now<end<=now+CASE_SECONDS and action==end-RESERVE_SECONDS)
    require(request['source']==SOURCE and backend.source_pins()==request['pins'],15)
    backend.checkout(SOURCE);source_pins();verify_root_files(backend.ROOT)
    branding=backend.branding_module();branding.context(SOURCE,request['run']);suite=Path(request['suite'])
    require(suite==branding.adapter(branding.layout(request['run']),'U'),16)
    sequence=[0]
    def emit(row):
        validate_case(row,code);sequence[0]+=1;require(sequence[0]<=20)
        backend.write(path.parent/('%02d.json'%sequence[0]),row)
    def check():
        require(time.monotonic()<action,13);source_pins();verify_root_files(backend.ROOT)
        require(backend.source_pins()==request['pins'],15)
    from engine_smoke import Engine
    if model:
        _writer_model().child(core, backend, request, Engine(suite), check)
    elif writer_file:
        check()
        check_prior_file(backend, request['priorSha256'], SOURCE, request['run'])
        trial = writer_file_trial(Engine(suite), backend, check=check, containment=backend.immediate_job)
        backend.write(path.parent / 'trial.json', _validate_trial(trial))
    else:
        observe(Engine(suite),code,emit,check=check,backend=backend)
    source_pins();verify_root_files(backend.ROOT)
    require(backend.source_pins()==request['pins'],15)
    return 0


def controller(core,backend,run):
    require(sys.platform=='win32'and __debug__,21)
    started=time.monotonic();deadline=started+TOTAL_SECONDS
    binding,verify,verify_full=backend.admission(SOURCE,run)
    proof=_context.binding_proof(binding)
    work,public=OUTPUT_ROOT/'runtime-private',OUTPUT_ROOT/'runtime-public'
    from calc_early_cleanup import plain,await_actor
    require(not plain(OUTPUT_ROOT).exists());OUTPUT_ROOT.mkdir()
    require(not plain(work).exists()and not plain(public).exists());work.mkdir();public.mkdir()
    backend.write(public/'binding.numeric.json',proof)
    def checked():
        require(time.monotonic()<deadline,13);source_pins();verify_root_files(backend.ROOT)
        verify();require(time.monotonic()<deadline,13)
    def launch(code,action,end,*,prior_digest=None,writer_digest=None):
        writer_file = prior_digest is not None
        require(end<=deadline,13)
        require(not writer_file or code == 1, 20)
        model = writer_digest is not None
        require(not model or writer_file, 20)
        folder=work/('writer-model' if model else 'writer-file' if writer_file else 'case-'+str(code));folder.mkdir()
        request=dict(suite=str(binding['suite']),pins=binding['pins'],source=SOURCE,run=run,
            moduleCode=code,deadline=end,actionDeadline=action,nonce=uuid.uuid4().int)
        if writer_file:
            request['priorSha256'] = prior_digest
        if model:
            request['writerSha256'] = writer_digest
        path=folder/'request.json';digest=backend.write(path,request)
        from calc_failure_actor import ActorProcess
        executable,program,_=binding['python']
        return ActorProcess([str(executable),'-B',str(FILE),'--expected-source-commit',SOURCE,
            '--output-root',str(OUTPUT_ROOT),'--child-request',str(path),'--request-sha256',digest,
            '--request-nonce',str(request['nonce'])],program,
            environment=backend.python_environment(os.environ,binding['python']),without_console=True)
    def read_case(code):
        paths=sorted((work/('case-'+str(code))).glob('[0-9][0-9].json'))
        require(0<len(paths)<=20);return backend.read(paths[-1])[0]
    def finalized():checked();verify_full();require(time.monotonic()<deadline,13)
    report=collect(binding,launch=launch,retire=await_actor,read_case=read_case,
        verify=checked,finalize=finalized,backend=backend)
    return publish_controls(report, backend, launch, await_actor, checked, finalized)


class NumericParser(argparse.ArgumentParser):
    def error(self,message):raise Rejected(10)
    def exit(self,status=0,message=None):raise Rejected(10)


def main(argv=None):
    if ARMED is not True:return 1
    global SOURCE,OUTPUT_ROOT,_context
    backend=None
    try:
        require(sys.platform=='win32'and __debug__,21)
        parser=NumericParser(add_help=False)
        parser.add_argument('--expected-source-commit',required=True)
        parser.add_argument('--output-root',type=Path,required=True)
        parser.add_argument('--run-direct-factory-diagnostic',action='store_true');parser.add_argument('--run',type=int)
        parser.add_argument('--child-request',type=Path);parser.add_argument('--request-sha256')
        parser.add_argument('--request-nonce',type=int);args=parser.parse_args(argv)
        SOURCE=args.expected_source_commit
        _context=SourceContext(file=FILE,expected=SOURCE,observed=os.environ).admit()
        OUTPUT_ROOT=args.output_root.absolute()
        require(OUTPUT_ROOT==ROOT/'.work/suite-engine-factory-direct',15)
        with _context.imports():
            backend=_context.backend()
            if args.child_request:
                require(not args.run_direct_factory_diagnostic and args.run is None)
                return child(sys.modules[__name__],backend,args.child_request,args.request_sha256,args.request_nonce)
            require(args.run_direct_factory_diagnostic and type(args.run)is int and 0<args.run<2**64
                and args.request_sha256 is None and args.request_nonce is None)
            report=controller(sys.modules[__name__],backend,args.run)
        print(json.dumps(dict(schemaVersion=1,kindCode=KIND,diagnosticOnly=1,authority=0,
            acceptanceEligible=0,observationCompleted=report['observationCompleted'],stopCode=report['stopCode'])),flush=True)
        return 0 if report['observationCompleted']else 1
    except BaseException as error:
        code=error_code(backend,error)if backend is not None else(error.code if type(error)is Rejected else 99)
        print(json.dumps(dict(schemaVersion=1,kindCode=KIND,diagnosticOnly=1,authority=0,
            acceptanceEligible=0,observationCompleted=0,stopCode=code)),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
