"""Portable synthetic checks; no real Git admission, native actor or UNO RPC."""
import ast
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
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

    def test_unarmed_entry_never_admits_or_reads_environment(self):
        with patch.object(self.m,'ARMED',False),patch.object(self.m,'SourceContext',side_effect=RuntimeError('Unexpected admission')),patch.object(self.m.os,'environ',GetOnly()),patch('sys.stdout',new_callable=io.StringIO)as out,patch('sys.stderr',new_callable=io.StringIO)as err:
            self.assertEqual(self.m.main([]),1);self.assertEqual((out.getvalue(),err.getvalue()),('',''))

if __name__=='__main__':unittest.main()
