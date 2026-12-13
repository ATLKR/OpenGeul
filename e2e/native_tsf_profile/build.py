"""Offline QA-only TSF DLL preparation; never a product or GUI qualification.

The stdlib native Python builds with installed native MSVC. Runtime queries have
an independent absolute 30-second budget; this setup cannot extend that clock.
"""
from __future__ import annotations
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import stat
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'suite/e2e'))
from native_compiler_tools import pin_native_tool

MACHINES = {'x64':0x8664, 'arm64':0xaa64}
CONTRACT_VERSION = 2
WIRE_BYTES = 312
EXPORTS = ('OpenGeulTsfProfileVersion', 'OpenGeulTsfProfileWireSize',
           'OpenGeulTsfProfileMachine', 'OpenGeulTsfProfileHook')
SOURCES = ('e2e/native_tsf_profile/build.py', 'e2e/native_tsf_profile/wire.h',
           'e2e/native_tsf_profile/profile_query.cpp', 'e2e/native_tsf_profile/worker.py',
           'e2e/native_tsf_profile/protocol.py', 'e2e/native_tsf_profile/mode_query.h', 'e2e/native_tsf_profile_adapter.py',
           'suite/e2e/native_compiler_tools.py')
ENV_NAMES = ('SystemRoot','WINDIR','SystemDrive','ComSpec','PATH','PATHEXT','TEMP','TMP',
             'ProgramFiles','ProgramFiles(x86)','ProgramW6432','CommonProgramFiles',
             'CommonProgramFiles(x86)','CommonProgramW6432','ProgramData',
             'USERPROFILE','LOCALAPPDATA','APPDATA','OS','NUMBER_OF_PROCESSORS',
             'PROCESSOR_ARCHITECTURE','PROCESSOR_IDENTIFIER','PROCESSOR_LEVEL','PROCESSOR_REVISION')
SETUP_SECONDS = 180
MAX_IMAGE = 128*1024*1024
MAX_CAPTURE = 1024*1024


class BuildError(RuntimeError):
    def __init__(self, code, *, file_role_code=0, read_guard_code=0, stat_mismatch_mask=0):
        self.code = int(code)
        self.file_role_code=file_role_code
        self.read_guard_code=read_guard_code
        self.stat_mismatch_mask=stat_mismatch_mask
        super().__init__('native_tsf_build_'+str(self.code))


def need(value, code=1):
    if not value: raise BuildError(code)


class Budget:
    def __init__(self, seconds, *, clock=time.monotonic):
        need(type(seconds) in (int,float) and 0 < seconds <= SETUP_SECONDS)
        self.clock = clock
        self.deadline = clock()+seconds
    def remaining(self):
        value = self.deadline-self.clock()
        need(value > 0, 2)
        return value
    def check(self): self.remaining()


def environment():
    # Never iterate/copy the actual environment, including during diagnostics.
    return {name:value for name in ENV_NAMES if (value:=os.environ.get(name)) is not None}


def plain(value):
    path = Path(value)
    need(path.is_absolute() and '..' not in path.parts, 3)
    need(not any(c in str(path) for c in '%!&|<>^\r\n"\0'), 3)
    for part in (path,*path.parents):
        need(not part.is_symlink() and not getattr(part,'is_junction',lambda:False)(), 3)
        if part.exists(): need(not getattr(part.stat(),'st_file_attributes',0)&0x400, 3)
    return path


def read(path, cap, check=lambda:None, *, file_role=0):
    # Roles: 0 unknown/public QA input, 1 native Python, 2 cmd.exe, 3 vswhere.
    need(type(file_role)is int and 0<=file_role<=3)
    def require_read(value, guard, mask=0):
        if not value:raise BuildError(4,file_role_code=file_role,read_guard_code=guard,stat_mismatch_mask=mask)
    def identity(info, *, same_kind=False):
        # Windows Python3.12 path ctime is creation; fstat ctime is change time.
        # Birthtime joins path/FD identities; each API's ctime must remain stable.
        fields=('st_dev','st_ino','st_size','st_mtime_ns',
                'st_birthtime_ns' if os.name=='nt' else 'st_ctime_ns')
        if same_kind and os.name=='nt':fields+=('st_ctime_ns',)
        try:values=tuple(getattr(info,name) for name in fields)
        except (AttributeError,TypeError):require_read(False,8)
        require_read(all(type(v)is int for v in values),8)
        return values
    def unchanged(first, second, guard):
        mask=sum(1<<index for index,(a,b) in enumerate(zip(first,second)) if a!=b)
        require_read(len(first)==len(second) and mask==0,guard,mask)
    path=plain(path);check();before=path.stat()
    require_read(path.is_file(),1)
    require_read(0<before.st_size<=cap,2)
    original=identity(before,same_kind=True)
    chunks=[];total=0
    with path.open('rb') as stream:
        held=os.fstat(stream.fileno());require_read(stat.S_ISREG(held.st_mode),1)
        unchanged(identity(before),identity(held),3)
        held_identity=identity(held,same_kind=True)
        while True:
            check();raw=stream.read(min(1024*1024,cap+1-total))
            if not raw:break
            total+=len(raw);require_read(total<=cap,7);chunks.append(raw)
        unchanged(held_identity,identity(os.fstat(stream.fileno()),same_kind=True),4)
    check();unchanged(original,identity(path.stat(),same_kind=True),5)
    require_read(total==before.st_size,6)
    return b''.join(chunks)


def pe(raw, architecture, *, dll):
    """Reject foreign/managed images and forwarded or non-code DLL exports."""
    try:
        need(architecture in MACHINES and 152<=len(raw)<=MAX_IMAGE and raw[:2]==b'MZ',5)
        def u16(at):return struct.unpack_from('<H',raw,at)[0]
        def u32(at):return struct.unpack_from('<I',raw,at)[0]
        at=u32(60);need(64<=at<=len(raw)-264 and raw[at:at+4]==b'PE\0\0',5)
        machine,count,opt_size,flags=u16(at+4),u16(at+6),u16(at+20),u16(at+22)
        opt=at+24
        need(machine==MACHINES[architecture] and 1<=count<=96 and opt_size>=240
             and opt+opt_size+40*count<=len(raw) and flags&2 and bool(flags&0x2000)==dll
             and u16(opt)==0x20b and 15<=u32(opt+108)<=16,5)
        need(struct.unpack_from('<II',raw,opt+112+14*8)==(0,0),5)
        sections=opt+opt_size;headers=u32(opt+60)
        def mapped(rva,size, *, code=False):
            need(type(rva)is int and rva>0 and size>0,5)
            if not code and rva<headers and rva+size<=min(headers,len(raw)):return rva
            for index in range(count):
                p=sections+index*40;va,n,start=u32(p+12),u32(p+16),u32(p+20)
                if va<=rva and rva+size<=va+n and start+rva-va+size<=len(raw):
                    need(not code or u32(p+36)&0x20000000,5)
                    return start+rva-va
            raise BuildError(5)
        found=[]
        if dll:
            rva,size=u32(opt+112),u32(opt+116);need(size>=40,5)
            table=mapped(rva,40);functions,names=u32(table+20),u32(table+24)
            need(names==functions==len(EXPORTS),5)
            addresses=mapped(u32(table+28),functions*4)
            strings=mapped(u32(table+32),names*4);ordinals=mapped(u32(table+36),names*2)
            for index in range(names):
                pos=mapped(u32(strings+index*4),1)
                end=raw.find(b'\0',pos,min(pos+129,len(raw)));need(end>=pos,5)
                name=raw[pos:end].decode('ascii');ordinal=u16(ordinals+index*2)
                need(ordinal<functions and name not in found,5)
                address=u32(addresses+ordinal*4)
                need(not rva<=address<rva+size,5);mapped(address,1,code=True)
                found.append(name)
            need(set(found)==set(EXPORTS),5)
        return {'machine':machine,'exports':sorted(found)}
    except BuildError: raise
    except Exception: raise BuildError(5) from None


def image_pin(path, architecture, *, dll=False, check=lambda:None, file_role=0):
    path=plain(path);raw=read(path,MAX_IMAGE,check,file_role=file_role)
    result=pe(raw,architecture,dll=dll)
    return {'path':str(path),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'machine':result['machine']}


def qa_root(architecture):
    need(architecture in MACHINES,6)
    return plain(ROOT/'.work/native-tsf-profile'/architecture)


def prepare_output(architecture):
    root=qa_root(architecture)
    need(not root.exists(),6)
    root.mkdir(parents=True)
    return root


def source_pins(check=lambda:None):
    return {name:hashlib.sha256(read(ROOT/name,2*1024*1024,check)).hexdigest() for name in SOURCES}


def binding_from_environment(architecture):
    value={name:os.environ.get(key) for name,key in
           (('sourceCommit','GITHUB_SHA'),('sourceRun','GITHUB_RUN_ID'),('runAttempt','GITHUB_RUN_ATTEMPT'),
            ('job','GITHUB_JOB'),('repository','GITHUB_REPOSITORY'))}
    validate_binding(value,architecture)
    return value


def validate_binding(value, architecture):
    need(type(value)is dict and set(value)=={'sourceCommit','sourceRun','runAttempt','job','repository'},7)
    need(type(value['sourceCommit'])is str and re.fullmatch('[0-9a-f]{40}',value['sourceCommit'])
         and type(value['sourceRun'])is str and re.fullmatch('[1-9][0-9]{0,19}',value['sourceRun'])
         and value['runAttempt']=='1' and value['repository']=='ATLKR/OpenGeul'
         and value['job']=={'x64':'native-e2e','arm64':'native-e2e-arm64'}.get(architecture),7)


def require_prepared(receipt_path, *, architecture, native_python, binding, check=lambda:None):
    """Read-only admission under the caller's runtime clock. No process/COM calls."""
    check();validate_binding(binding,architecture)
    root=qa_root(architecture);receipt_path=plain(receipt_path)
    need(receipt_path==root/'build-receipt.json',8)
    def unique(pairs):
        value={}
        for key,item in pairs:
            need(key not in value,8);value[key]=item
        return value
    try:value=json.loads(read(receipt_path,16*1024,check).decode('utf-8'),object_pairs_hook=unique)
    except BuildError:raise
    except Exception:raise BuildError(8) from None
    need(type(value)is dict and set(value)=={'schemaVersion','architecture','machine','binding','sources','python',
         'library','compiler','linker','exports','checks','setupLimitSeconds','sourceQualified','guiVerified'},8)
    need(type(value['schemaVersion'])is int and value['schemaVersion']==CONTRACT_VERSION
         and value['architecture']==architecture and type(value['machine'])is int and value['machine']==MACHINES[architecture]
         and value['binding']==binding and value['setupLimitSeconds']==SETUP_SECONDS
         and value['sourceQualified']is False and value['guiVerified']is False,8)
    need(value['sources']==source_pins(check) and value['exports']==sorted(EXPORTS),8)
    expected_checks=dict(compile=1,link=1,exports=1,negativeSmoke=1,retired=1)
    need(type(value['checks'])is dict and value['checks']==expected_checks
         and all(type(v)is int for v in value['checks'].values()),8)
    need(value['python']==image_pin(native_python,architecture,check=check,file_role=1),8)
    library=root/'profile_query.dll'
    need(value['library']==image_pin(library,architecture,dll=True,check=check),8)
    for key,name in (('compiler','cl.exe'),('linker','link.exe')):
        pin=value[key]
        need(type(pin)is dict and set(pin)=={'path','bytes','sha256','machine'} and Path(pin['path']).name==name,8)
        need(pin==pin_native_tool(plain(pin['path']),architecture,check=check,compiler_mode='msvc'),8)
    check()
    return {'dll':str(library),'worker':str(plain(ROOT/'e2e/native_tsf_profile/worker.py')),
            'nativePython':str(plain(native_python)),'receipt':value}


class NativeRunner:
    """Suspended CreateProcess + retained kill-on-close Job, before any code runs.

    Input/output are regular files; stderr is a regular capture or NUL. Accounting must
    reach zero within the original setup budget; no PIPE reader or unbounded join.
    """
    def __init__(self):
        need(sys.platform=='win32',9)
        self.kernel=C.WinDLL('kernel32',use_last_error=True)
        H,U,B=C.c_void_p,C.c_uint32,C.c_int32
        for name,args,result in (
            ('CreateJobObjectW',[H,C.c_wchar_p],H),('SetInformationJobObject',[H,C.c_int,H,U],B),
            ('AssignProcessToJobObject',[H,H],B),('ResumeThread',[H],U),
            ('WaitForSingleObject',[H,U],U),('GetExitCodeProcess',[H,C.POINTER(U)],B),
            ('TerminateJobObject',[H,U],B),('TerminateProcess',[H,U],B),
            ('QueryInformationJobObject',[H,C.c_int,H,U,H],B),('CloseHandle',[H],B)):
            api=getattr(self.kernel,name);api.argtypes=args;api.restype=result

    def capture(self, executable, argv, *, cwd, env, budget, limit, output, stdin=None, discard_stderr=False):
        import _winapi
        import msvcrt
        class Limits(C.Structure):
            _fields_=[('processTime',C.c_int64),('jobTime',C.c_int64),('flags',C.c_uint32),
                      ('minSet',C.c_size_t),('maxSet',C.c_size_t),('activeLimit',C.c_uint32),
                      ('affinity',C.c_size_t),('priority',C.c_uint32),('scheduling',C.c_uint32)]
        class Extended(C.Structure):
            _fields_=[('basic',Limits),('io',C.c_uint64*6),('processMemory',C.c_size_t),
                      ('jobMemory',C.c_size_t),('peakProcessMemory',C.c_size_t),('peakJobMemory',C.c_size_t)]
        class Accounting(C.Structure):
            _fields_=[('times',C.c_int64*4),('faults',C.c_uint32),('total',C.c_uint32),
                      ('active',C.c_uint32),('terminated',C.c_uint32)]
        job=process=thread=None;assigned=False;complete=False;code=None
        output=plain(output);need(not output.exists(),10)
        phase_end=min(budget.deadline,budget.clock()+limit)
        need(phase_end-budget.clock()>1,2)
        # The child may inherit only these exact regular file handles.
        incoming=plain(stdin) if stdin else plain(Path(cwd)/('stdin-'+output.name))
        if stdin is None:incoming.write_bytes(b'')
        try:
            with incoming.open('rb') as src, output.open('xb',buffering=0) as dst, open(os.devnull,'wb') as discarded:
                stdio=[msvcrt.get_osfhandle(stream.fileno()) for stream in (src,dst,discarded if discard_stderr else dst)]
                handles=list(dict.fromkeys(stdio))
                startup=subprocess.STARTUPINFO();startup.dwFlags=subprocess.STARTF_USESTDHANDLES
                startup.hStdInput,startup.hStdOutput,startup.hStdError=stdio
                startup.lpAttributeList={'handle_list':handles}
                job=self.kernel.CreateJobObjectW(None,None);need(job,11)
                extended=Extended();extended.basic.flags=0x2000
                need(self.kernel.SetInformationJobObject(job,9,C.byref(extended),C.sizeof(extended)),11)
                try:
                    for handle in handles:os.set_handle_inheritable(handle,True)
                    command_line=subprocess.list2cmdline(argv) if type(argv)is list else argv
                    need(type(command_line)is str and '\0'not in command_line,10)
                    process,thread,_,_=_winapi.CreateProcess(str(executable),command_line,None,None,
                        True,0x4|0x400|0x08000000,env,str(cwd),startup)
                finally:
                    for handle in handles:os.set_handle_inheritable(handle,False)
                need(self.kernel.AssignProcessToJobObject(job,process),11);assigned=True
                need(self.kernel.ResumeThread(thread)==1,11)
                while True:
                    budget.check();need(output.stat().st_size<=MAX_CAPTURE,10)
                    remaining=phase_end-budget.clock()-1
                    if remaining<=0:raise BuildError(2)
                    waited=self.kernel.WaitForSingleObject(process,min(50,max(1,int(remaining*1000))))
                    need(waited in (0,258),11)
                    if waited==0:break
                result=C.c_uint32();need(self.kernel.GetExitCodeProcess(process,C.byref(result)),11)
                code=result.value
                account=Accounting()
                need(self.kernel.QueryInformationJobObject(job,1,C.byref(account),C.sizeof(account),None),11)
                if account.active:
                    need(self.kernel.TerminateJobObject(job,1),11)
                    while account.active:
                        need(budget.clock()<phase_end,2)
                        need(self.kernel.QueryInformationJobObject(job,1,C.byref(account),C.sizeof(account),None),11)
                        if account.active:time.sleep(.005)
                complete=True
        finally:
            closed=True
            if not complete and process:
                try:
                    # An unassigned process is still suspended; never reopen a PID.
                    ended=self.kernel.TerminateJobObject(job,1) if assigned else self.kernel.TerminateProcess(process,1)
                    if not ended:closed=False
                    remaining=max(0,min(1,phase_end-budget.clock(),budget.deadline-budget.clock()))
                    if self.kernel.WaitForSingleObject(process,int(remaining*1000))!=0:closed=False
                except Exception:closed=False
            for handle in (thread,process,job):
                if handle:
                    try:
                        if not self.kernel.CloseHandle(handle):closed=False
                    except Exception:closed=False
            if not closed:raise BuildError(11)
        budget.check();raw=read(output,MAX_CAPTURE,budget.check) if output.stat().st_size else b''
        output.unlink()
        return code,raw


def compile_script(plan, source, obj, library):
    arch=plan['arch'];phase=library.parent/'compile.phase'
    lines=['@echo off','call "'+str(plan['devcmd'])+'" -no_logo -arch='+arch+' -host_arch='+arch,
           'if errorlevel 1 exit /b %errorlevel%','>"'+str(phase)+'" echo 1','set "CL="','set "_CL_="',
           '"'+str(plan['cl']['path'])+'" /nologo /c /std:c++17 /O2 /MT /EHsc /utf-8 /W4 /WX /DUNICODE /D_UNICODE /Fo"'+str(obj)+'" "'+str(source)+'"',
           'if errorlevel 1 exit /b %errorlevel%','>>"'+str(phase)+'" echo 2',
           '"'+str(plan['link']['path'])+'" /NOLOGO /DLL /INCREMENTAL:NO /MACHINE:'+arch.upper()+
           ' /OUT:"'+str(library)+'" "'+str(obj)+'" user32.lib ole32.lib oleaut32.lib uuid.lib',
           'if errorlevel 1 exit /b %errorlevel%','>>"'+str(phase)+'" echo 3','exit /b 0']
    # No console/code-page mutation: this hidden setup accepts ASCII batch paths
    # only; C++ input remains /utf-8. A non-ASCII installed path fails closed.
    script='\r\n'.join(lines)+'\r\n'
    need(script.isascii(),3)
    return script


def prepare(architecture, progress=None):
    progress={} if progress is None else progress
    progress['stageCode']=1
    need(sys.platform=='win32' and architecture in MACHINES,9)
    budget=Budget(SETUP_SECONDS);root=prepare_output(architecture)
    progress['stageCode']=2
    binding=binding_from_environment(architecture);sources=source_pins(budget.check)
    progress['stageCode']=3
    python=image_pin(sys.executable,architecture,check=budget.check,file_role=1)
    env=environment();kernel=C.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.argtypes=[];kernel.GetCurrentProcess.restype=C.c_void_p
    kernel.IsWow64Process2.argtypes=[C.c_void_p,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16)]
    kernel.IsWow64Process2.restype=C.c_int32
    process,native=C.c_uint16(),C.c_uint16()
    need(kernel.IsWow64Process2(kernel.GetCurrentProcess(),C.byref(process),C.byref(native))
         and process.value==0 and native.value==MACHINES[architecture],9)
    command=plain(Path(env['SystemRoot'])/'System32/cmd.exe')
    command_pin=image_pin(command,architecture,check=budget.check,file_role=2)
    vswhere=plain(Path(env['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe')
    read(vswhere,16*1024*1024,budget.check,file_role=3)  # vswhere may be x86; it is discovery, never the admitted compiler.
    progress['stageCode']=4
    runner=NativeRunner()
    component='Microsoft.VisualStudio.Component.VC.Tools.'+('ARM64' if architecture=='arm64' else 'x86.x64')
    code,raw=runner.capture(vswhere,[str(vswhere),'-latest','-products','*','-version','[17.0,19.0)',
        '-requires',component,'-format','json','-utf8'],cwd=root,env=env,budget=budget,limit=15,output=root/'discovery.capture')
    need(code==0,12)
    try:instances=json.loads(raw.decode('utf-8-sig'))
    except Exception:raise BuildError(12) from None
    need(type(instances)is list and len(instances)==1 and type(instances[0])is dict,12)
    instance=instances[0]
    need(re.fullmatch(r'(17|18)\.\d+(?:\.\d+){1,2}',instance.get('installationVersion','')),12)
    installation=plain(instance['installationPath'])
    version=read(installation/'VC/Auxiliary/Build/Microsoft.VCToolsVersion.default.txt',256,budget.check).decode('utf-8-sig').strip()
    need(re.fullmatch(r'14\.\d+\.\d+(?:\.\d+)?',version),12)
    binary=installation/'VC/Tools/MSVC'/version/'bin'/('Host'+architecture)/architecture
    progress['stageCode']=5
    tools={name:pin_native_tool(plain(binary/(name+'.exe')),architecture,check=budget.check,compiler_mode='msvc') for name in ('cl','link')}
    devcmd=plain(installation/'Common7/Tools/VsDevCmd.bat');dev_hash=hashlib.sha256(read(devcmd,1024*1024,budget.check)).hexdigest()
    source=plain(ROOT/'e2e/native_tsf_profile/profile_query.cpp');obj=root/'profile_query.obj';library=root/'profile_query.dll'
    plan=dict(arch=architecture,devcmd=devcmd,**tools)
    batch=root/'compile.cmd';batch.write_text(compile_script(plan,source,obj,library),encoding='utf-8',newline='')
    # CMD /s /c needs this additional quoted pair around the owned batch path.
    command_line='"'+str(command)+'" /d /v:off /s /c ""'+str(batch)+'""'
    progress['stageCode']=6
    need(command_pin==image_pin(command,architecture,check=budget.check,file_role=2),13)
    code,raw=runner.capture(command,command_line,cwd=root,env=env,budget=budget,limit=120,output=root/'compile.capture')
    if code:
        codes=sorted({int(m) for m in re.findall(rb'\b(?:C|LNK)([0-9]{4})\b',raw)})[:16]
        print(json.dumps(dict(schemaVersion=CONTRACT_VERSION,buildCode=13,exitCode=code,diagnosticCodes=codes),separators=(',',':')),flush=True)
        raise BuildError(13)
    need(read(root/'compile.phase',16,budget.check).splitlines()==[b'1',b'2',b'3'],13)
    need(command_pin==image_pin(command,architecture,check=budget.check,file_role=2),13)
    need(hashlib.sha256(read(devcmd,1024*1024,budget.check)).hexdigest()==dev_hash,13)
    for name in tools:
        need(tools[name]==pin_native_tool(binary/(name+'.exe'),architecture,check=budget.check,compiler_mode='msvc'),13)
    progress['stageCode']=7
    library_pin=image_pin(library,architecture,dll=True,check=budget.check)
    worker=ROOT/'e2e/native_tsf_profile/worker.py'
    progress['stageCode']=8
    code,raw=runner.capture(sys.executable,[sys.executable,'-I','-B','-X','utf8',str(worker),'--negative-smoke',str(library)],
        cwd=root,env=env,budget=budget,limit=15,output=root/'negative.capture',discard_stderr=True)
    expected={'schemaVersion':CONTRACT_VERSION,'negativeSmoke':1,'machine':MACHINES[architecture],'wireBytes':WIRE_BYTES,
              'version':CONTRACT_VERSION,'rejected':4,'hookAttempts':0,'success':1}
    try:smoke=json.loads(raw.decode('ascii'))
    except Exception:raise BuildError(14) from None
    need(code==0 and type(smoke)is dict and smoke==expected and all(type(v)is int for v in smoke.values()),14)
    need(source_pins(budget.check)==sources and python==image_pin(sys.executable,architecture,check=budget.check,file_role=1)
         and library_pin==image_pin(library,architecture,dll=True,check=budget.check),15)
    value=dict(schemaVersion=CONTRACT_VERSION,architecture=architecture,machine=MACHINES[architecture],binding=binding,sources=sources,
        python=python,library=library_pin,compiler=tools['cl'],linker=tools['link'],exports=sorted(EXPORTS),
        checks=dict(compile=1,link=1,exports=1,negativeSmoke=1,retired=1),setupLimitSeconds=SETUP_SECONDS,
        sourceQualified=False,guiVerified=False)
    progress['stageCode']=9
    receipt=root/'build-receipt.json'
    with receipt.open('x',encoding='utf-8') as stream:json.dump(value,stream,sort_keys=True,separators=(',',':'))
    require_prepared(receipt,architecture=architecture,native_python=sys.executable,binding=binding,check=budget.check)
    print(json.dumps(dict(schemaVersion=CONTRACT_VERSION,buildCode=0,machine=MACHINES[architecture],compile=1,link=1,exports=1,
        negativeSmoke=1,retired=1,sourceQualified=0,guiVerified=0),separators=(',',':')),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--architecture',required=True,choices=tuple(MACHINES))
    args=parser.parse_args()
    progress={'stageCode':0}
    try:prepare(args.architecture,progress)
    except Exception as error:
        numeric=lambda value:value if type(value)is int and -(2**31)<=value<2**32 else 0
        print(json.dumps(dict(schemaVersion=CONTRACT_VERSION,buildCode=error.code if isinstance(error,BuildError) else 99,
            stageCode=progress['stageCode'],errorTypeCode=1 if isinstance(error,BuildError) else 2 if isinstance(error,OSError) else 3,
            errno=numeric(error.errno) if isinstance(error,OSError) else 0,
            winerror=numeric(getattr(error,'winerror',None)) if isinstance(error,OSError) else 0,
            fileRoleCode=error.file_role_code if isinstance(error,BuildError) else 0,
            readGuardCode=error.read_guard_code if isinstance(error,BuildError) else 0,
            statMismatchMask=error.stat_mismatch_mask if isinstance(error,BuildError) else 0),separators=(',',':')),flush=True)
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
