"""Synthetic child-environment contract; no actual Windows child or host env copy."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

SOURCE=Path(__file__).with_name('test_print_geometry_observation.py')
ORIGINAL_TEST_SHA256='63d90fa2749d94ff62ee0b651ac0dbf5c83c9ead43239968618aa3458f1989f0'
ENVIRONMENT_BLOCK=b'''def _node_probe_environment(environment, *, platform):
    if platform != 'nt':
        return {'PATH':'/usr/bin:/bin'}
    system_root=environment.get('SystemRoot')
    if (type(system_root) is not str or not 0<len(system_root)<=32767
            or any(ord(char)<32 or char in '<>\"|?*' for char in system_root)):
        raise ValueError('Synthetic Node requires a valid Windows SystemRoot')
    root=PureWindowsPath(system_root)
    if (not root.is_absolute() or len(root.drive)!=2 or root.drive[1]!=':'
            or not root.drive[0].isascii() or not root.drive[0].isalpha()
            or '..' in root.parts or ':' in system_root[2:]):
        raise ValueError('Synthetic Node requires a valid Windows SystemRoot')
    return {'SystemRoot':system_root,'PATH':str(root/'System32')}

'''

# Reverse only the reviewed 1.65.1 fixture changes before the original byte check.
def without_frame_channel_fixture(raw):
    changes=(
        (b'''        def evaluateExpression(self,expression,isFunction,arg,timeout=0):
            if isFunction is not None:raise AssertionError('Unexpected function flag')
            calls.append(('evaluateExpression',timeout,dict(expression=expression,arg=deepcopy(arg)),False,None))
            async def result():
                if error is not None:raise error
                return {'value':token}
            return result()
    if bad_signature:
        def unsupported(self,expression,arg):raise AssertionError('Unsupported channel must not run')
        Channel.evaluateExpression=unsupported''',
         b'''        async def send(self,method,timeout_calculator,params=None,is_internal=False,title=None):
            calls.append((method,timeout_calculator(None),deepcopy(params),is_internal,title))
            if error is not None:raise error
            return token
    if bad_signature:
        async def send(self,method,params=None):raise AssertionError('Unsupported channel must not run')
        Channel.send=send'''),
        (b'''        def _sync(self,awaitable):
            iterator=awaitable.__await__()''',
         b'''        def _sync(self,coro):
            iterator=coro.__await__()'''),
        (b'''    def serialize_argument(arg,register_callback=None):
        if arg is not None or register_callback is not None:''',
         b'''    def serialize_argument(arg):
        if arg is not None:'''),
        (b'''    def parse_result(value):
        if value is not token:''',
         b'''    def parse_result(result):
        if result is not token:'''),
    )
    for current,original in changes:
        if raw.count(current)!=1:raise ValueError(1)
        raw=raw.replace(current,original,1)
    return raw

def without_portable_environment(raw):
    # Preserve the exact prior test source before applying its older inverses.
    marker=b'    # Strip just the one reviewed pre-dialog registration, then require the complete V1 file.'
    if (type(raw) is not bytes or len(raw)>1024*1024 or raw.count(marker)!=1
            or hashlib.sha256(raw).hexdigest()!='fadbe3bbea71ce23d81a04708f1829e5bcc9d2ef9169faa56015269ed204f9a9'):
        raise ValueError(1)
    start=raw.index(marker)
    end=start+868
    if hashlib.sha256(raw[start:end]).hexdigest()!='c0868af416eec1af4ae61fb67cb2ef1c4196af3a84d5acd84b43d8626a05eba7':
        raise ValueError(1)
    raw=raw[:start]+raw[end:]
    if hashlib.sha256(raw).hexdigest()!='0c25da1fbb3d47308b85b31040c5390c0bee671635ffa1f832932ec26fdc6af3':
        raise ValueError(1)
    if (type(raw) is not bytes or raw.count(ENVIRONMENT_BLOCK)!=1
            or raw.count(b'import os\n')!=1
            or raw.count(b'from pathlib import Path, PureWindowsPath\n')!=1
            or raw.count(b'env=_node_probe_environment(os.environ,platform=os.name)')!=1):
        raise ValueError(1)
    restored=raw.replace(ENVIRONMENT_BLOCK,b'',1).replace(b'import os\n',b'',1)
    restored=restored.replace(b'from pathlib import Path, PureWindowsPath\n',b'from pathlib import Path\n',1)
    restored=restored.replace(b'env=_node_probe_environment(os.environ,platform=os.name)',b"env={'PATH':'/usr/bin:/bin'}",1)
    restored=without_frame_channel_fixture(restored)
    if hashlib.sha256(restored).hexdigest()!=ORIGINAL_TEST_SHA256:
        raise ValueError(1)
    return restored

def load():
    name='synthetic_geometry_environment_target'
    spec=importlib.util.spec_from_file_location(name,SOURCE)
    value=importlib.util.module_from_spec(spec)
    sys.modules[name]=value;spec.loader.exec_module(value)
    return value

class GetterOnly:
    def __init__(self,value):self.value=value;self.reads=[]
    def get(self,name):
        if name!='SystemRoot':raise AssertionError('Non-allowlisted synthetic lookup')
        self.reads.append(name);return self.value
    def __iter__(self):raise AssertionError('Synthetic environment iteration forbidden')
    def copy(self):raise AssertionError('Synthetic environment copy forbidden')
    def keys(self):raise AssertionError('Synthetic environment keys forbidden')
    def items(self):raise AssertionError('Synthetic environment items forbidden')
    def values(self):raise AssertionError('Synthetic environment values forbidden')
    def __repr__(self):raise AssertionError('Synthetic environment repr forbidden')

class NoRead(GetterOnly):
    def get(self,name):raise AssertionError('POSIX synthetic environment must not be read')

class ProbeEnvironmentTests(unittest.TestCase):
    def test_windows_node_entrypoint_passes_systemroot_to_child(self):
        module=load();environment=GetterOnly('C:\\SyntheticWindows');calls=[]
        def run(command,**options):
            calls.append(1)
            self.assertEqual(command,['C:\\SyntheticTools\\node.exe','-e',module.NODE_PROBE])
            self.assertEqual(options['env'],{'SystemRoot':'C:\\SyntheticWindows','PATH':'C:\\SyntheticWindows\\System32'})
            self.assertEqual((options['timeout'],options['stdout'],options['stderr']),(5,subprocess.PIPE,subprocess.DEVNULL))
            self.assertEqual(json.loads(options['input']),{'expression':module.helper().OBSERVATION_JS,'roots':0})
            return SimpleNamespace(returncode=0,stdout=b'{"synthetic":1}')
        with mock.patch.object(module,'os',SimpleNamespace(name='nt',environ=environment),create=True), \
                mock.patch.object(module.shutil,'which',return_value='C:\\SyntheticTools\\node.exe'), \
                mock.patch.object(module.subprocess,'run',side_effect=run):
            self.assertEqual(module.GeometryTests('test_closed_numeric_snapshot_roundtrip').node(roots=0),{'synthetic':1})
        self.assertEqual((calls,environment.reads),([1],['SystemRoot']))

    def test_windows_getter_only_exact_allowlist_preserves_systemroot(self):
        module=load();environment=GetterOnly('D:/Synthetic Windows')
        value=module._node_probe_environment(environment,platform='nt')
        self.assertEqual(value,{'SystemRoot':'D:/Synthetic Windows','PATH':'D:\\Synthetic Windows\\System32'})
        self.assertEqual(environment.reads,['SystemRoot'])

    def test_posix_original_environment_is_byte_identical_without_reads(self):
        module=load();value=module._node_probe_environment(NoRead(None),platform='posix')
        self.assertEqual(json.dumps(value,separators=(',',':')).encode(),b'{"PATH":"/usr/bin:/bin"}')

    def test_invalid_windows_root_rejects_without_child_or_dynamic_error(self):
        module=load()
        for value in(None,True,1,'','relative','\\\\synthetic\\share','C:relative','C:\\..\\Windows',
                'C:\\Synthetic\x00Windows','C:\\Synthetic\nWindows','C:\\Synthetic|Windows','C:\\Windows:stream'):
            with self.subTest(code=type(value).__name__):
                environment=GetterOnly(value)
                with self.assertRaises(ValueError)as caught:module._node_probe_environment(environment,platform='nt')
                self.assertEqual(caught.exception.args,('Synthetic Node requires a valid Windows SystemRoot',))
                self.assertEqual(environment.reads,['SystemRoot'])

    def test_missing_systemroot_stops_actual_entrypoint_before_subprocess(self):
        module=load();environment=GetterOnly(None)
        with mock.patch.object(module,'os',SimpleNamespace(name='nt',environ=environment),create=True), \
                mock.patch.object(module.shutil,'which',return_value='C:\\SyntheticTools\\node.exe'), \
                mock.patch.object(module.subprocess,'run')as child:
            with self.assertRaises(ValueError):module.GeometryTests('test_closed_numeric_snapshot_roundtrip').node()
            self.assertEqual(child.call_count,0)
        self.assertEqual(environment.reads,['SystemRoot'])

    def test_posix_entrypoint_keeps_original_child_contract(self):
        module=load();environment=NoRead(None)
        def run(command,**options):
            self.assertEqual(command,['/synthetic/node','-e',module.NODE_PROBE])
            self.assertEqual(options['env'],{'PATH':'/usr/bin:/bin'})
            self.assertEqual((options['timeout'],options['stdout'],options['stderr']),(5,subprocess.PIPE,subprocess.DEVNULL))
            return SimpleNamespace(returncode=0,stdout=b'{"synthetic":1}')
        with mock.patch.object(module,'os',SimpleNamespace(name='posix',environ=environment),create=True), \
                mock.patch.object(module.shutil,'which',return_value='/synthetic/node'), \
                mock.patch.object(module.subprocess,'run',side_effect=run):
            self.assertEqual(module.GeometryTests('test_closed_numeric_snapshot_roundtrip').node(),{'synthetic':1})

    def test_exact_inverse_restores_original_tests_js_and_all_existing_assertions(self):
        raw=SOURCE.read_bytes();restored=without_portable_environment(raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),ORIGINAL_TEST_SHA256)
        old_tree=ast.parse(restored);new_tree=ast.parse(raw)
        old_class=next(n for n in old_tree.body if isinstance(n,ast.ClassDef)and n.name=='GeometryTests')
        new_class=next(n for n in new_tree.body if isinstance(n,ast.ClassDef)and n.name=='GeometryTests')
        for before,after in zip(old_class.body,new_class.body):
            if before.name!='node':self.assertEqual(ast.dump(before,include_attributes=False),ast.dump(after,include_attributes=False))
        mutations=(restored,raw.replace(ENVIRONMENT_BLOCK,ENVIRONMENT_BLOCK*2,1),
            raw.replace(b'SystemRoot\')',b'SystemRooX\')',1),raw+b'\n',raw.replace(b'timeout=5',b'timeout=6',1))
        for value in mutations:
            with self.assertRaises(ValueError):without_portable_environment(value)

class NumericResult(unittest.TestResult):
    def __init__(self):super().__init__();self.closed=[]
    def addError(self,test,err):self.errors.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=1,errorType=err[0].__name__))
    def addFailure(self,test,err):self.failures.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=2,errorType=err[0].__name__))
    def addSubTest(self,test,subtest,err):
        if err is not None:self.addFailure(test,err)if issubclass(err[0],test.failureException)else self.addError(test,err)

if __name__=='__main__':
    names=['test_windows_node_entrypoint_passes_systemroot_to_child']if sys.argv[1:]==['--red']else unittest.defaultTestLoader.getTestCaseNames(ProbeEnvironmentTests)
    result=NumericResult();unittest.TestSuite(ProbeEnvironmentTests(name)for name in names).run(result)
    print(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),descriptors=result.closed),separators=(',',':')))
    raise SystemExit(0 if result.wasSuccessful()else 1)
