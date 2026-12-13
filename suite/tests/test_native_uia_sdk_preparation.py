"""Pure host/recipe/environment checks; never launches a tool or Windows app."""
import importlib
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'e2e'))


def executable(path,machine,*,dll=False):
    data=bytearray(512);data[:2]=b'MZ';struct.pack_into('<I',data,60,128)
    data[128:132]=b'PE\0\0';struct.pack_into('<HHIIIHH',data,132,machine,1,0,0,0,240,0x2022 if dll else 0x22)
    struct.pack_into('<H',data,152,0x20b);path.write_bytes(data);return path


class PreparationTests(unittest.TestCase):
    def module(self):
        try:return importlib.import_module('native_uia_sdk_preparation')
        except ModuleNotFoundError:self.fail('Missing fixed host SDK preparation')

    def test_host_target_is_exact_python_pe_independent_of_engine_or_os_matrix(self):
        m=self.module()
        with tempfile.TemporaryDirectory()as td:
            for machine,architecture in ((0x8664,'x64'),(0xaa64,'arm64')):
                p=executable(Path(td)/'python.exe',machine)
                row=m.host_python(p,pointer_bytes=8)
                self.assertEqual((row['machine'],row['architecture'],row['pointerBytes']),(machine,architecture,8))
                self.assertEqual(set(row),{'path','bytes','sha256','machine','architecture','pointerBytes'})

    def test_invalid_python_machine_dll_pointer_width_or_link_is_closed(self):
        m=self.module()
        with tempfile.TemporaryDirectory()as td:
            p=Path(td)/'python.exe'
            for machine,dll,pointer in ((0x14c,False,8),(0x8664,True,8),(0x8664,False,4)):
                executable(p,machine,dll=dll)
                with self.assertRaises(m.PreparationError):m.host_python(p,pointer_bytes=pointer)
            p.write_bytes(b'NOT_A_PE')
            with self.assertRaises(m.PreparationError):m.host_python(p,pointer_bytes=8)

    def test_finite_environment_never_copies_or_enumerates_original_mapping(self):
        m=self.module()
        class Original:
            def __iter__(self):raise AssertionError('Original mapping must not be enumerated')
            def copy(self):raise AssertionError('Original mapping must not be copied')
            def get(self,key,default=None):
                if key not in m.ENVIRONMENT_KEYS:raise AssertionError('Unknown environment key')
                return {'SystemRoot':r'C:\Windows','ProgramFiles(x86)':r'C:\Program Files (x86)'}.get(key,default)
        env=m.finite_environment(Original(),r'C:\Windows',r'C:\private')
        self.assertEqual((env['TEMP'],env['TMP']),(r'C:\private',r'C:\private'))
        self.assertEqual(env['COMSPEC'],r'C:\Windows\System32\cmd.exe')
        self.assertNotIn('HOME',env)
        self.assertNotIn('GITHUB_TOKEN',env)

    def test_fixed_compile_recipes_keep_warnings_as_errors_and_never_dump_environment(self):
        m=self.module()
        for architecture in ('x64','arm64'):
            for fixture in (False,True):
                recipe=m.compile_recipe(architecture,'14.44.35207','10.0.26100.0',fixture=fixture)
                self.assertIn('/WX',recipe);self.assertIn('/W4',recipe);self.assertIn('/std:c++17',recipe)
                self.assertIn('OleAut32.lib',recipe);self.assertIn('native_uia_sdk.cpp',recipe)
                self.assertNotIn('environment.log',recipe);self.assertNotIn('set >',recipe)
                self.assertEqual('native_uia_sdk_fixture.cpp'in recipe,fixture)
                self.assertEqual('/DLL'in recipe,not fixture)
        for architecture,version,sdk in (('arm','14.44.35207','10.0.26100.0'),
                ('x64','14.44&bad','10.0.26100.0'),('x64','14.44.35207','latest')):
            with self.assertRaises(m.PreparationError):m.compile_recipe(architecture,version,sdk)

    def test_private_runtime_passes_only_its_finite_environment_and_fixed_cmd(self):
        m=self.module();seen=[]
        runtime=object.__new__(m.PrivateRuntime);runtime.environment={'SystemRoot':'SYNTHETIC'};runtime.command=r'C:\Windows\System32\cmd.exe'
        runtime.native=SimpleNamespace(OwnedOfficeProcess=lambda *a,**kw:seen.append((a,kw))or object())
        runtime.start([runtime.command,'/d','/c','compile.cmd'],Path('/synthetic'))
        self.assertIs(seen[0][1]['environment'],runtime.environment)
        with self.assertRaises(m.PreparationError):runtime.start(['other.exe'],Path('/synthetic'))
        self.assertEqual(len(seen),1)

    def test_gesture_cache_lookup_never_builds_loads_or_revalidates_files(self):
        m=self.module();events=[];backend=SimpleNamespace(snapshot=lambda:events.append('snapshot'))
        with patch.object(m,'_CACHE',None),patch.object(m,'prepare_backend',side_effect=AssertionError('No build')):
            with self.assertRaises(m.PreparationError):m.prepared_backend()
        with patch.object(m,'_CACHE',({},backend)),patch.object(m,'require_prepared',side_effect=AssertionError('No disk read')):
            self.assertIs(m.prepared_backend(),backend)
        self.assertEqual(events,['snapshot'])

    def test_export_names_are_exact_non_forwarded_and_pe_bound(self):
        m=self.module()
        with tempfile.TemporaryDirectory()as td:
            path=executable(Path(td)/'native-uia-sdk.dll',0x8664,dll=True)
            raw=bytearray(path.read_bytes()+bytes(1536))
            struct.pack_into('<I',raw,152+108,16);struct.pack_into('<II',raw,152+112,0x1000,256)
            # One section, RVA1000 backed by file512; code beyond export data.
            struct.pack_into('<IIII',raw,392+8,1536,0x1000,1536,512)
            struct.pack_into('<IIIII',raw,512+20,3,3,0x1040,0x1050,0x1060)
            for index,name in enumerate(sorted(m.EXPORTS)):
                struct.pack_into('<I',raw,512+64+index*4,0x1200+index)
                struct.pack_into('<I',raw,512+80+index*4,0x1080+index*64)
                struct.pack_into('<H',raw,512+96+index*2,index)
                data=name.encode()+b'\0';raw[512+128+index*64:512+128+index*64+len(data)]=data
            path.write_bytes(raw);self.assertEqual(m.exported_names(path),m.EXPORTS)
            for offset,value in ((512+64,0x1000),(512+24,4),(512+80,0xffffff00)):
                changed=bytearray(raw);struct.pack_into('<I',changed,offset,value);path.write_bytes(changed)
                with self.assertRaises((m.PreparationError,ValueError)):m.exported_names(path)

    def test_fixed_command_accepts_only_case_equivalent_original_system32_path(self):
        m=self.module()
        value=r'C:\WINDOWS\system32\cmd.exe'
        self.assertEqual(m.fixed_command(value,r'C:\Windows\System32\cmd.exe'),value)
        for bad in (r'C:\other\cmd.exe',r'C:\Windows\SysWOW64\cmd.exe',r'C:\Windows\System32\..\cmd.exe',r'\\server\Windows\System32\cmd.exe'):
            with self.subTest(bad=bad),self.assertRaises(m.PreparationError):m.fixed_command(bad,r'C:\Windows\System32\cmd.exe')

    def test_new_python_gate_and_adapter_are_in_the_source_pin_capsule(self):
        m=self.module();support=m._support()
        self.assertTrue({'native_uia_sdk.py','native_uia_sdk_preparation.py'}<=support.keys())
        for name in ('native_uia_sdk.py','native_uia_sdk_preparation.py'):
            self.assertEqual(support[name],m.pin(m.ROOT/name))

    def test_late_loader_never_constructs_backend_and_releases_owned_module(self):
        m=self.module();state={'late':False};primary=AssertionError('Synthetic original deadline')
        class Budget:
            started=1.;deadline=31.
            def now(self,*,cleanup=False):
                if state['late']and not cleanup:raise primary
                return 2.
        budget=Budget();loaded=SimpleNamespace(_handle=123);closed=[]
        def load(*args,**kwargs):state['late']=True;return loaded
        with patch.object(m,'require_prepared',return_value=Path('/synthetic.dll'))as admission,patch.object(m,'pin',return_value={}),patch.object(m.C,'WinDLL',load,create=True),patch('native_uia_sdk.Backend')as constructor,patch.dict(sys.modules,{'_ctypes':SimpleNamespace(FreeLibrary=lambda h:closed.append(h))}):
            with self.assertRaises(AssertionError)as caught:m.load_backend({'hostPython':{'machine':0x8664}},budget=budget)
            self.assertIs(caught.exception,primary);constructor.assert_not_called();self.assertEqual(closed,[123])
            self.assertIs(admission.call_args.kwargs['check'].__self__,budget)
            self.assertEqual(admission.call_args.kwargs['preparation_deadline'],31.)

    def test_failed_free_library_preserves_the_original_backend_error(self):
        m=self.module();primary=AssertionError('Synthetic original ABI failure');closed=[]
        budget=SimpleNamespace(started=1.,deadline=31.,now=lambda **kwargs:2.)
        def close(handle):closed.append(handle);raise OSError('Synthetic cleanup failure')
        with patch.object(m,'require_prepared',return_value=Path('/synthetic.dll')),patch.object(m,'pin',return_value={}),patch.object(m.C,'WinDLL',return_value=SimpleNamespace(_handle=123),create=True),patch('native_uia_sdk.Backend',side_effect=primary),patch.dict(sys.modules,{'_ctypes':SimpleNamespace(FreeLibrary=close)}):
            with self.assertRaises(AssertionError)as caught:m.load_backend({'hostPython':{'machine':0x8664}},budget=budget)
            self.assertIs(caught.exception,primary);self.assertEqual(closed,[123])

    def test_closed_numeric_cache_never_exports_unknown_keys_strings_or_authority(self):
        m=self.module()
        with patch.object(m,'_LAST_NUMERIC',None):self.assertEqual(m.closed_cached_packet(),m._numeric())
        value=m._numeric();value.update(cacheValid=1,attempted=1,statusCode=2,phaseCode=8,
            compilerRows=[[1,4312,1,20,0]]*20)
        with patch.object(m,'_LAST_NUMERIC',value):
            packet=m.closed_cached_packet();self.assertEqual(packet,value)
            self.assertLess(len(json.dumps(packet,separators=(',',':')).encode()),4096)
            packet['compilerRows'][0][1]=9999;self.assertEqual(value['compilerRows'][0][1],4312)
        for change in ({'rawStack':'SYNTHETIC_BODY'},{'authority':1},{'statusCode':True},
                {'compilerRows':[[1,4312,1,20,0]]*21},{'compilerRows':[[1,4312,0,20,0]]}):
            damaged=dict(value,**change)
            with self.subTest(keys=list(change)),patch.object(m,'_LAST_NUMERIC',damaged):
                self.assertEqual(m.closed_cached_packet(),m._numeric())

    def test_private_compiler_prefix_has_only_whitelisted_source_numbers_and_twenty_rows(self):
        m=self.module()
        with tempfile.TemporaryDirectory()as td:
            folder=Path(td)
            (folder/'compiler.stdout').write_text('native_uia_sdk.cpp(42,7): error C2664: SYNTHETIC_BODY\n'
                'LINK : fatal error LNK1104: SYNTHETIC_BODY\n'
                'C:\\foreign\\native_uia_sdk.cpp(8): warning C4100: SYNTHETIC_BODY\n')
            (folder/'compiler.stderr').write_bytes(b'')
            self.assertEqual(m._compiler_prefix(folder,lambda:None),([[1,2664,1,42,7],[2,1104,0,0,0],[1,4100,0,0,0]],1,0))
            (folder/'compiler.stdout').write_text('error C4312: SYNTHETIC_BODY\n'*21)
            rows,known,overflow=m._compiler_prefix(folder,lambda:None)
            self.assertEqual((len(rows),known,overflow),(20,0,1))

    def test_failed_cold_preparation_is_terminal_without_another_build_or_directory(self):
        m=self.module();primary=AssertionError('SYNTHETIC_BODY')
        with patch.multiple(m,_CACHE=None,_ATTEMPTED=False,_TERMINAL=False,_LAST_NUMERIC=None),patch.object(m.tempfile,'mkdtemp',return_value='/synthetic')as directory,patch.object(m,'prepare_backend',side_effect=primary)as build:
            with self.assertRaises(AssertionError)as first:m.acquire_backend()
            self.assertIs(first.exception,primary)
            with self.assertRaises(m.PreparationError)as second:m.acquire_backend()
            self.assertEqual(second.exception.code,7)
            self.assertEqual((build.call_count,directory.call_count),(1,1))
            packet=m.closed_cached_packet()
            self.assertEqual((packet['attempted'],packet['statusCode'],packet['loaded'],packet['authority']),(1,2,0,0))
            with self.assertRaises(m.PreparationError):m.prepared_backend()

    def test_windows_fixture_failure_keeps_primary_and_prints_one_closed_numeric_line(self):
        m=self.module();primary=OSError(2,'SYNTHETIC_BODY');output=io.StringIO()
        def failure(folder,python,fixture,**options):
            self.assertIs(fixture,True);numeric=options['numeric']
            numeric.update(phaseCode=8,compilerRows=[[1,4312,1,20,0]])
            raise primary
        with patch.object(m,'_prepare',side_effect=failure),redirect_stdout(output):
            with self.assertRaises(OSError)as caught:m.prepare_fixture(Path('/synthetic'))
        self.assertIs(caught.exception,primary)
        self.assertEqual(len(output.getvalue().splitlines()),1)
        self.assertNotIn('SYNTHETIC_BODY',output.getvalue())
        packet=json.loads(output.getvalue())
        self.assertEqual(packet,primary.sdkPreparationNumeric)
        self.assertEqual((packet['fixtureMode'],packet['statusCode'],packet['errno'],packet['authority']),(1,2,2,0))
        self.assertEqual(packet['compilerRows'],[[1,4312,1,20,0]])


sdk=importlib.import_module('native_uia_sdk_preparation')


class HostSdkArm64Tests(unittest.TestCase):
    """Use synthetic PE files and a sealed fake process boundary."""

    def test_recipe_is_pinned_for_both_fixture_and_library(self):
        for fixture in (False, True):
            for arch in ('x64', 'arm64'):
                text = sdk.compile_recipe(arch, '14.44.35207', '10.0.26100.0', fixture=fixture)
                self.assertIn('call "%~1" '+arch+' 10.0.26100.0 -vcvars_ver=14.44.35207', text)
                self.assertEqual(text.count('--no-default-config --target=aarch64-pc-windows-msvc'),
                                 (1 + int(fixture)) if arch == 'arm64' else 0)
                self.assertEqual(text.count('/W4 /WX /utf-8 /guard:cf'), 1 + int(fixture))
                self.assertIn('/MACHINE:'+arch.upper()+' /guard:cf /DYNAMICBASE /NXCOMPAT', text)

    def test_fixed_native_directory_rejects_foreign_or_ambiguous_program_files(self):
        self.assertTrue(hasattr(sdk,'_arm_llvm_tools'))
        with patch.object(sdk,'os',SimpleNamespace(environ={'ProgramFiles':r'C:\Program Files'})), \
             patch.object(sdk.shared,'_absolute',lambda path:path):
            self.assertEqual(sdk._arm_llvm_tools(),[Path(r'C:\Program Files')/'LLVM/bin'/tool
                                                    for tool in ('clang-cl.exe','lld-link.exe')])
        for location in ('', 'LLVM', r'\\host\share\Program Files', r'C:\tools\..\Program Files',
                         r'C:\Program Files (x86)', r'C:\Other\Program Files', r'C:\Program Files:stream'):
            with self.subTest(location=location), patch.object(sdk, 'os', SimpleNamespace(environ={'ProgramFiles':location})):
                with self.assertRaises(sdk.PreparationError):sdk._arm_llvm_tools()
        with patch.object(sdk, 'os', SimpleNamespace(environ={'ProgramFiles':r'C:\Program Files',
                                                              'ProgramW6432':r'D:\Program Files'})):
            with self.assertRaises(sdk.PreparationError):sdk._arm_llvm_tools()

    def setup_host(self, arch='arm64'):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out=root/'output'; self.calls=[]
        machine = 0xaa64 if arch=='arm64' else 0x8664
        self.python=executable(root/'python.exe',machine)
        for file in sdk.SOURCES:(root/file).write_bytes(b'synthetic')
        self.llvm=[executable(root/name,machine) for name in ('clang-cl.exe','lld-link.exe')]
        self.msvc=[executable(root/name,machine) for name in ('cl.exe','link.exe')]
        self.selection={'toolsetVersion':'14.44.35207','installationRoot':str(root),
                        'vcvars':{'path':str(root/'vcvarsall.bat')}}
        self.arch={'processMachine':0,'nativeMachine':machine,'processArchitecture':arch,'nativeArchitecture':arch}
        budget=SimpleNamespace(started=1.,deadline=31.,work_deadline=28.,now=lambda **kw:2.)
        def stub(stage_runtime, folder, stage, script, actual_budget, receipt, arguments):
            self.assertIs(actual_budget,budget)
            self.calls.append(stage)
            receipt['stages'].append(dict(stage=stage,natural=True,handlesClosed=True,cleanupErrors=[],
                command=[receipt['command']['path'],'/d','/c',script.name,*map(str,arguments)]))
            if stage=='discover':(folder/'selection.txt').write_text(str(root),encoding='utf-8')
            else:
                executable(folder/'native-uia-sdk.dll',machine,dll=True)
                if self.changed_during_compile:self.llvm[0].write_bytes(self.llvm[0].read_bytes()+b'changed')
        self.changed_during_compile=False
        absolute=sdk.shared._absolute
        def synthetic_absolute(path):
            return path if str(path)==r'C:\Windows' else absolute(path)
        self.enterContext(patch.object(sdk.shared,'_absolute',synthetic_absolute))
        pin,pe=sdk.pin,sdk.pe
        def synthetic_pin(file,**kwargs):
            return {'bytes':1,'sha256':'a'*64} if file.name=='vswhere.exe' else pin(file,**kwargs)
        def synthetic_pe(file,**kwargs):
            return {'path':str(file)} if str(file).lower().endswith('cmd.exe') else pe(file,**kwargs)
        for name,value in (('ROOT',root),('sys',SimpleNamespace(executable=str(self.python))),
                ('os',SimpleNamespace(name='nt',environ={'ProgramFiles(x86)':str(root),'ProgramFiles':r'C:\Program Files'})),
                ('_support',lambda **kw:{}),('pin',synthetic_pin),('pe',synthetic_pe),('exported_names',lambda *a,**kw:None),
                ('PrivateRuntime',lambda env:object()),('_sdk',lambda *a:dict(version='10.0.26100.0',files={}))):
            self.enterContext(patch.object(sdk,name,value))
        self.enterContext(patch.object(sdk.shared,'_Budget',return_value=budget))
        self.enterContext(patch.object(sdk.shared,'_msvc_selection',return_value=(self.selection,self.msvc)))
        self.enterContext(patch.object(sdk.shared,'_run_stage',stub))
        self.enterContext(patch.object(sdk.shared.native_arch,'observe_native_architecture',lambda:self.arch))
        self.select=self.enterContext(patch.object(sdk,'_arm_llvm_tools',return_value=self.llvm,create=True))

    def test_real_entry_uses_only_llvm_on_arm_and_rechecks_both_toolsets(self):
        self.setup_host()
        descriptor=sdk.prepare_backend(self.out)
        receipt=json.loads((self.out/'preparation.json').read_bytes())
        self.assertEqual(receipt['stages'][1]['command'][-2:],list(map(str,self.llvm)))
        self.assertEqual(sdk.require_prepared(descriptor),self.out/'native-uia-sdk.dll')
        pin=sdk.pin_native_tool
        for changed in self.llvm+self.msvc:
            def different(tool,*args,**kwargs):
                result=pin(tool,*args,**kwargs)
                if tool==changed:result['sha256']='0'*64
                return result
            with self.subTest(tool=changed.name),patch.object(sdk,'pin_native_tool',different):
                with self.assertRaises(AssertionError):sdk.require_prepared(descriptor)
        self.assertEqual(self.calls,['discover','compile'])

    def test_replay_refuses_alternate_argv_even_with_an_updated_receipt_pin(self):
        self.setup_host()
        descriptor=sdk.prepare_backend(self.out)
        path=self.out/'preparation.json'
        receipt=json.loads(path.read_bytes())
        receipt['stages'][1]['command'][-2:]=list(map(str,self.msvc))
        path.write_text(json.dumps(receipt),encoding='utf-8')
        descriptor['preparationReceipt'].update(sdk.pin(path))
        with self.assertRaises(AssertionError):sdk.require_prepared(descriptor)
        self.assertEqual(self.calls,['discover','compile'])

    def test_compiler_drift_rejects_without_retry(self):
        self.setup_host();self.changed_during_compile=True
        with self.assertRaises(AssertionError):sdk.prepare_backend(self.out)
        self.assertEqual(self.calls,['discover','compile'])

    def test_missing_arm_llvm_refuses_before_compile(self):
        self.setup_host();self.llvm[0].unlink()
        with self.assertRaises(AssertionError):sdk.prepare_backend(self.out)
        self.assertEqual(self.calls,['discover'])

    def test_x64_keeps_original_msvc_only(self):
        self.setup_host('x64')
        descriptor=sdk.prepare_backend(self.out)
        receipt=json.loads((self.out/'preparation.json').read_bytes())
        self.assertEqual(receipt['stages'][1]['command'][-2:],list(map(str,self.msvc)))
        self.assertEqual(sdk.require_prepared(descriptor),self.out/'native-uia-sdk.dll')
        self.select.assert_not_called()

    def test_wrong_llvm_machine_aborts_before_compile(self):
        self.setup_host()
        executable(self.llvm[1],0x8664)
        with self.assertRaises(AssertionError):sdk.prepare_backend(self.out)
        self.assertEqual(self.calls,['discover'])

    def test_different_path_fd_identity_aborts_before_compile(self):
        self.setup_host()
        pin=sdk.pin_native_tool
        def mismatch(tool,*args,**kwargs):
            result=pin(tool,*args,**kwargs)
            if tool==self.llvm[0]:
                for label in ('fdBefore','fdAfter'):kwargs['facts'][label]['st_ino']+=1
            return result
        with patch.object(sdk,'pin_native_tool',mismatch):
            with self.assertRaises(AssertionError):sdk.prepare_backend(self.out)
        self.assertEqual(self.calls,['discover'])

    def test_emulated_host_cannot_select_arm_llvm(self):
        self.setup_host();self.arch.update(processMachine=0x8664)
        with self.assertRaises(AssertionError):sdk.prepare_backend(self.out)
        self.assertEqual(self.calls,['discover'])


if __name__=='__main__':unittest.main()
