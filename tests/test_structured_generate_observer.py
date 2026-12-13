"""Generate entry-point diagnostics at synthetic process/Win32 boundaries only."""
import ast
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
HERE=ROOT/'e2e/structured_cli_mcp'
sys.path.insert(0,str(HERE))

_WRAPPER='''def generate(a):
    try:observer=_GenerateObserver()
    except BaseException:observer=None
    return _generate(a,observer)
'''


def without_source_contract_digest(tree):
    for owner,argument in (('_generate','contract'),('seal',"editor['source']")):
        function,=[node for node in tree.body if isinstance(node,ast.FunctionDef)and node.name==owner]
        current=ast.parse('components.source_contract_sha256('+argument+')',mode='eval').body
        legacy=ast.parse('hashlib.sha256(components.encoded('+argument+')).hexdigest()',mode='eval').body
        matches=[]
        class Inverse(ast.NodeTransformer):
            def visit_Call(self,node):
                if ast.dump(node,include_attributes=False)==ast.dump(current,include_attributes=False):
                    matches.append(1);return copy.deepcopy(legacy)
                return self.generic_visit(node)
        Inverse().visit(function)
        if len(matches)!=1:raise ValueError('Unreviewed source contract hash call')
    return tree


def without_observation(tree):
    """Only exact hash/phase changes may recover the original module guards."""
    tree=without_source_contract_digest(copy.deepcopy(tree))
    wrapper,=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='generate']
    if ast.dump(wrapper,include_attributes=False)!=ast.dump(ast.parse(_WRAPPER).body[0],include_attributes=False):
        raise ValueError('Unreviewed generate wrapper')
    original,=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='_generate']
    if ast.dump(original.args,include_attributes=False)!=ast.dump(ast.parse('def f(a,_observation):pass').body[0].args,include_attributes=False):
        raise ValueError('Unreviewed generate signature')
    phases=[]
    class Inverse(ast.NodeTransformer):
        def visit_With(self,node):
            if len(node.items)!=1:raise ValueError('Unknown observation context')
            item=node.items[0];call=item.context_expr
            if (item.optional_vars is not None or not isinstance(call,ast.Call)or not isinstance(call.func,ast.Name)
                    or call.func.id!='_phase' or call.keywords or len(call.args)!=2
                    or ast.dump(call.args[0],include_attributes=False)!=ast.dump(ast.Name(id='_observation',ctx=ast.Load()),include_attributes=False)
                    or not isinstance(call.args[1],ast.Constant)or type(call.args[1].value)is not int):
                raise ValueError('Unknown phase invocation')
            phases.append(call.args[1].value)
            return [self.visit(n)for n in node.body]
    original=Inverse().visit(original)
    if phases!=list(range(1,16)):raise ValueError('Unknown phase order/count')
    original.name='generate';original.args.args.pop()
    if hashlib.sha256(ast.dump(original,include_attributes=False).encode()).hexdigest()!='2af1a2f7866162873266e395793a9b608cab6700ea090d6347284a14f6241dc9':
        raise ValueError('Original generation/guards/cleanup changed')
    additions={'_NUMERIC_PREFIX','_NUMERIC_WRITE','_NUMERIC_DUMPS','_SOURCE_CODES','_EXCEPTION_CODES',
        '_exception_numbers','_numeric_record','_GenerateObserver','_GeneratePhase','_NoGeneratePhase',
        '_NO_GENERATE_PHASE','_GENERATE_PHASE_TYPE','_phase'}
    seen=[];body=[]
    for node in tree.body:
        if node is wrapper:continue
        name=node.name if isinstance(node,(ast.ClassDef,ast.FunctionDef))else node.targets[0].id if isinstance(node,ast.Assign)and len(node.targets)==1 and isinstance(node.targets[0],ast.Name)else None
        if name in additions:seen.append(name);continue
        if isinstance(node,ast.Import)and any(a.name=='os'for a in node.names):node.names=[a for a in node.names if a.name!='os']
        body.append(node)
    if sorted(seen)!=sorted(additions):raise ValueError('Unknown observer declarations')
    tree.body=body
    return tree


class StructuredGenerateObserverTests(unittest.TestCase):
    def fixture(self,*,failure=None,primary=None,raw_reply=None,cfb=True,cleanup_failure=None):
        spec=importlib.util.spec_from_file_location('structured_generate_candidate',HERE/'stage_structured.py')
        m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup);root=Path(temporary.name)
        source=root/'prepared';target=source/'apps/desktop/src-tauri/examples/opengeul-structured-fixtures.rs'
        target.parent.mkdir(parents=True);target.write_bytes((HERE/'generate_structured.rs').read_bytes())
        exe=root/'SYNTHETIC_PRIVATE_NAME.exe';exe.write_bytes(b'owned-test-code')
        a=NS(architecture='x64',generator_exe=exe,expected_generator_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),prepared_source=source,out=root/'output')
        events=[];writes=[];original=ValueError('SYNTHETIC_PRIVATE_EXCEPTION')if primary is None else primary
        def check(name):
            events.append(name)
            if failure==name:raise original
        class Process:
            pid=123;_handle=456;returncode=None
            def communicate(self,*,timeout):
                check('communicate');self.timeout=timeout;self.returncode=0
                (a.out/'structured.hwp').write_bytes(bytes.fromhex('d0cf11e0a1b11ae1')+b'owned'if cfb else b'bad')
                (a.out/'structured.hwpx').write_bytes(b'owned synthetic XML placeholder')
                return (json.dumps({'generated':True,'files':['structured.hwp','structured.hwpx'],'table':{'section':0,'paragraph':4,'control':0}}).encode()if raw_reply is None else raw_reply),None
            def poll(self):events.append('poll');return self.returncode
            def kill(self):
                events.append('kill')
                if cleanup_failure is not None:raise cleanup_failure
            def wait(self,*,timeout):events.append('wait');self.wait_timeout=timeout;self.returncode=-9
        process=Process()
        def install(obj,name,value):
            p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        install(m,'current_binding',lambda:check('binding')or{'sourceCommit':'a'*40,'sourceRun':'123','runAttempt':'1'})
        install(m,'verify_host',lambda architecture:check('host'))
        install(m,'verify_executable',lambda exe,architecture:check('executable'))
        install(m.components,'configured',lambda:check('configured')or{})
        install(m.components,'source_contract',lambda *args:check('source_contract')or(None,{'owned':1}))
        install(m.subprocess,'Popen',lambda *args,**kwargs:check('popen')or process)
        install(m,'verify_process',lambda *args,**kwargs:check('process_verify')or{'pid':123})
        install(m,'WorkerWatch',lambda *args,**kwargs:NS(created=lambda handle:check('created')or 100))
        install(m.oracle,'checkerboard',lambda:check('input_setup')or b'owned checkerboard placeholder')
        install(m.oracle,'inspect_hwpx',lambda *args:check('inspect')or{'owned':1})
        install(m.oracle,'verify_original',lambda *args:check('verify_original'))
        original_hashes=m.input_hashes
        install(m,'input_hashes',lambda folder:check('proof')or original_hashes(folder))
        def writer(fd,data):
            self.assertEqual(fd,1);self.assertIs(type(data),bytes);writes.append(data);return len(data)
        install(m,'_NUMERIC_WRITE',writer)
        return m,a,process,events,writes,original

    def packets(self,m,writes):
        out=[]
        for raw in writes:
            self.assertLessEqual(len(raw),1024);self.assertTrue(raw.startswith(m._NUMERIC_PREFIX))
            row=json.loads(raw[len(m._NUMERIC_PREFIX):]);m._numeric_record(row);out.append(row)
            self.assertNotIn(b'SYNTHETIC_PRIVATE',raw)
            self.assertNotIn(str(ROOT).encode(),raw)
        return out

    def test_generate_uses_the_original_native_and_oracle_entry_once_with_closed_phases(self):
        m,a,p,events,writes,_=self.fixture();self.assertIsNone(m.generate(a))
        rows=self.packets(m,writes)
        self.assertEqual([(row['phaseCode'],row['eventCode'])for row in rows],[(n,event)for n in range(1,16)for event in (1,2)])
        for name in ('binding','host','executable','source_contract','popen','process_verify','created','communicate','inspect','verify_original','proof'):
            self.assertEqual(events.count(name),1,name)
        self.assertEqual(p.timeout,60);self.assertNotIn('kill',events)
        self.assertEqual(set(child.name for child in a.out.iterdir()),set(m.INPUTS))
        proof=json.loads((a.out/'generation.json').read_text());self.assertIs(proof['independentOriginalVerified'],True)
        self.assertTrue(all(row['sourceAuthority']==row['acceptanceEligible']==0 for row in rows))

    def test_compact_source_contract_finishes_original_generation_with_legacy_hash(self):
        from test_source_contract_digest import large_contract
        contract=large_contract();pretty=(json.dumps(contract,sort_keys=True,indent=2)+'\n').encode()
        m,a,p,events,writes,_=self.fixture()
        m.components.source_contract=lambda *args:events.append('source_contract')or(None,contract)
        self.assertGreater(len(pretty),m.components.MAX_METADATA)
        with self.assertRaisesRegex(ValueError,'metadata exceeds cap'):m.components.encoded(contract)
        self.assertIsNone(m.generate(a))
        proof=json.loads((a.out/'generation.json').read_text())
        self.assertEqual(proof['sourceContractSha256'],hashlib.sha256(pretty).hexdigest())
        self.assertEqual([(r['phaseCode'],r['eventCode'])for r in self.packets(m,writes)],
            [(phase,event)for phase in range(1,16)for event in (1,2)])
        for name in ('source_contract','popen','process_verify','created','communicate','inspect','verify_original','proof'):
            self.assertEqual(events.count(name),1,name)
        self.assertEqual(p.timeout,60);self.assertNotIn('kill',events)
        expected=hashlib.sha256(pretty).hexdigest();verified=[]
        component=a.prepared_source.parent/'editor-component';component.mkdir()
        (component/'provenance.json').write_text('{"owned":1}\n')
        a.editor_component=component;a.fixtures=a.out;a.out=a.fixtures.parent/'sealed-binding.json'
        def verify_generation(*args):
            self.assertEqual(args[0]['sourceContractSha256'],expected)
            self.assertEqual(args[-1],expected);verified.append(1)
        with patch.object(m.components,'identity',lambda:{'commit':'a'*40,'runId':'123'}), \
                patch.object(m.components,'validate_component',lambda *args,**kwargs:{'runAttempt':'1','source':contract}), \
                patch.object(m,'helpers',lambda:{'owned.py':'f'*64}),patch.object(m,'verify_generation',verify_generation):
            m.seal(a)
        self.assertEqual(verified,[1])
        transport=json.loads(a.out.read_text())
        self.assertEqual(transport['sourceContractSha256'],expected)
        self.assertEqual(transport['inputSha256']['generation.json'],m.digest(a.fixtures/'generation.json'))

    def test_failures_keep_the_same_object_and_exact_stage_without_free_messages(self):
        stages={'binding':1,'host':2,'source_contract':4,'input_setup':6,'popen':7,
            'process_verify':8,'created':8,'communicate':9,'inspect':12,'verify_original':13,'proof':14}
        for name,phase in stages.items():
            with self.subTest(boundary=name):
                m,a,p,events,writes,primary=self.fixture(failure=name)
                with self.assertRaises(ValueError)as caught:m.generate(a)
                self.assertIs(caught.exception,primary)
                rows=self.packets(m,writes);failed=[r for r in rows if r['eventCode']==3]
                self.assertEqual([r['phaseCode']for r in failed],[phase]);self.assertEqual(failed[0]['exceptionCode'],1)
                if name in ('process_verify','created','communicate'):
                    self.assertEqual(p.wait_timeout,10);self.assertEqual(events.count('kill'),1)
                if phase>=7:self.assertEqual(rows[-1]['phaseCode'],15)

    def test_original_sha_reply_and_cfb_guards_remain_failure_boundaries(self):
        for name,phase in (('sha',3),('reply',10),('cfb',11)):
            m,a,p,events,writes,_=self.fixture(raw_reply=b'{"SYNTHETIC_PRIVATE":1}'if name=='reply'else None,cfb=name!='cfb')
            if name=='sha':a.expected_generator_sha256='0'*64
            with self.subTest(guard=name),self.assertRaises(ValueError):m.generate(a)
            failed=[r for r in self.packets(m,writes)if r['eventCode']==3]
            self.assertEqual([r['phaseCode']for r in failed],[phase])

    def test_original_cleanup_exception_precedence_and_ten_second_wait_are_preserved(self):
        cleanup=OSError(5,'SYNTHETIC_PRIVATE_CLEANUP')
        m,a,p,events,writes,primary=self.fixture(failure='communicate',cleanup_failure=cleanup)
        with self.assertRaises(OSError)as caught:m.generate(a)
        self.assertIs(caught.exception,cleanup);self.assertNotIn('wait',events)
        self.assertEqual([r['phaseCode']for r in self.packets(m,writes)if r['eventCode']==3],[9,15])

    def test_sink_failure_partial_write_factory_and_capture_poison_never_change_primary(self):
        for damage in ('sink','partial','factory','phasefactory','phasefactorytype','capture','type','encode'):
            m,a,p,events,writes,primary=self.fixture(failure='verify_original')
            if damage=='sink':
                calls=[]
                def write(*args):calls.append(1);raise BrokenPipeError(32,'SYNTHETIC_PRIVATE')
                m._NUMERIC_WRITE=write
            elif damage=='partial':
                calls=[]
                def write(fd,data):calls.append(1);return len(data)-1
                m._NUMERIC_WRITE=write
            elif damage=='factory':m._GenerateObserver=lambda:(_ for _ in ()).throw(RuntimeError('factory'))
            elif damage=='phasefactory':m._GeneratePhase=lambda *args:(_ for _ in ()).throw(RuntimeError('phase factory'))
            elif damage=='phasefactorytype':m._GeneratePhase=lambda *args:NS(__enter__=lambda:(_ for _ in ()).throw(RuntimeError('wrong context')))
            elif damage=='capture':m._exception_numbers=lambda exc:(_ for _ in ()).throw(RuntimeError('capture'))
            elif damage=='encode':m._NUMERIC_DUMPS=lambda *args,**kwargs:object()
            else:m._GenerateObserver=lambda:object()
            with self.subTest(damage=damage),self.assertRaises(ValueError)as caught:m.generate(a)
            self.assertIs(caught.exception,primary);self.assertEqual(events.count('verify_original'),1)
            if damage in ('sink','partial'):self.assertEqual(calls,[1])

    def test_broken_observation_cannot_change_normal_return_or_touch_stdout_buffer(self):
        m,a,p,events,writes,_=self.fixture();m._NUMERIC_WRITE=lambda *args:(_ for _ in ()).throw(BrokenPipeError())
        class Stream:
            def write(self,*args):raise AssertionError('Do not use buffered stdout')
            def flush(self,*args):raise AssertionError('Do not flush buffered stdout')
        class Environment:
            def __getattribute__(self,name):raise AssertionError('No environment reads')
        with patch.object(sys,'stdout',Stream()),patch.object(os,'environ',Environment()):
            self.assertIsNone(m.generate(a))
        self.assertTrue((a.out/'generation.json').is_file())

    def test_errno_and_whitelisted_source_frames_are_numeric_only(self):
        primary=OSError(2,'SYNTHETIC_PRIVATE_ERROR','SYNTHETIC_PRIVATE_PATH');primary.winerror=5
        m,a,p,events,writes,_=self.fixture()
        namespace={'primary':primary};exec(compile('def fail(*args):\n    raise primary\n',str(ROOT/'scripts/stored_lineseg_origin.py'),'exec'),namespace)
        m.components.source_contract=namespace['fail']
        with self.assertRaises(OSError)as caught:m.generate(a)
        self.assertIs(caught.exception,primary)
        failed=next(r for r in self.packets(m,writes)if r['eventCode']==3)
        self.assertEqual((failed['errno'],failed['winerror']),(2,5));self.assertEqual(failed['knownMask']&6,6)
        self.assertIn([10,2],failed['frames'])

    def test_exception_string_repr_and_unknown_code_filename_are_never_recorded(self):
        class Poison(BaseException):
            def __str__(self):raise AssertionError('Never format an exception')
            def __repr__(self):raise AssertionError('Never represent an exception')
        primary=Poison();m,a,p,events,writes,_=self.fixture()
        namespace={'primary':primary};exec(compile('def fail(*args):\n    raise primary\n','SYNTHETIC_PRIVATE_SOURCE','exec'),namespace);m.components.source_contract=namespace['fail']
        with self.assertRaises(Poison)as caught:m.generate(a)
        self.assertIs(caught.exception,primary);self.packets(m,writes)

    def test_records_are_closed_bounded_and_stop_after_32_without_retry(self):
        m,a,p,events,writes,_=self.fixture();observer=m._GenerateObserver()
        for _ in range(40):observer.emit(1,1)
        self.assertEqual(len(writes),32);rows=self.packets(m,writes)
        for damage in ('extra','authority','bool','phase','frames','known'):
            row=copy.deepcopy(rows[0])
            if damage=='extra':row['private']='SYNTHETIC_PRIVATE'
            elif damage=='authority':row['sourceAuthority']=1
            elif damage=='bool':row['knownMask']=False
            elif damage=='phase':row['phaseCode']=16
            elif damage=='frames':row['frames']=[[1,1]]*17
            else:row['knownMask']=1<<10
            with self.subTest(damage=damage),self.assertRaises((ValueError,AssertionError)):m._numeric_record(row)

    def test_deep_known_source_trace_is_a_bounded_prefix_without_raw_trace_or_input(self):
        m,a,p,events,writes,_=self.fixture();namespace={}
        exec(compile('def recurse(n):\n    if n:return recurse(n-1)\n    raise ValueError("SYNTHETIC_PRIVATE_DEEP")\ndef fail(*args):return recurse(80)\n',str(ROOT/'scripts/hwpx_persistence_verification.py'),'exec'),namespace)
        m.components.source_contract=namespace['fail']
        with self.assertRaises(ValueError):m.generate(a)
        failed=next(r for r in self.packets(m,writes)if r['eventCode']==3)
        self.assertEqual((len(failed['frames']),failed['traceSeen'],failed['traceTruncated']),(16,64,1))
        self.assertEqual(failed['knownMask']&24,8)

    def test_timeout_object_and_unknown_optional_errno_do_not_change_cleanup(self):
        primary=TimeoutError('SYNTHETIC_PRIVATE_TIMEOUT');primary.errno=True;primary.winerror='SYNTHETIC_PRIVATE'
        m,a,p,events,writes,_=self.fixture(failure='communicate',primary=primary)
        with self.assertRaises(TimeoutError)as caught:m.generate(a)
        self.assertIs(caught.exception,primary);self.assertEqual(p.wait_timeout,10)
        failed=next(r for r in self.packets(m,writes)if r['eventCode']==3)
        self.assertEqual((failed['exceptionCode'],failed['errno'],failed['winerror'],failed['knownMask']&6),(13,0,0,0))

    def test_target_digest_guard_and_observer_free_failure_prefix_are_unchanged(self):
        m,a,p,events,writes,_=self.fixture()
        target=a.prepared_source/'apps/desktop/src-tauri/examples/opengeul-structured-fixtures.rs'
        target.write_bytes(b'owned modified generator source')
        with self.assertRaises(ValueError):m.generate(a)
        self.assertEqual([r['phaseCode']for r in self.packets(m,writes)if r['eventCode']==3],[5])
        self.assertNotIn('popen',events)

    def test_exact_inverse_restores_all_original_code_and_seal_main_bytes(self):
        source=(HERE/'stage_structured.py').read_bytes();tree=without_observation(ast.parse(source))
        self.assertEqual(hashlib.sha256(ast.dump(tree,include_attributes=False).encode()).hexdigest(),
            '424c1ec382eb465a4bfe605873eb3f62724bd9e82d7681ca4e9227d92465a8f3')
        suffix=source[source.index(b'def seal(a):'):]
        current=b"source_hash=components.source_contract_sha256(editor['source'])"
        self.assertEqual(suffix.count(current),1)
        suffix=suffix.replace(current,b"source_hash=hashlib.sha256(components.encoded(editor['source'])).hexdigest()",1)
        self.assertEqual(hashlib.sha256(suffix).hexdigest(),
            'd0f66f38d079c3324b1b2c4482a5ea0b164ba0015e31f7d3f13376de690f226d')

    def test_inverse_rejects_missing_duplicate_phase_changed_guard_timeout_and_cleanup(self):
        source=(HERE/'stage_structured.py').read_text()
        for before,after in (('with _phase(_observation,1):','with _phase(_observation,0):'),
                ('with _phase(_observation,2):','with _phase(_observation,1):'),
                ('process.communicate(timeout=60)','process.communicate(timeout=61)'),
                ('process.wait(timeout=10)','process.wait(timeout=11)'),
                ('require(reply==','require(True or reply=='),
                ('except BaseException:observer=None','except Exception:observer=None'),
                ('components.source_contract_sha256(contract)','components.source_contract_sha256(dict(contract))'),
                ("components.source_contract_sha256(editor['source'])","components.source_contract_sha256(editor)")):
            self.assertEqual(source.count(before),1)
            with self.subTest(change=before),self.assertRaises(ValueError):without_observation(ast.parse(source.replace(before,after,1)))


if __name__=='__main__':unittest.main()
