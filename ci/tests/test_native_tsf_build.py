"""Portable QA build contracts; Windows compile/query proof is separate."""
import copy
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('tsf_build', ROOT/'e2e/native_tsf_profile/build.py')
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


def image(machine=0x8664, *, dll=False, exports=()):
    raw = bytearray(4096)
    raw[:2] = b'MZ'; struct.pack_into('<I', raw, 60, 128)
    raw[128:132] = b'PE\0\0'
    struct.pack_into('<HH', raw, 132, machine, 1)
    struct.pack_into('<HH', raw, 148, 240, 2 | (0x2000 if dll else 0))
    opt = 152
    struct.pack_into('<H', raw, opt, 0x20b)
    struct.pack_into('<I', raw, opt+60, 512)
    struct.pack_into('<I', raw, opt+108, 16)
    sec = opt+240
    struct.pack_into('<IIII', raw, sec+8, 3584, 4096, 3584, 512)
    struct.pack_into('<I', raw, sec+36, 0x60000020)
    if exports:
        struct.pack_into('<II', raw, opt+112, 4096, 256)
        struct.pack_into('<IIIII', raw, 512+20, len(exports), len(exports), 4160, 4200, 4240)
        cursor = 672
        for index, name in enumerate(exports):
            struct.pack_into('<I', raw, 576+index*4, 4608+index*16)
            struct.pack_into('<I', raw, 616+index*4, 4096+cursor-512)
            struct.pack_into('<H', raw, 656+index*2, index)
            encoded = name.encode('ascii')+b'\0'; raw[cursor:cursor+len(encoded)] = encoded
            cursor += len(encoded)
    return raw


class NativeTsfBuildTests(unittest.TestCase):
    def test_environment_queries_only_explicit_nonsecret_names(self):
        class Synthetic:
            def get(self, name):
                self.assert_name(name)
                return 'synthetic' if name in ('SystemRoot', 'PATH') else None
            @staticmethod
            def assert_name(name):
                if name not in build.ENV_NAMES: raise AssertionError('unexpected key')
            def __iter__(self): raise AssertionError('environment iteration')
            def copy(self): raise AssertionError('environment copy')
        with mock.patch.object(build.os, 'environ', Synthetic()):
            self.assertEqual(build.environment(), {'SystemRoot':'synthetic', 'PATH':'synthetic'})
        self.assertFalse(set(build.ENV_NAMES) & {'GH_TOKEN','GITHUB_TOKEN','BWS_ACCESS_TOKEN','PROTON_PASS_PERSONAL_ACCESS_TOKEN','PYTHONPATH','PYTHONHOME','CL','_CL_'})


    def stat_read(self, *, platform='nt', path_changes=None, fd_changes=None, opened_changes=None, missing_birth=False, file_role=None):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'synthetic';path.write_bytes(b'abc')
            base=dict(st_dev=11,st_ino=22,st_size=3,st_mtime_ns=40,st_ctime_ns=10,
                      st_birthtime_ns=10,st_mode=0x8000)
            before=NS(**base)
            opened=NS(**{**base,'st_ctime_ns':30,**(opened_changes or {})})
            after_fd=NS(**{**vars(opened),**(fd_changes or {})})
            final=NS(**{**base,**(path_changes or {})})
            if missing_birth:
                for row in (before,opened,after_fd,final):del row.st_birthtime_ns
            count=[0];actual_stat=Path.stat
            def fstat(fd):
                count[0]+=1
                return opened if count[0]==1 else after_fd
            def path_stat(current,*args,**kwargs):
                if current==path:return final if count[0]>=2 else before
                return actual_stat(current,*args,**kwargs)
            with mock.patch.object(build,'plain',lambda value:Path(value)), \
                 mock.patch.object(build,'os',NS(name=platform,fstat=fstat)), \
                 mock.patch.object(Path,'stat',path_stat):
                if file_role is None:return build.read(path,128)
                return build.read(path,128,file_role=file_role)

    def test_windows_path_creation_ctime_and_fd_change_ctime_are_not_cross_compared(self):
        self.assertEqual(self.stat_read(),b'abc')

    def test_windows_each_same_kind_ctime_mutation_still_rejects(self):
        for changed in ({'path_changes':{'st_ctime_ns':11}}, {'fd_changes':{'st_ctime_ns':31}}):
            with self.subTest(kind=next(iter(changed))),self.assertRaises(build.BuildError):self.stat_read(**changed)

    def test_windows_missing_birth_or_cross_kind_identity_drift_is_rejected(self):
        with self.assertRaises(build.BuildError):self.stat_read(missing_birth=True)
        for name,value in (('st_dev',12),('st_ino',23),('st_size',4),('st_mtime_ns',41),('st_birthtime_ns',11)):
            with self.subTest(field=name),self.assertRaises(build.BuildError):
                self.stat_read(opened_changes={name:value})
        for changes in ('path_changes','fd_changes'):
            with self.subTest(kind=changes),self.assertRaises(build.BuildError):
                self.stat_read(**{changes:{'st_birthtime_ns':11}})

    def test_posix_retains_cross_kind_ctime_identity(self):
        with self.assertRaises(build.BuildError):self.stat_read(platform='posix')

    def test_read_failure_records_only_file_role_guard_and_numeric_mismatch_mask(self):
        with self.assertRaises(build.BuildError) as caught:
            self.stat_read(fd_changes={'st_ctime_ns':31},file_role=2)
        error=caught.exception
        self.assertEqual((error.code,error.file_role_code,error.read_guard_code,error.stat_mismatch_mask),(4,2,4,32))
        output=io.StringIO()
        def fail(architecture,progress):progress['stageCode']=3;raise error
        with mock.patch.object(build,'prepare',fail),mock.patch.object(build.sys,'argv',['build.py','--architecture','x64']),contextlib.redirect_stdout(output):
            self.assertEqual(build.main(),1)
        row=json.loads(output.getvalue())
        self.assertEqual(row,dict(schemaVersion=2,buildCode=4,stageCode=3,errorTypeCode=1,errno=0,winerror=0,
            fileRoleCode=2,readGuardCode=4,statMismatchMask=32))
        self.assertTrue(all(type(v)is int for v in row.values()))

    def test_native_pe_and_exact_exports_for_both_machines(self):
        for arch, machine in build.MACHINES.items():
            with self.subTest(arch=arch):
                build.pe(bytes(image(machine)), arch, dll=False)
                result=build.pe(bytes(image(machine, dll=True, exports=build.EXPORTS)), arch, dll=True)
                self.assertEqual(result['exports'], sorted(build.EXPORTS))

    def test_foreign_managed_wrong_kind_or_export_inventory_rejected(self):
        baseline=image(dll=True, exports=build.EXPORTS)
        damaged=[]
        wrong_machine=bytearray(baseline);struct.pack_into('<H',wrong_machine,132,0xaa64);damaged.append(wrong_machine)
        managed=bytearray(baseline);struct.pack_into('<II',managed,152+112+14*8,1234,8);damaged.append(managed)
        wrong_kind=bytearray(baseline);struct.pack_into('<H',wrong_kind,150,2);damaged.append(wrong_kind)
        damaged.append(image(dll=True,exports=('OtherExport',)))
        forward=bytearray(baseline);struct.pack_into('<I',forward,576,4100);damaged.append(forward)
        for row in damaged:
            with self.assertRaises(build.BuildError):build.pe(bytes(row),'x64',dll=True)

    def test_linked_or_cmd_interpretable_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);plain=base/'plain';plain.write_bytes(b'x')
            link=base/'alias';link.write_bytes(b'x')
            with mock.patch.object(Path,'is_symlink',lambda path:path==link):
                with self.assertRaises(build.BuildError):build.plain(link)
            for bad in (base/'bad%PATH%',base/'bad!name',base/'bad&name'):
                with self.assertRaises(build.BuildError):build.plain(bad)
            self.assertEqual(build.plain(plain),plain)

    def test_deadline_is_shared_and_never_extended(self):
        now=[1.]
        budget=build.Budget(180,clock=lambda:now[0])
        self.assertEqual(budget.deadline,181.)
        now[0]=180.5;self.assertEqual(budget.remaining(),.5)
        now[0]=181.
        with self.assertRaises(build.BuildError):budget.check()

    def test_compiler_commands_preserve_warning_gate_and_separate_link(self):
        plan={'arch':'arm64','cl':{'path':'C:/VS/cl.exe'},'link':{'path':'C:/VS/link.exe'},'devcmd':'C:/VS/VsDevCmd.bat'}
        commands=build.compile_script(plan,Path('C:/qa/profile_query.cpp'),Path('C:/qa/profile_query.obj'),Path('C:/qa/profile_query.dll'))
        self.assertIn('oleaut32.lib uuid.lib',commands)
        for required in ('/W4','/WX','/c','/std:c++17','/MACHINE:ARM64','/DLL','/INCREMENTAL:NO','set "CL="','set "_CL_="'):
            self.assertIn(required,commands)
        self.assertEqual(commands.count('"C:/VS/cl.exe"'),1)
        self.assertEqual(commands.count('"C:/VS/link.exe"'),1)
        self.assertNotIn('/wd',commands)
        self.assertNotIn('chcp',commands)
        with self.assertRaises(build.BuildError):
            build.compile_script(plan,Path('C:/합성/profile_query.cpp'),Path('C:/qa/query.obj'),Path('C:/qa/profile_query.dll'))

    def test_qa_root_is_fixed_and_existing_output_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with mock.patch.object(build,'ROOT',root):
                self.assertEqual(build.qa_root('x64'),root/'.work/native-tsf-profile/x64')
                with self.assertRaises(build.BuildError):build.qa_root('../dist')
                destination=build.qa_root('x64');destination.mkdir(parents=True)
                with self.assertRaises(build.BuildError):build.prepare_output('x64')

    def test_closed_receipt_rejects_changed_source_dll_binding_and_boolean_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with mock.patch.object(build,'ROOT',root):
                for name in build.SOURCES:
                    path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'synthetic source')
                qa=build.prepare_output('x64')
                dll=qa/'profile_query.dll';dll.write_bytes(image(dll=True,exports=build.EXPORTS))
                python=root/'python.exe';python.write_bytes(image())
                tools={}
                for name in ('cl','link'):
                    path=root/(name+'.exe');path.write_bytes(image())
                    tools[name]=build.pin_native_tool(path,'x64',check=lambda:None,compiler_mode='msvc')
                binding={'sourceCommit':'a'*40,'sourceRun':'123','runAttempt':'1','job':'native-e2e','repository':'ATLKR/OpenGeul'}
                value=dict(schemaVersion=2,architecture='x64',machine=0x8664,binding=binding,
                    sources=build.source_pins(),python=build.image_pin(python,'x64'),
                    library=build.image_pin(dll,'x64',dll=True),compiler=tools['cl'],linker=tools['link'],
                    exports=sorted(build.EXPORTS),checks=dict(compile=1,link=1,exports=1,negativeSmoke=1,retired=1),
                    setupLimitSeconds=180,sourceQualified=False,guiVerified=False)
                receipt=qa/'build-receipt.json'
                def run(row):
                    receipt.write_text(json.dumps(row))
                    return build.require_prepared(receipt,architecture='x64',native_python=python,binding=binding)
                result=run(value)
                self.assertEqual(set(result),{'dll','worker','nativePython','receipt'})
                with self.assertRaises(build.BuildError):run({**value,'schemaVersion':1})
                for case in range(7):
                    changed=copy.deepcopy(value)
                    if case==0:changed['unexpected']=1
                    elif case==1:changed['binding']['sourceRun']='124'
                    elif case==2:changed['checks']['negativeSmoke']=True
                    elif case==3:changed['library']['sha256']='0'*64
                    elif case==4:changed['sources'][build.SOURCES[0]]='0'*64
                    elif case==5:changed['python']['machine']=0xaa64
                    else:changed['sourceQualified']=True
                    with self.subTest(case=case),self.assertRaises(build.BuildError):run(changed)
                receipt.write_text(json.dumps(value)[:-1]+',"schemaVersion":1}')
                with self.assertRaises(build.BuildError):
                    build.require_prepared(receipt,architecture='x64',native_python=python,binding=binding)

    def test_suspended_job_assignment_cleanup_and_file_stdio_are_bounded(self):
        for mode in ('success','descendant','assignment-failed','timeout'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as folder:
                events=[];now=[1.];root=Path(folder);saved={};accounted=[False]
                class Kernel:
                    def CreateJobObjectW(self,*args):events.append('job');return 101
                    def SetInformationJobObject(self,job,kind,data,size):
                        self_outer.assertEqual(data._obj.basic.flags,0x2000);return 1
                    def AssignProcessToJobObject(self,job,process):
                        self_outer.assertEqual((job,process),(101,201));events.append('assign')
                        return int(mode!='assignment-failed')
                    def ResumeThread(self,thread):
                        self_outer.assertEqual(thread,202);events.append('resume')
                        os.write(saved['startup'].hStdOutput,b'{"synthetic":1}')
                        return 1
                    def WaitForSingleObject(self,process,ms):
                        self_outer.assertEqual(process,201)
                        self_outer.assertLessEqual(ms,1000)
                        if mode=='timeout':now[0]+=.2;return 258
                        return 0
                    def GetExitCodeProcess(self,process,result):result._obj.value=0;return 1
                    def QueryInformationJobObject(self,job,kind,data,size,out):
                        data._obj.active=int(mode=='descendant' and not accounted[0]);return 1
                    def TerminateJobObject(self,job,code):
                        self_outer.assertEqual(job,101);events.append('terminate-job');accounted[0]=True;return 1
                    def TerminateProcess(self,process,code):
                        self_outer.assertEqual(process,201);events.append('terminate-suspended');return 1
                    def CloseHandle(self,handle):events.append(('close',handle));return 1
                def create(exe,line,sa,ta,inherit,flags,env,cwd,startup):
                    events.append('create');saved['startup']=startup
                    self.assertEqual(env,{'SystemRoot':'synthetic'})
                    self.assertTrue(flags&4 and inherit)
                    self.assertEqual(set(startup.lpAttributeList),{'handle_list'})
                    return 201,202,301,302
                self_outer=self
                runner=build.NativeRunner.__new__(build.NativeRunner);runner.kernel=Kernel()
                fake_winapi=NS(CreateProcess=create);fake_msvcrt=NS(get_osfhandle=lambda fd:fd)
                budget=build.Budget(2,clock=lambda:now[0])
                with mock.patch.dict(sys.modules,{'_winapi':fake_winapi,'msvcrt':fake_msvcrt}), \
                     mock.patch.object(build.subprocess,'STARTUPINFO',lambda:NS(),create=True), \
                     mock.patch.object(build.subprocess,'STARTF_USESTDHANDLES',0x100,create=True), \
                     mock.patch.object(build.os,'set_handle_inheritable',lambda *a:None,create=True):
                    call=lambda:runner.capture(root/'tool.exe',['tool.exe'],cwd=root,env={'SystemRoot':'synthetic'},
                        budget=budget,limit=2,output=root/'capture',discard_stderr=True)
                    if mode in ('assignment-failed','timeout'):
                        with self.assertRaises(build.BuildError):call()
                    else:
                        code,raw=call();self.assertEqual((code,raw),(0,b'{"synthetic":1}'))
                self.assertLess(events.index('create'),events.index('assign'))
                if mode=='assignment-failed':
                    self.assertNotIn('resume',events);self.assertIn('terminate-suspended',events)
                else:self.assertLess(events.index('assign'),events.index('resume'))
                if mode in ('descendant','timeout'):self.assertIn('terminate-job',events)
                self.assertEqual([value for value in events if type(value)is tuple],
                    [('close',202),('close',201),('close',101)])
                self.assertLessEqual(now[0],budget.deadline+.2)

    def test_no_pipe_context_manager_or_subprocess_run_in_build(self):
        source=(ROOT/'e2e/native_tsf_profile/build.py').read_text()
        for forbidden in ('subprocess.PIPE','communicate(', 'subprocess.run(', 'with subprocess.Popen', 'os.environ.copy(', 'dict(os.environ', 'print(str(', 'traceback'):
            self.assertNotIn(forbidden,source)
        self.assertIn('CreateProcess',source)
        self.assertIn('ResumeThread',source)
        self.assertIn('AssignProcessToJobObject',source)
        self.assertIn('TerminateJobObject',source)


if __name__ == '__main__':unittest.main()
