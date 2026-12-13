"""Portable synthetic checks; no real Git admission, native actor or UNO RPC."""
import ast
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import py_compile
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REPO=Path(__file__).resolve().parents[2]
ENTRY=REPO/'suite/e2e/engine_factory_control.py'
BASELINE=ENTRY.with_name('engine_factory_control.baseline.json')
AST_PINS=Path(__file__).with_name('fixtures')/'engine_factory_control_ast.json'
CALLER='a'*40

def digest(raw):return hashlib.sha256(raw).hexdigest()
def ast_digest(node):
    options={'show_empty':True} if sys.version_info>=(3,13) else {}
    return digest(ast.dump(node,include_attributes=False,**options).encode())
def blob(raw):return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest().encode()
def nodes(raw):return {n.name:n for n in ast.parse(raw).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
def load_entry():
    module=types.ModuleType('synthetic_factory_portable');module.__file__=str(ENTRY)
    sys.modules[module.__name__]=module
    exec(compile(ENTRY.read_bytes(),str(ENTRY),'exec',optimize=0),module.__dict__)
    return module

class GetOnly:
    def __init__(self,sha=CALLER):self.sha=sha;self.names=[]
    def get(self,name,default=None):
        self.names.append(name);return {'GITHUB_SHA':self.sha,'PATH':'SYNTHETIC_PATH','SystemRoot':r'C:\Windows'}.get(name,default)
    def __iter__(self):raise RuntimeError('Environment iteration forbidden')
    def copy(self):raise RuntimeError('Environment copy forbidden')
    def __repr__(self):raise RuntimeError('Environment repr forbidden')

class GitOnly:
    def __init__(self,root):self.root=root;self.head=CALLER;self.dirty=b'';self.calls=0
    def __call__(self,argv,**kwargs):
        self.calls+=1
        names={'PATH','GIT_CONFIG_GLOBAL','GIT_CONFIG_NOSYSTEM','GIT_NO_LAZY_FETCH'}
        if sys.platform=='win32':names.add('SystemRoot')
        assert set(kwargs['env'])==names
        if argv[-1]=='--show-toplevel':raw=str(self.root).encode()+b'\n'
        elif argv[-1]=='HEAD':raw=self.head.encode()+b'\n'
        elif 'status'in argv:raw=self.dirty
        else:raise RuntimeError('Unexpected synthetic Git operation')
        return types.SimpleNamespace(returncode=0,stdout=raw,stderr=b'')

@contextlib.contextmanager
def uncached_sources(context):
    names=set(context.module_names)|{n for n in sys.modules if n=='suite'or n.startswith('suite.')}
    saved={n:sys.modules.pop(n)for n in names if n in sys.modules}
    try:yield
    finally:sys.modules.update(saved)

class Primary(Exception):pass

class EngineFixture:
    def __init__(self,failure=None,cleanup_failure=None):
        self.failure=failure;self.cleanup_failure=cleanup_failure;self.calls=[];self.cleaned=False
        self.document=object();self.cleanup_evidence=dict(errors=[],gracefulQualified=True,
            forcedTermination=False,jobEmptyVerified=True,launcherExitCode=0)
    def start(self):self.calls.append('start')
    def acquire_fixture_lifetime(self):self.calls.append('lease')
    def close_document(self,document):assert document is self.document;self.calls.append('close')
    def cleanup(self):
        self.calls.append('cleanup');self.cleaned=True
        if self.cleanup_failure:raise self.cleanup_failure
    def _observe_factory_load_failure(self):pass

class BackendFixture:
    def __init__(self,owner_fail=False):self.owner_fail=owner_fail;self.owner_calls=0
    def owner(self,engine,original=None):
        self.owner_calls+=1
        if self.owner_fail:raise ValueError(14)
        value=(31,41,51)
        if original is not None and original!=value:raise ValueError(14)
        return value
    def retired_engine(self,engine):assert engine.cleaned;return 1
    def exception_code(self,error):
        if type(error)is Primary:return 1
        if type(error)is ValueError and error.args and type(error.args[0])is int:return error.args[0]
        return 99
    def error_type_code(self,name):return {'DisposedException':1}.get(name,99)

class PortableFactoryTests(unittest.TestCase):
    def setUp(self):
        self.m=load_entry();self.pins=json.loads(BASELINE.read_bytes());self.ast_pins=json.loads(AST_PINS.read_bytes())
        self.assertEqual(digest(BASELINE.read_bytes()),'a9ffa3eb33dbb4092259eb6269040c25ec96943f4f5f115409fc28ad16252d37')
    def context(self,root=None,runner=None,observed=None):
        root=root or REPO
        return self.m.SourceContext(file=root/'suite/e2e/engine_factory_control.py',expected=CALLER,
            observed=observed or GetOnly(),runner=runner or GitOnly(root))
    def live_context(self):
        ctx=self.context();ctx.baseline=self.pins
        ctx.module_names={Path(n).stem:n for n in self.pins['sourceFiles']
                          if n!='suite/source_contracts.py'and '/scripts/'not in n}
        ctx.module_names['suite.source_contracts']='suite/source_contracts.py'
        for name,pin in self.pins['sourceFiles'].items():
            raw=(REPO/name).read_bytes()
            self.assertEqual((len(raw),digest(raw)),(pin['bytes'],pin['sha256']))
            ctx.tracked[name]=blob(raw)
        ctx.verify_helpers();return ctx
    def small_context(self,root):
        ctx=self.context(root);ctx.baseline={'sourceFiles':{}};ctx.module_names={}
        return ctx

    def test_live_helper_pins_and_original_critical_ast_contracts(self):
        ctx=self.live_context();self.assertEqual(len(ctx.raw),13)
        for name,pin in self.ast_pins['core'].items():self.assertEqual(ast_digest(nodes(ENTRY.read_bytes())[name]),pin)
        backend=nodes(ctx.raw['suite/e2e/engine_service_init_diagnostic.py'])
        for name,pin in self.ast_pins['backend'].items():self.assertEqual(ast_digest(backend[name]),pin)
        method=ctx.factory_method_ast();self.assertEqual(ast_digest(method),self.pins['factoryContract']['originalMethodAstSha256'])
        self.assertFalse(any(isinstance(n,ast.Attribute)and n.attr=='initNew'for n in ast.walk(method)))
        self.assertEqual((self.m.CASE_SECONDS,self.m.RESERVE_SECONDS,self.m.TOTAL_SECONDS,self.m.CASES),(30,3,600,(1,4,5)))

    def test_caller_clean_head_and_ci_identity_are_distinct_from_baseline(self):
        observed=GetOnly();runner=GitOnly(REPO);ctx=self.context(runner=runner,observed=observed)
        ctx.caller();self.assertEqual(runner.calls,3)
        self.assertEqual(set(observed.names),{'GITHUB_SHA','PATH'}|({'SystemRoot'}if sys.platform=='win32'else set()))
        proof=ctx.binding_proof(dict(source=CALLER,sourceWords=[int(CALLER[i:i+8],16)for i in range(0,40,8)],runtimeWords=[1]*8,run=48967347543))
        self.assertNotEqual(proof['actualCallerSourceWords'],proof['baselineSourceWords'])
        self.assertEqual((proof['authority'],proof['acceptanceEligible']),(0,0))
        for dirty,head in ((b' M synthetic\0',CALLER),(b'','b'*40)):
            runner.dirty=dirty;runner.head=head
            with self.assertRaises(self.m.Rejected):ctx.caller()
        for value in ('b'*40,True):
            with self.assertRaises(self.m.Rejected):self.context(observed=GetOnly(value))
        with self.assertRaises(self.m.Rejected):self.m.SourceContext(file=ENTRY,expected='A'*40,observed=GetOnly())

    def test_windows_git_passes_only_required_system_root_and_existing_allowlist(self):
        calls=[]
        def run(argv,**kwargs):
            calls.append(kwargs['env'])
            return types.SimpleNamespace(returncode=0,stdout=b'')
        context=self.context(runner=run)
        with patch.object(self.m,'sys',types.SimpleNamespace(platform='win32')):
            context._git(['status'])
            context.observed={'PATH':'SYNTHETIC_PATH'}
            with self.assertRaises(self.m.Rejected):context._git(['status'])
        self.assertEqual(calls,[{'PATH':'SYNTHETIC_PATH','SystemRoot':r'C:\Windows',
            'GIT_CONFIG_GLOBAL':self.m.os.devnull,'GIT_CONFIG_NOSYSTEM':'1','GIT_NO_LAZY_FETCH':'1'}])

    def test_tracked_read_is_unchanged_and_unsafe_paths_are_rejected_before_read(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);path=root/'suite/e2e/probe.py';path.parent.mkdir(parents=True);raw=b'VALUE=42\n';path.write_bytes(raw)
            ctx=self.small_context(root);ctx.tracked['suite/e2e/probe.py']=blob(raw)
            self.assertEqual(ctx.checked(path),raw)
            with patch.object(ctx,'_read',side_effect=RuntimeError('Unexpected source read'))as read:
                for bad in (root.parent/'outside.py',root/'suite/untracked.py',root/'suite/../../outside.py'):
                    with self.subTest(kind=bad.name),self.assertRaises(self.m.Rejected):ctx.checked(bad)
                self.assertEqual(read.call_count,0)
            path.write_bytes(b'VALUE=43\n')
            with self.assertRaises(self.m.Rejected):ctx.checked(path)

    def test_windows_source_identity_compares_creation_time_across_views(self):
        with tempfile.TemporaryDirectory()as folder:
            path=Path(folder)/'probe.py';path.write_bytes(b'VALUE=42\n')
            ctx=self.small_context(path.parent)
            info=path.stat()
            fields={key:getattr(info,key)for key in
                ('st_mode','st_nlink','st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')}
            fields['st_birthtime_ns']=fields['st_ctime_ns']
            handle=dict(fields,st_ctime_ns=fields['st_ctime_ns']+100)
            def read(*,platform='nt',first=handle,last=handle,after=fields):
                views=iter(types.SimpleNamespace(**row)for row in(first,last))
                fake=types.SimpleNamespace(name=platform,fstat=lambda fd:next(views))
                original=Path.stat
                paths=iter(types.SimpleNamespace(**row)for row in(fields,after))
                def observe(item,**kwargs):
                    if item==path and kwargs.get('follow_symlinks',True):return next(paths)
                    return original(item,**kwargs)
                with patch.object(self.m,'os',fake),patch.object(Path,'stat',observe):
                    return ctx._read(path)
            self.assertEqual(read(),b'VALUE=42\n')
            with self.assertRaises(self.m.Rejected):read(platform='posix')
            for field in ('st_dev','st_ino','st_size','st_mtime_ns','st_birthtime_ns','st_nlink'):
                wrong={**handle,field:handle[field]+1}
                with self.subTest(cross_view=field),self.assertRaises(self.m.Rejected):
                    read(first=wrong,last=wrong)
            for field in ('st_ctime_ns','st_birthtime_ns','st_mtime_ns','st_nlink'):
                with self.subTest(handle_drift=field),self.assertRaises(self.m.Rejected):
                    read(last={**handle,field:handle[field]+1})
                with self.subTest(path_drift=field),self.assertRaises(self.m.Rejected):
                    read(after={**fields,field:fields[field]+1})

    def test_verified_bytes_avoid_stale_pyc_and_restore_owned_loader_state(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);path=root/'suite/e2e/probe.py';path.parent.mkdir(parents=True);path.write_text('VALUE=41\n');stamp=path.stat()
            py_compile.compile(str(path),doraise=True);path.write_text('VALUE=42\n')
            import os
            os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            ctx=self.small_context(root);ctx.tracked['suite/e2e/probe.py']=blob(path.read_bytes())
            before=list(sys.meta_path);before_path=list(sys.path);before_spec=importlib.util.spec_from_file_location
            with uncached_sources(ctx),ctx.imports():
                module=ctx.load_file('synthetic_verified_probe',path);self.assertEqual(module.VALUE,42)
            self.assertNotIn('synthetic_verified_probe',sys.modules)
            self.assertEqual(sys.meta_path,before);self.assertEqual(sys.path,before_path)
            self.assertIs(importlib.util.spec_from_file_location,before_spec)

    def test_cached_source_is_rejected_and_cleanup_cannot_replace_primary(self):
        with tempfile.TemporaryDirectory()as folder:
            ctx=self.small_context(Path(folder));primary=RuntimeError('Synthetic primary')
            with patch.dict(sys.modules,{'suite.synthetic':types.ModuleType('suite.synthetic')}):
                with self.assertRaises(self.m.Rejected):
                    with ctx.imports():pass
            before=list(sys.meta_path);before_path=list(sys.path);before_spec=importlib.util.spec_from_file_location
            with uncached_sources(ctx),self.assertRaises(RuntimeError)as caught:
                with ctx.imports():sys.meta_path.pop(0);raise primary
            self.assertIs(caught.exception,primary);self.assertEqual(sys.meta_path,before)
            self.assertEqual(sys.path,before_path);self.assertIs(importlib.util.spec_from_file_location,before_spec)

    def test_real_verified_factory_method_and_owner_adapter_use_original_contracts(self):
        ctx=self.live_context();calls=[];handler=object();document=object()
        dispatch=types.ModuleType('dispatch');dispatch.make_interaction_handler=lambda:handler
        with uncached_sources(ctx),ctx.imports(),patch.object(self.m,'_context',ctx),patch.object(self.m.os,'environ',{'PYTHONDONTWRITEBYTECODE':'1'}):
            backend=ctx.backend();self.assertEqual(ast_digest(nodes(ctx.raw['suite/e2e/engine_service_init_diagnostic.py'])['owner']),self.pins['ownerContract']['originalAstSha256'])
            self.assertEqual(backend.owner.__code__.co_filename,str(REPO/'suite/e2e/engine_service_init_diagnostic.py'))
            self.assertIn('direct-factory-diagnostic-boundary',backend.owner.__code__.co_consts)
            self.assertNotIn('service-diagnostic-boundary',backend.owner.__code__.co_consts)
            module=ctx.load_file('engine_smoke',REPO/'suite/e2e/engine_smoke.py');engine=module.Engine.__new__(module.Engine)
            engine.prop=lambda name,value:(name,value);engine.desktop=types.SimpleNamespace(loadComponentFromURL=lambda *args:calls.append(args)or document)
            with patch.dict(sys.modules,dispatch=dispatch):self.assertIs(self.m.factory_rpc(engine,1),document)
            self.assertEqual(calls,[('private:factory/swriter','_blank',0,(('Hidden',True),('ReadOnly',False),('MacroExecutionMode',0),('UpdateDocMode',0),('PickListEntry',False),('AsTemplate',False),('InteractionHandler',handler)))])
            module.Engine.load=lambda *_:document
            with self.assertRaises(self.m.Rejected):self.m.factory_rpc(engine,1)
            self.assertEqual(len(calls),1)

    def test_owner_failure_blocks_rpc_and_factory_primary_survives_cleanup(self):
        for owner_fail in (False,True):
            engine=EngineFixture(cleanup_failure=ValueError(7));backend=BackendFixture(owner_fail);calls=[]
            def rpc(*_):calls.append(1);raise Primary()
            with patch.object(self.m,'factory_rpc',rpc):
                row=self.m.observe(engine,1,lambda _:None,containment=lambda:True,backend=backend)
            self.assertEqual(row['engineErrorCode'],7);self.assertEqual(engine.calls.count('cleanup'),1)
            self.assertEqual(row['primaryErrorCode'],14 if owner_fail else 1)
            self.assertEqual(calls,[]if owner_fail else[1]);self.assertNotIn('close',engine.calls)

    def test_unknown_retirement_stops_following_case_and_retains_original_budget(self):
        ctx=self.live_context()
        with uncached_sources(ctx),ctx.imports():
            backend=ctx.backend();launches=[]
            def launch(code,action,end):launches.append((code,action,end));return code
            owned=dict(deathProved=False,forced=False,timedOut=False,exitCode=None,handlesReleased=False,errors=[])
            report=self.m.collect(dict(sourceWords=[1]*5,runtimeWords=[2]*8,run=17),launch=launch,
                retire=lambda *args:owned,read_case=lambda _:self.m.empty_case(1),verify=lambda:None,
                finalize=lambda:(_ for _ in()).throw(RuntimeError('Unexpected finalize')),clock=lambda:100.0,backend=backend)
            self.assertEqual(launches,[(1,127.0,130.0)]);self.assertEqual(report['observationCompleted'],0)
            self.assertEqual(report['stopCode'],17);self.assertEqual(report['acceptanceEligible'],0)

    def test_fixed_file_is_local_synthetic_and_equivalent_to_the_cli_fixture(self):
        from zipfile import ZipFile
        import xml.etree.ElementTree as xml
        data=self.m.writer_sample()
        self.assertEqual(digest(data),'7e7281df8ff7250353e2aeb551b4346e81a0aed4bbf951d171b1ef43beb32b73')
        with ZipFile(io.BytesIO(data))as z:
            self.assertEqual(z.namelist(),['mimetype','META-INF/manifest.xml','content.xml'])
            self.assertEqual(z.read('mimetype'),b'application/vnd.oasis.opendocument.text')
            self.assertEqual(''.join(xml.fromstring(z.read('content.xml')).itertext()),'Engine-OpenGeul-writer 한글')

    def test_read_original_document_routes_only_the_control_to_the_pinned_file(self):
        ctx=self.live_context();calls=[];handler=object();document=object()
        dispatch=types.ModuleType('dispatch');dispatch.make_interaction_handler=lambda:handler
        with tempfile.TemporaryDirectory()as temp,uncached_sources(ctx),ctx.imports(),patch.object(self.m,'_context',ctx),patch.object(self.m,'OUTPUT_ROOT',Path(temp).resolve()),patch.object(self.m.os,'environ',{'PYTHONDONTWRITEBYTECODE':'1'}):
            module=ctx.load_file('engine_smoke',REPO/'suite/e2e/engine_smoke.py')
            engine=module.Engine.__new__(module.Engine)
            engine.prop=lambda name,value:(name,value)
            engine.desktop=types.SimpleNamespace(loadComponentFromURL=lambda *args:calls.append(args)or document)
            folder=self.m.OUTPUT_ROOT/'runtime-private'/'writer-file';folder.mkdir(parents=True)
            f=folder/'probe.odt';f.write_bytes(self.m.writer_sample())
            with patch.dict(sys.modules,dispatch=dispatch):
                self.assertIs(self.m.factory_rpc(engine,1),document)
                self.assertIs(self.m.writer_file_rpc(engine,lambda:None),document)
                self.assertEqual(calls[1],(f.as_uri(),*calls[0][1:]))
                self.assertEqual(calls[0][0],'private:factory/swriter')
                f.write_bytes(b'SYNTHETIC')
                with self.assertRaises(self.m.Rejected):self.m.writer_file_rpc(engine,lambda:None)
                with patch.object(self.m,'writer_sample',return_value=b'SYNTHETIC'):
                    with self.assertRaises(self.m.Rejected):self.m.writer_file_rpc(engine,lambda:None)
                f.write_bytes(self.m.writer_sample())
                module.Engine.load=lambda *_:document
                with self.assertRaises(self.m.Rejected):self.m.writer_file_rpc(engine,lambda:None)
                self.assertEqual(len(calls),2)

    def test_writer_file_load_site_on_the_exact_admitted_method(self):
        class Synthetic(Primary):
            def __str__(self): raise AssertionError
            def __repr__(self): raise AssertionError
            @property
            def __traceback__(self): raise AssertionError

        for stage, site in (('props',1), ('getter',2), ('call',3), ('recursive',0),
                            ('deep',0), ('changed',0), ('ast',0), ('moved',0), ('not-retired',0)):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
                ctx=self.live_context(); backend=BackendFixture(); calls=[]
                backend.exception_code=lambda exc: 1 if type(exc) is Synthetic else 99
                stack.enter_context(uncached_sources(ctx)); stack.enter_context(ctx.imports())
                stack.enter_context(patch.multiple(self.m, _context=ctx, OUTPUT_ROOT=Path(temp).resolve()))
                dispatch=types.SimpleNamespace(make_interaction_handler=lambda:None)
                stack.enter_context(patch.dict(sys.modules,dispatch=dispatch))
                folder=self.m.OUTPUT_ROOT/'runtime-private'/'writer-file'
                folder.mkdir(parents=True)
                module=ctx.load_file('engine_smoke',REPO/'suite/e2e/engine_smoke.py')
                engine=module.Engine.__new__(module.Engine)
                fake=EngineFixture()
                fake.cleanup_evidence.update(gracefulQualified=False,errors=[dict(type='DisposedException')])
                engine.start=fake.start; engine.acquire_fixture_lifetime=fake.acquire_fixture_lifetime
                engine.cleanup=fake.cleanup; engine.cleanup_evidence=fake.cleanup_evidence
                backend.retired_engine=lambda _: int(fake.cleaned and stage!='not-retired')
                def fault(n=0):
                    if n: return fault(n-1)
                    raise Synthetic()
                def rpc(*args):
                    calls.append(1)
                    if stage=='recursive' and len(calls)==1: return engine.load(args[0])
                    if stage=='changed': module.Engine.load=lambda *_:None
                    if stage=='ast': ctx._verified_factory_node = ast.parse('pass')
                    if stage=='moved': (folder/'probe.odt').write_bytes(b'SYNTHETIC')
                    fault(20 if stage=='deep' else 0)
                class Desktop:
                    @property
                    def loadComponentFromURL(self):
                        if stage=='getter': fault()
                        return rpc
                engine.desktop=Desktop()
                engine.prop=lambda *_: fault() if stage=='props' else None
                row=self.m.writer_file_trial(engine,backend,check=lambda:None,containment=lambda:True)
                self.assertEqual(row['loadSiteCode'],site)
                self.assertEqual((row['rpcErrorCode'],row['cleanupErrorCode'],row['documentReturned'],
                                  row['observationComplete'],row['authority'],row['acceptanceEligible']),(1,1,0,0,0,0))
                self.assertEqual(fake.calls,['start','lease','cleanup'])
                self.assertEqual(backend.owner_calls,2)
                self.assertEqual(len(calls),0 if site in (1,2) else 2 if stage=='recursive' else 1)

    def test_writer_load_site_cannot_qualify_an_observation_or_bypass_ownership(self):
        m=self.m
        self.assertEqual(m._trial_row()['loadSiteCode'],0)
        row=dict(m._trial_row(),contained=1,fileVerified=1,ownerBefore=1,rpcAttempted=1,
                 rpcErrorCode=1,inputUnchanged=1,engineRetired=1,cleanupErrorCode=1)
        for site in (0,1,2,3):
            self.assertEqual(m._validate_trial(dict(row,loadSiteCode=site))['observationComplete'],0)
        for value in (True, 1.0, -1, 4, '3', None):
            with self.assertRaises(m.Rejected):m._validate_trial(dict(row,loadSiteCode=value))
        for change in (dict(rpcErrorCode=0),dict(rpcErrorCode=99),dict(inputUnchanged=0),
                       dict(engineRetired=0),dict(errorCode=15),dict(ownerBefore=0),
                       dict(documentReturned=1,rpcErrorCode=0)):
            with self.assertRaises(m.Rejected):m._validate_trial(dict(row,loadSiteCode=3,**change))

    def test_file_trial_retains_engine_guard_and_refuses_unknown_or_dirty_retirement(self):
        for state in ('complete','disposed','identity','close','cleanup','moved','content','ungraceful','setup'):
            with self.subTest(state=state),tempfile.TemporaryDirectory()as temp,patch.object(self.m,'OUTPUT_ROOT',Path(temp).resolve()):
                folder=self.m.OUTPUT_ROOT/'runtime-private'/'writer-file';folder.mkdir(parents=True)
                engine=EngineFixture(cleanup_failure=ValueError(7)if state=='cleanup'else None)
                backend=BackendFixture(owner_fail=state=='identity')
                if state=='ungraceful':
                    engine.cleanup_evidence.update(gracefulQualified=False,errors=[dict(type='DisposedException')])
                def rpc(actual,entered):
                    if state=='setup':raise self.m.Rejected(15)
                    entered()
                    actual.calls.append('file')
                    if state in ('disposed','ungraceful'):raise Primary()
                    if state=='moved':(folder/'probe.odt').write_bytes(b'SYNTHETIC')
                    return actual.document
                if state=='close':engine.close_document=lambda unused:(_ for _ in()).throw(ValueError(7))
                doc=types.SimpleNamespace(getString=lambda:'SYNTHETIC'if state=='content'else'Engine-OpenGeul-writer 한글')
                engine.document=types.SimpleNamespace(getText=lambda:doc,supportsService=lambda service:service=='com.sun.star.text.TextDocument')
                with patch.object(self.m,'_context',self.live_context()),patch.object(self.m,'writer_file_rpc',rpc):
                    row=self.m.writer_file_trial(engine,backend,check=lambda:None,containment=lambda:True)
                self.assertEqual(engine.calls.count('cleanup'),1)
                self.assertEqual(engine.calls.count('file'),int(state not in ('identity','setup')))
                self.assertEqual(row['authority'],0)
                self.assertEqual(row['acceptanceEligible'],0)
                self.assertEqual(row['observationComplete'],int(state in ('complete','disposed')))
                self.assertEqual(row['documentReturned'],int(state not in ('identity','disposed','ungraceful','setup')))
                self.assertEqual(row['rpcAttempted'],int(state not in ('identity','setup')))
                self.assertEqual(row['rpcErrorCode'],int(state in ('disposed','ungraceful')))
                if state=='ungraceful':
                    self.assertEqual((row['engineRetired'],row['engineGraceful'],row['engineErrorCount'],
                                      row['cleanupErrorCode']), (1,0,1,1))
                self.assertTrue(all(type(v)is int for v in row.values()))

    def prior_disposal(self):
        m=self.m
        r=m.base_report(dict(sourceWords=[1]*5,runtimeWords=[2]*8,run=17))
        r.update(observationCompleted=1,bindingStable=1,fullRuntimeAfterMatched=1)
        ctx=self.live_context()
        with uncached_sources(ctx),ctx.imports():
            backend=ctx.backend()
            for code in m.CASES:
                rec=backend.actor_record(code,dict(deathProved=True,forced=False,timedOut=False,exitCode=0,
                                                   handlesReleased=True,errors=[]))
                rec.update(caseRecordKnown=1,caseRecordFinal=1);r['actors'].append(rec)
                row=m.empty_case(code)
                row.update(operationCode=8,engineRetired=1,forcedTerminationKnown=1,jobEmptyKnown=1,jobEmpty=1,
                    launcherExitKnown=1,immediateJobKnown=1,immediateJobMatched=1,ownerErrorCode=0,
                    generationBeforeMask=1,intentMask=5,attemptKnownMask=5,attemptedMask=5,returnedMask=4,
                    primaryErrorCode=1,factoryErrorCode=1,engineErrorsKnown=1,engineErrorCode=1,engineErrorCount=2)
                row['factoryBoundary'].update(known=1,selectionCode=1,apiCode=3,originalMatchKnown=1,originalMatches=1)
                r['cases'].append(row)
        return m.validate_report(r)

    def test_only_retired_and_owned_original_writer_disposal_can_request_a_comparison(self):
        r=self.prior_disposal()
        self.assertTrue(self.m.writer_file_eligible(r))
        for keys in (('cases',0,'primaryErrorCode'),('cases',0,'factoryErrorCode'),
                     ('cases',0,'factoryBoundary','originalMatches'),('actors',1,'handlesReleasedCode'),
                     ('actors',2,'caseRecordFinal'),('cases',2,'engineRetired'),
                     ('cases',0,'immediateJobMatched')):
            v=copy.deepcopy(r);p=v
            for k in keys[:-1]:p=p[k]
            p[keys[-1]]=0
            self.assertFalse(self.m.writer_file_eligible(v))

    def test_file_comparison_isolated_actor_budget_and_numeric_projection(self):
        m=self.m;r=self.prior_disposal();initial=copy.deepcopy(r)
        for safe in (True,False):
            calls=[]
            ctx=self.live_context()
            def launch(code,action,end,**kw):
                calls.append((code,action,end,kw));return object()
            def retire(actor,action,end):
                calls.append((action,end))
                return dict(deathProved=safe,forced=not safe,timedOut=False,
                            exitCode=0 if safe else None,handlesReleased=True,errors=[])
            def read():
                calls.append('read')
                return dict(m._trial_row(),contained=1,fileVerified=1,ownerBefore=1,rpcAttempted=1,
                    engineRetired=1,inputUnchanged=1,observationComplete=1,rpcErrorCode=1,
                    engineGraceful=1,engineErrorsKnown=1)
            with uncached_sources(ctx),ctx.imports():
                report=m.compare_writer_file(r,ctx.backend(),launch,retire,read,
                    lambda:calls.append('before'),lambda:calls.append('after'),clock=lambda:100.0)
            self.assertEqual(calls[:3],['before',(1,127.,130.,dict(writer_file=True)),(127.,130.)])
            self.assertEqual(calls[3:],['read','after'] if safe else [])
            self.assertEqual(report['completed'],int(safe))
            self.assertEqual(report['acceptanceEligible'],0)
            self.assertEqual(report['authority'],0)
            self.assertEqual(r,initial)
            self.assertEqual(m.validate_report(r),initial)
            if safe:
                row=report['trial']
                for key, value in (('authority',1),('rpcErrorCode',True),('ownerBefore',0),('raw','anything')):
                    with self.assertRaises(m.Rejected):m._validate_trial(dict(row,**{key:value}))

    def test_file_child_requires_the_distinct_request_digest_primary_and_run(self):
        m=self.m;original=self.prior_disposal()
        ctx=self.live_context()
        with tempfile.TemporaryDirectory()as root,patch.object(m,'OUTPUT_ROOT',Path(root).resolve()),uncached_sources(ctx),ctx.imports():
            backend=ctx.backend()
            file=m.OUTPUT_ROOT/'runtime-public'/'receipt.numeric.json';file.parent.mkdir()
            sha=backend.write(file,original)
            source='00000001'*5
            m.check_prior_file(backend,sha,source,17)
            for inputs in (('a'*64,source,17),(sha,CALLER,17),(sha,source,18),(None,source,17)):
                with self.assertRaises(m.Rejected):m.check_prior_file(backend,*inputs)
            file.write_bytes(b'{}')
            with self.assertRaises(m.Rejected):m.check_prior_file(backend,sha,source,17)

    def test_controller_publishes_primary_first_and_cannot_reuse_trials_or_select_another_path(self):
        m=self.m;ctx=self.live_context()
        for disposition in ('known','other','unsafe','drift'):
            prior=self.prior_disposal()
            if disposition=='other':prior['cases'][0].update(primaryErrorCode=4,factoryErrorCode=4)
            with self.subTest(disposition=disposition),tempfile.TemporaryDirectory()as root,patch.object(m,'OUTPUT_ROOT',Path(root).resolve()),uncached_sources(ctx),ctx.imports():
                backend=ctx.backend()
                public=m.OUTPUT_ROOT/'runtime-public';public.mkdir()
                private=m.OUTPUT_ROOT/'runtime-private';private.mkdir()
                digest=backend.write(public/'receipt.numeric.json',prior)
                emitted=[]
                def launch(code,a,b,**kwargs):
                    self.assertEqual((code,kwargs['writer_file']),(1,True))
                    self.assertEqual(b-a,3)
                    self.assertEqual(backend.read(public/'receipt.numeric.json')[0],prior)
                    self.assertFalse((public/'writer-file.numeric.json').exists())
                    emitted.append(True)
                    d=private/'writer-file';d.mkdir()
                    item=dict(m._trial_row(),contained=1,fileVerified=1,ownerBefore=1,
                        rpcAttempted=1,documentReturned=1,ownerAfter=1,contentMatched=1,
                        closed=1,engineGraceful=1,engineErrorsKnown=1,engineRetired=1,
                        inputUnchanged=1,observationComplete=1)
                    backend.write(d/'trial.json',item)
                    return object()
                def retire(actor,a,b):
                    return dict(deathProved=disposition!='unsafe',forced=False,timedOut=False,exitCode=0,handlesReleased=True,errors=[])
                def finalize():
                    if disposition=='drift':raise m.Rejected(16)
                saved=m.publish_writer_control(prior,backend,digest,launch,retire,lambda:None,finalize)
                self.assertEqual(backend.read(public/'receipt.numeric.json')[0],prior)
                if disposition=='other':
                    self.assertEqual(emitted,[])
                    self.assertIsNone(saved);self.assertFalse((public/'writer-file.numeric.json').exists())
                else:
                    self.assertEqual(emitted,[True])
                    result,raw=backend.read(public/'writer-file.numeric.json')
                    self.assertEqual(result,saved)
                    self.assertEqual(result['completed'],int(disposition=='known'))
                    self.assertEqual(result['authority'],0)
                    self.assertEqual(result['sourceCommitWords'],prior['sourceCommitWords'])
                    self.assertEqual(result['runtimeFingerprintWords'],prior['runtimeFingerprintWords'])
                    self.assertEqual(result['runId'],17)
                    self.assertEqual(result['originalSha256Words'],[int(digest[i:i+8],16) for i in range(0,64,8)])
                    self.assertNotIn(b'probe.odt',raw)

    def test_control_failure_never_relabels_the_closed_original_outcome_or_republishes(self):
        m=self.m;prior=self.prior_disposal();expected=copy.deepcopy(prior)
        for error in (OSError('SYNTHETIC'),None):
            with self.subTest(failed=error is not None),tempfile.TemporaryDirectory()as root,patch.object(m,'OUTPUT_ROOT',Path(root).resolve()):
                out=m.OUTPUT_ROOT/'runtime-public';out.mkdir()
                backend=types.SimpleNamespace()
                def write(path,row):
                    self.assertEqual(path,out/'receipt.numeric.json')
                    raw=json.dumps(row).encode()
                    with path.open('xb')as stream:stream.write(raw)
                    return digest(raw)
                backend.write=write
                def attempt(report,b,sha,*rest):
                    self.assertEqual(sha,digest((out/'receipt.numeric.json').read_bytes()))
                    self.assertEqual(report,expected)
                    if error:raise error
                    return dict(completed=0)
                with patch.object(m,'publish_writer_control',side_effect=attempt)as observer,patch('builtins.print',side_effect=BrokenPipeError):
                    self.assertIs(m.publish_controls(prior,backend,None,None,None,None),prior)
                    self.assertEqual(observer.call_count,1)
                self.assertEqual(json.loads((out/'receipt.numeric.json').read_bytes()),expected)
                self.assertEqual(prior,expected)

    def test_child_same_tick_deadline_matches_parent_but_not_the_next_float(self):
        m=self.m
        now=250.109
        limit=now+m.CASE_SECONDS
        self.assertGreater(limit-now,m.CASE_SECONDS)
        class SourceCheckReached(Exception):pass
        def source_pins():raise SourceCheckReached
        root=REPO/'synthetic-control'
        path=root/'runtime-private'/'case-1'/'request.json'
        def invoke(end,action):
            request=dict(source=CALLER,pins={},suite='U',run=17,moduleCode=1,
                nonce=1,deadline=end,actionDeadline=action)
            raw=json.dumps(request).encode('ascii')
            backend=types.SimpleNamespace(read=lambda _: (request,raw),source_pins=source_pins)
            m.child(m,backend,path,digest(raw),1)
        with patch.multiple(m,SOURCE=CALLER,OUTPUT_ROOT=root,
                sys=types.SimpleNamespace(modules=sys.modules,platform='win32'),
                time=types.SimpleNamespace(monotonic=lambda:now)):
            with self.assertRaises(SourceCheckReached):
                invoke(limit,limit-m.RESERVE_SECONDS)
            for end in (now,math.nextafter(now,-math.inf),math.nextafter(limit,math.inf)):
                with self.subTest(end=end),self.assertRaises(m.Rejected):
                    invoke(end,end-m.RESERVE_SECONDS)
            with self.assertRaises(m.Rejected):
                invoke(limit,math.nextafter(limit-m.RESERVE_SECONDS,math.inf))

    def test_full_controller_routes_distinct_file_child_only_after_all_three_v1_actors(self):
        m=self.m;ctx=self.live_context();prior=self.prior_disposal()
        sha='00000001'*5;ctx.expected=sha
        with tempfile.TemporaryDirectory()as root,contextlib.ExitStack()as stack:
            output=Path(root).resolve()/'control';suite=output.parent/'U'
            stack.enter_context(uncached_sources(ctx));stack.enter_context(ctx.imports())
            backend=ctx.backend()
            calls=[];ends=[];attempts=[]
            def original(engine,code,emit,**kwargs):
                emit(prior['cases'][m.CASES.index(code)])
            def compare(engine,backend,*,check,containment):
                check()
                self.assertTrue(containment())
                attempts.append(engine)
                return dict(m._trial_row(),contained=1,fileVerified=1,ownerBefore=1,rpcAttempted=1,
                    engineRetired=1,inputUnchanged=1,observationComplete=1,rpcErrorCode=1,
                    engineGraceful=1,engineErrorsKnown=1)
            def launch(argv,program,*,environment,without_console):
                self.assertTrue(without_console)
                self.assertEqual(environment,{'SYNTHETIC':'1'})
                get=lambda key:argv[argv.index(key)+1]
                path=Path(get('--child-request'));calls.append(path.parent.name)
                request=backend.read(path)[0]
                ends.append((request['actionDeadline'],request['deadline']))
                if path.parent.name=='writer-file':
                    self.assertEqual((output/'runtime-public'/'receipt.numeric.json').is_file(),True)
                self.assertEqual(m.child(m,backend,path,get('--request-sha256'),int(get('--request-nonce'))),0)
                return path.parent.name
            def retire(actor,a,b):
                self.assertEqual((a,b),ends[-1]);self.assertEqual(actor,calls[-1]);self.assertEqual(b-a,3)
                return dict(deathProved=True,forced=False,timedOut=False,exitCode=0,handlesReleased=True,errors=[])
            def admit(*args):
                return (dict(suite=suite,pins={},source=sha,sourceWords=[1]*5,runtimeWords=[2]*8,
                    python=(Path('python.exe'),Path('program'),None),run=17),lambda:None,lambda:None)
            branding=types.SimpleNamespace(context=lambda *args:None,layout=lambda run:run,adapter=lambda *args:suite)
            stack.enter_context(patch.multiple(backend,source_pins=lambda:{},admission=admit,
                python_environment=lambda *args:{'SYNTHETIC':'1'},immediate_job=lambda:True,
                checkout=lambda *_:None,branding_module=lambda:branding))
            stack.enter_context(patch.object(m.os,"environ",{"SYNTHETIC":"1"}))
            stack.enter_context(patch.multiple(m,_context=ctx,SOURCE=sha,OUTPUT_ROOT=output,
                sys=types.SimpleNamespace(modules=sys.modules,platform='win32'),
                observe=original,writer_file_trial=compare))
            stack.enter_context(patch.dict(sys.modules,{'calc_failure_actor':types.SimpleNamespace(ActorProcess=launch),
                'engine_smoke':types.SimpleNamespace(Engine=lambda suite:object())}))
            import calc_early_cleanup
            stack.enter_context(patch.object(calc_early_cleanup,'await_actor',retire))
            result=m.controller(m,backend,17)
            self.assertEqual((result['stopCode'],len(ends),len(result['actors']),len(result['cases'])),
                             (0,4,3,3))
            self.assertEqual(calls,['case-1','case-4','case-5','writer-file'])
            self.assertEqual(len(attempts),1)
            self.assertEqual(result,prior)
            self.assertEqual(backend.read(output/'runtime-public'/'receipt.numeric.json')[0],prior)
            v=backend.read(output/'runtime-public'/'writer-file.numeric.json')[0]
            self.assertEqual((v['completed'],v['trial']['rpcErrorCode'],v['authority']),(1,1,0))

    def test_unarmed_entry_never_admits_or_reads_environment(self):
        with patch.object(self.m,'ARMED',False),patch.object(self.m,'SourceContext',side_effect=RuntimeError('Unexpected admission')),patch.object(self.m.os,'environ',GetOnly()),patch('sys.stdout',new_callable=io.StringIO)as out,patch('sys.stderr',new_callable=io.StringIO)as err:
            self.assertEqual(self.m.main([]),1);self.assertEqual((out.getvalue(),err.getvalue()),('',''))

if __name__=='__main__':unittest.main()
