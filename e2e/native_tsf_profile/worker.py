"""Native stdlib sidecar. Private regular-file numeric IPC; never application input."""
from __future__ import annotations

import ctypes as C
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import struct
import sys

_spec = importlib.util.spec_from_file_location('_owned_tsf_protocol', Path(__file__).with_name('protocol.py'))
p = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p)


class Failure(Exception):
    def __init__(self, code): self.code = code


def run_query(request, port, dll_path):
    row = {key:request[key] for key in p.REQUEST_FIELDS}
    row.update({key:0 for key in p.RESPONSE_FIELDS if key not in row})
    row.update(nativeStatus=p.UNKNOWN_HRESULT, managerHresult=p.UNKNOWN_HRESULT, activeHresult=p.UNKNOWN_HRESULT)
    row.update(p.empty_mode())
    mapped = False
    def fail(code):
        if row['status'] == 0: row['status'] = code
    def bounded(operation):
        if not request['startedTick'] <= port.tick() < request['deadlineTick']: raise Failure(10)
        result = operation()
        if not request['startedTick'] <= port.tick() < request['deadlineTick']: raise Failure(10)
        return result
    try:
        p.decode_request(p.encode_request(request), now_tick=port.tick())
        owner = bounded(port.owner)
        row['workerPid'],row['workerTid'],row['workerCreated'] = owner
        bounded(lambda: port.check_target(request));row['workerPreChecked']=1
        bounded(lambda: port.load_dll(dll_path,request))
        bounded(lambda: port.create_mapping(request,owner));mapped=True
        bounded(lambda: port.install_hook(request));row['hookInstalled']=1
        bounded(lambda: port.send_query(request));row['dispatchReturned']=1
        bounded(lambda: port.check_target(request));row['workerPostChecked']=1
    except Failure as error:
        fail(error.code if type(error.code) is int and 1 <= error.code <= 10 else 9)
    except ValueError: fail(10 if port.tick() >= request['deadlineTick'] else 1)
    except BaseException: fail(9)
    finally:
        # Native acquisition may succeed just before its post-call budget check.
        # Cleanup follows actual owned resources, never a completed-step flag.
        try: row['hookRemoved']=int(port.remove_hook())
        except BaseException: fail(8)
        try: row['quiescent']=int(port.quiesce(request,bool(row['dispatchReturned'] and row['hookRemoved'])))
        except BaseException: fail(8)
        if mapped:
            try:
                facts=port.snapshot()
                names=('nativeStatus','nativeAck','nativePhase','callbackCount','rejectionCount','activeCallbacks',
                    'callbackPid','callbackTid','preChecked','postChecked','managerHresult','activeHresult',
                    'profileType','languageId','layout','profileLayout','targetCleanupAck',
                    *(f'clsid{i}' for i in range(4)),*(f'profile{i}' for i in range(4)),*p.MODE_FIELDS)
                for key in names: row[key]=facts[key]
            except BaseException: fail(7)
        for field, cleanup in (('mappingClosed',port.close_mapping),('dllReleased',port.release_dll),('handlesClosed',port.close_handles)):
            try: row[field]=int(cleanup())
            except BaseException: fail(8)
        try:
            diagnostics=port.hook_diagnostics()
            for key in ('win32ApiCode','win32ErrorKnown','win32Error'): row[key]=diagnostics[key]
        except BaseException: fail(8)
        try: row['finishedTick']=port.tick()
        except BaseException: fail(9)
    if not request['startedTick'] <= row['finishedTick'] < request['deadlineTick']: fail(10)
    if any(row[key] != 0 for key in ('nativeStatus','managerHresult','activeHresult','rejectionCount','activeCallbacks')): fail(7)
    if any(row[key] != 1 for key in ('nativeAck','callbackCount','preChecked','postChecked','workerPreChecked','workerPostChecked')): fail(7)
    if row['nativePhase'] != 2 or (row['callbackPid'],row['callbackTid']) != (request['focusPid'],request['focusTid']): fail(7)
    if any(row[key] != 1 for key in ('hookInstalled','dispatchReturned','hookRemoved','quiescent',
            'mappingClosed','dllReleased','handlesClosed','targetCleanupAck')): fail(8)
    if (row['win32ApiCode'],row['win32ErrorKnown'],row['win32Error'])!=(0,1,0): fail(8)
    row['cleanupAck']=int(row['status']==0)
    return row


class FileTime(C.Structure):
    _fields_=[('low',C.c_uint32),('high',C.c_uint32)]


class GuiInfo(C.Structure):
    _fields_=[('cbSize',C.c_uint32),('flags',C.c_uint32)]+[(key,C.c_void_p) for key in
        ('active','focus','capture','menu','move','caret')]+[('rectangle',C.c_int32*4)]


class Message(C.Structure):
    _fields_=[('hwnd',C.c_void_p),('message',C.c_uint32),('wparam',C.c_uint64),('lparam',C.c_int64),
        ('time',C.c_uint32),('point',C.c_int32*2),('private',C.c_uint32)]


class FileInfo(C.Structure):
    _fields_=[('attributes',C.c_uint32),('created',FileTime),('accessed',FileTime),('written',FileTime),
        ('volume',C.c_uint32),('sizeHigh',C.c_uint32),('sizeLow',C.c_uint32),
        ('links',C.c_uint32),('indexHigh',C.c_uint32),('indexLow',C.c_uint32)]


class WinPort:
    def __init__(self, deadline):
        if os.name != 'nt' or C.sizeof(C.c_void_p) != 8: raise Failure(2)
        self.deadline=deadline;self.handles=[];self.dll=None;self.mapping=0;self.view=0;self.state=None
        self.hook=0;self.config=None;self.target_cleanup=0;self.machine=0
        self._win32_failure=False;self._win32_api=0;self._win32_known=0;self._win32_error=0
        self.kernel=C.WinDLL('kernel32',use_last_error=True)
        self.user=C.WinDLL('user32',use_last_error=True)
        h=C.c_void_p;u=C.c_uint32;q=C.c_uint64;i=C.c_int32
        for name,args,result in (
                ('GetTickCount64',[],q),('GetCurrentProcess',[],h),('GetCurrentProcessId',[],u),('GetCurrentThreadId',[],u),
                ('OpenProcess',[u,i,u],h),('OpenThread',[u,i,u],h),('GetProcessIdOfThread',[h],u),
                ('GetProcessTimes',[h,*([C.POINTER(FileTime)]*4)],i),('GetThreadTimes',[h,*([C.POINTER(FileTime)]*4)],i),
                ('IsWow64Process2',[h,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16)],i),
                ('WaitForSingleObject',[h,u],u),('CloseHandle',[h],i),('GetFileAttributesW',[C.c_wchar_p],u),
                ('GetFileInformationByHandle',[h,C.POINTER(FileInfo)],i),
                ('CreateFileW',[C.c_wchar_p,u,u,h,u,u,h],h),('CreateFileMappingW',[h,h,u,u,u,C.c_wchar_p],h),
                ('MapViewOfFile',[h,u,u,u,C.c_size_t],h),('UnmapViewOfFile',[h],i),('FreeLibrary',[h],i)):
            fn=getattr(self.kernel,name);fn.argtypes=args;fn.restype=result
        for name,args,result in (
                ('GetWindowThreadProcessId',[h,C.POINTER(u)],u),('IsWindow',[h],i),('GetAncestor',[h,u],h),
                ('GetForegroundWindow',[],h),('GetGUIThreadInfo',[u,C.POINTER(GuiInfo)],i),
                ('RegisterWindowMessageW',[C.c_wchar_p],u),('PeekMessageW',[C.POINTER(Message),h,u,u,u],i),
                ('SetWindowsHookExW',[i,h,h,u],h),('UnhookWindowsHookEx',[h],i),
                ('SendMessageTimeoutW',[h,u,C.c_size_t,C.c_ssize_t,u,u,C.POINTER(C.c_size_t)],C.c_ssize_t)):
            fn=getattr(self.user,name);fn.argtypes=args;fn.restype=result

    def tick(self): return int(self.kernel.GetTickCount64())
    def alive(self):
        if self.tick() >= self.deadline: raise Failure(10)
    def call(self, function, *args):
        self.alive();value=function(*args);self.alive();return value
    def handle(self, value):
        if not value or value == C.c_void_p(-1).value: raise Failure(4)
        self.handles.append(value);return value
    def acquire_handle(self, function, *args):
        self.alive();value=self.handle(function(*args));self.alive();return value
    def acquire_slot(self, name, function, *args):
        self.alive();value=function(*args);setattr(self,name,value);self.alive();return value
    def _observe_hook_result(self, api, succeeded):
        # WinDLL(use_last_error=True) preserves the native error on this thread.
        # Read it immediately on documented API failure, before any tick/API call.
        known,error=1,0
        if not succeeded:
            try:
                value=C.get_last_error()
                if type(value) is int and 0<=value<2**32: error=value
                else: known=0
            except BaseException: known=0
        if getattr(self,'_win32_failure',False): return
        self._win32_api=0 if succeeded else api
        self._win32_known=known;self._win32_error=error
        self._win32_failure=not succeeded
    def hook_diagnostics(self):
        api=getattr(self,'_win32_api',0);known=getattr(self,'_win32_known',0);error=getattr(self,'_win32_error',0)
        if (type(api) is not int or api not in (0,1,2) or type(known) is not int or known not in (0,1)
                or type(error) is not int or not 0<=error<2**32 or ((not known or api==0) and error)):
            api,known,error=0,0,0
        return dict(win32ApiCode=api,win32ErrorKnown=known,win32Error=error)
    def creation(self, handle, thread=False):
        values=[FileTime() for unused in range(4)]
        fn=self.kernel.GetThreadTimes if thread else self.kernel.GetProcessTimes
        if not self.call(fn,handle,*[C.byref(value) for value in values]): raise Failure(4)
        return (int(values[0].high)<<32)|values[0].low
    def native(self, handle):
        process,native=C.c_uint16(),C.c_uint16()
        if not self.call(self.kernel.IsWow64Process2,handle,C.byref(process),C.byref(native)) or process.value:
            raise Failure(2)
        return int(native.value)
    def owner(self):
        current=self.call(self.kernel.GetCurrentProcess)
        self.machine=self.native(current)
        return (int(self.call(self.kernel.GetCurrentProcessId)),int(self.call(self.kernel.GetCurrentThreadId)),self.creation(current))
    def check_target(self, request):
        if self.machine != request['machine']: raise Failure(2)
        if not hasattr(self,'root_handle'):
            self.root_handle=self.acquire_handle(self.kernel.OpenProcess,0x101000,False,request['rootPid'])
            self.focus_handle=self.acquire_handle(self.kernel.OpenProcess,0x101000,False,request['focusPid'])
            self.thread_handle=self.acquire_handle(self.kernel.OpenThread,0x100800,False,request['focusTid'])
        for handle,prefix in ((self.root_handle,'root'),(self.focus_handle,'focus')):
            if self.call(self.kernel.WaitForSingleObject,handle,0)!=258 or self.creation(handle)!=request[prefix+'Created'] or self.native(handle)!=request['machine']:
                raise Failure(4)
        if (self.call(self.kernel.WaitForSingleObject,self.thread_handle,0)!=258
                or self.call(self.kernel.GetProcessIdOfThread,self.thread_handle)!=request['focusPid']
                or self.creation(self.thread_handle,True)!=request['focusThreadCreated']): raise Failure(4)
        for prefix in ('root','focus'):
            owner=C.c_uint32()
            if not self.call(self.user.IsWindow,request[prefix+'Hwnd']): raise Failure(4)
            tid=self.call(self.user.GetWindowThreadProcessId,request[prefix+'Hwnd'],C.byref(owner))
            if (owner.value,tid)!=(request[prefix+'Pid'],request[prefix+'Tid']): raise Failure(4)
            info=GuiInfo(cbSize=C.sizeof(GuiInfo))
            if not self.call(self.user.GetGUIThreadInfo,tid,C.byref(info)): raise Failure(4)
            if info.flags&0x1e or info.capture or info.menu or info.move: raise Failure(4)
            if prefix=='focus' and info.focus!=request['focusHwnd']: raise Failure(4)
        if (self.call(self.user.GetAncestor,request['focusHwnd'],2)!=request['rootHwnd']
                or self.call(self.user.GetForegroundWindow)!=request['rootHwnd']): raise Failure(4)

    def load_dll(self, path, request):
        path=Path(path)
        if not path.is_absolute() or path.name.lower()!='profile_query.dll': raise Failure(3)
        for entry in (path,*path.parents):
            attributes=self.call(self.kernel.GetFileAttributesW,str(entry))
            if attributes==0xffffffff or attributes&0x400: raise Failure(3)
        locked=self.acquire_handle(self.kernel.CreateFileW,str(path),0x80000000,1,None,3,0x200080,None)
        info=FileInfo()
        if (not self.call(self.kernel.GetFileInformationByHandle,locked,C.byref(info))
                or info.attributes&0x400 or info.sizeHigh or not 0<info.sizeLow<=16*1024*1024): raise Failure(3)
        self.alive()
        digest=hashlib.sha256();data=bytearray()
        with path.open('rb') as stream:
            while True:
                self.alive();block=stream.read(65536);self.alive()
                if not block: break
                data.extend(block);digest.update(block)
                if len(data)>16*1024*1024: raise Failure(3)
        if len(data)!=info.sizeLow or p.sha256_words(digest.digest())!=tuple(request[f'dllHash{i}'] for i in range(8)): raise Failure(3)
        if len(data)<64 or data[:2]!=b'MZ': raise Failure(3)
        offset=int.from_bytes(data[60:64],'little')
        if not 64<=offset<=len(data)-24 or data[offset:offset+4]!=b'PE\0\0': raise Failure(3)
        machine,sections,unused_time,unused_symbols,unused_count,optional_size,characteristics=struct.unpack_from('<HHIIIHH',data,offset+4)
        if (machine!=request['machine'] or not 1<=sections<=96 or not 112<=optional_size<=4096
                or offset+24+optional_size>len(data) or not characteristics&0x2000
                or int.from_bytes(data[offset+24:offset+26],'little')!=0x20b): raise Failure(3)
        self.alive();self.dll=C.WinDLL(str(path),use_last_error=True,winmode=0x1100);self.alive()
        for name,expected in (('OpenGeulTsfProfileVersion',p.VERSION),('OpenGeulTsfProfileWireSize',p.WIRE_BYTES),('OpenGeulTsfProfileMachine',request['machine'])):
            fn=getattr(self.dll,name);fn.argtypes=[];fn.restype=C.c_uint32
            if self.call(fn)!=expected: raise Failure(3)
        hook=self.dll.OpenGeulTsfProfileHook
        hook.argtypes=[C.c_int32,C.c_size_t,C.c_ssize_t];hook.restype=C.c_ssize_t

    def create_mapping(self, request, owner):
        message=Message()
        self.call(self.user.PeekMessageW,C.byref(message),None,0,0,0)  # Create only this worker's queue.
        self.query_message=self.call(self.user.RegisterWindowMessageW,'OpenGeul.NativeTsfProfile.Query.v2')
        self.cleanup_message=self.call(self.user.RegisterWindowMessageW,'OpenGeul.NativeTsfProfile.Clean.v2')
        if not self.query_message or not self.cleanup_message: raise Failure(3)
        name=f"Local\\OpenGeul.NativeTsfProfile.v2.{request['nonce0']:016x}{request['nonce1']:016x}"
        C.set_last_error(0)
        def create():
            value=self.kernel.CreateFileMappingW(C.c_void_p(-1),None,4,0,p.WIRE_BYTES,name)
            self.mapping_error=C.get_last_error()
            return value
        self.acquire_slot('mapping',create)
        if not self.mapping or self.mapping_error==183: raise Failure(3)
        self.acquire_slot('view',self.kernel.MapViewOfFile,self.mapping,6,0,0,p.WIRE_BYTES)
        if not self.view: raise Failure(3)
        self.state=p.WireState.from_address(self.view)
        C.memset(self.view,0,p.WIRE_BYTES)
        config=p.WireConfig(magic=p.MAGIC,version=p.VERSION,bytes=p.WIRE_BYTES,machine=request['machine'],
            workerPid=owner[0],workerTid=owner[1],workerCreated=owner[2])
        for key in ('rootPid','rootTid','rootCreated','rootHwnd','focusPid','focusTid','focusCreated',
                'focusThreadCreated','focusHwnd','startedTick','deadlineTick','nonce0','nonce1'):
            setattr(config,key,request[key])
        self.state.config=config;self.config=bytes(config)
        self.state.managerHresult=self.state.activeHresult=p.UNKNOWN_HRESULT
        self.state.mode=p.WireMode(**p.empty_mode())

    def install_hook(self, request):
        address=C.cast(self.dll.OpenGeulTsfProfileHook,C.c_void_p)
        def invoke():
            value=self.user.SetWindowsHookExW(4,address,C.c_void_p(self.dll._handle),request['focusTid'])
            self.hook=value  # Retain acquisition even if diagnostics/budget subsequently fail.
            self._observe_hook_result(1,bool(value))
            return value
        self.acquire_slot('hook',invoke)
        if not self.hook: raise Failure(5)
    def _send(self, hwnd, message, first, second):
        remaining=self.deadline-self.tick()-250
        if remaining<=0: raise Failure(10)
        result=C.c_size_t()
        if not self.call(self.user.SendMessageTimeoutW,hwnd,message,first,C.c_ssize_t(second).value,
                0x23,min(5000,remaining),C.byref(result)): raise Failure(6)
    def send_query(self, request):
        self._send(request['focusHwnd'],self.query_message,request['nonce0'],request['nonce1'])
    def remove_hook(self):
        if not self.hook: return True
        before=self.tick()<self.deadline
        removed=bool(self.user.UnhookWindowsHookEx(self.hook))
        if removed: self.hook=0
        self._observe_hook_result(2,removed)
        return removed and before and self.tick()<self.deadline
    def quiesce(self, request, dispatched):
        if not dispatched or self.hook: return False
        self._send(request['focusHwnd'],0,0,0)  # Same-thread barrier after hook removal.
        found=0;valid=True
        for unused in range(2):
            message=Message()
            if not self.call(self.user.PeekMessageW,C.byref(message),None,self.cleanup_message,self.cleanup_message,1): break
            found+=1
            valid=valid and not message.hwnd and message.wparam==request['nonce0'] and (message.lparam&((1<<64)-1))==request['nonce1']
        self.target_cleanup=int(found==1 and valid)
        state=self.snapshot()
        return bool(self.target_cleanup and state['nativeAck']==1 and state['nativePhase']==2
            and state['activeCallbacks']==0 and state['callbackCount']==1 and state['rejectionCount']==0)
    def snapshot(self):
        if self.state is None: raise Failure(7)
        self.alive();first=bytes(self.state);second=bytes(self.state);self.alive()
        state=p.WireState.from_buffer_copy(second)
        if first!=second or bytes(state.config)!=self.config or state.reserved1 or state.reserved2: raise Failure(7)
        row={key:int(getattr(state,key)) for key in ('callbackCount','rejectionCount','activeCallbacks',
            'callbackPid','callbackTid','preChecked','postChecked','managerHresult','activeHresult','profileType','languageId','layout','profileLayout')}
        row.update(nativeStatus=int(state.status),nativeAck=int(state.ack),nativePhase=int(state.phase),targetCleanupAck=self.target_cleanup)
        for prefix in ('clsid','profile'):
            row.update({f'{prefix}{i}':int(getattr(state,prefix)[i]) for i in range(4)})
        row.update({key:int(getattr(state.mode,key)) for key in p.MODE_FIELDS})
        return row
    def close_mapping(self):
        good=self.tick()<self.deadline;self.state=None
        if self.view:
            good=bool(self.kernel.UnmapViewOfFile(self.view)) and good;self.view=0
        if self.mapping:
            good=bool(self.kernel.CloseHandle(self.mapping)) and good;self.mapping=0
        return good and self.tick()<self.deadline
    def release_dll(self):
        good=self.tick()<self.deadline
        if self.dll is not None:
            if self.hook: return False
            good=bool(self.kernel.FreeLibrary(self.dll._handle)) and good;self.dll=None
        return good and self.tick()<self.deadline
    def close_handles(self):
        good=self.tick()<self.deadline
        for handle in reversed(self.handles):
            before=self.tick()<self.deadline
            good=bool(self.kernel.CloseHandle(handle)) and before and self.tick()<self.deadline and good
        self.handles=[]
        return good and self.tick()<self.deadline


def _regular(fd, *, empty=False):
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or os.lseek(fd,0,os.SEEK_CUR)!=0: raise Failure(1)
    if (info.st_size!=0 if empty else not 0<info.st_size<=p.MAX_BYTES): raise Failure(1)
    return info.st_size


def _read_request():
    size=_regular(0);data=bytearray()
    while len(data)<size:
        block=os.read(0,size-len(data))
        if not block: raise Failure(1)
        data.extend(block)
    if os.read(0,1) or os.fstat(0).st_size!=size: raise Failure(1)
    return bytes(data)


def _write(data):
    if type(data) is not bytes or not 0<len(data)<=p.MAX_BYTES: raise Failure(1)
    offset=0
    while offset<len(data):
        count=os.write(1,data[offset:])
        if count<=0: raise Failure(1)
        offset+=count
    os.fsync(1)


def _now():
    if os.name!='nt': raise Failure(2)
    kernel=C.WinDLL('kernel32',use_last_error=True)
    kernel.GetTickCount64.argtypes=[];kernel.GetTickCount64.restype=C.c_uint64
    return int(kernel.GetTickCount64())


def _negative_smoke(path):
    port=WinPort(_now()+p.MAX_RUNTIME_MS)
    try:
        port.owner()
        file=Path(path)
        if not file.is_file() or not 0<file.stat().st_size<=16*1024*1024: raise Failure(3)
        data=file.read_bytes()
        if len(data)>16*1024*1024: raise Failure(3)
        request=dict(schemaVersion=p.VERSION,machine=port.machine,rootPid=1,rootTid=2,rootCreated=100,rootHwnd=1,
            focusPid=3,focusTid=4,focusCreated=101,focusThreadCreated=102,focusHwnd=2,
            startedTick=1,deadlineTick=2,nonce0=1,nonce1=2)
        request.update({f'dllHash{i}':word for i,word in enumerate(p.sha256_words(hashlib.sha256(data).digest()))})
        port.load_dll(path,request)
        rejected=0
        for key,value in (('schemaVersion',True),('machine',0x14c),('deadlineTick',30002),('nonce0',0)):
            bad=request.copy();bad[key]=value
            if key=='nonce0': bad['nonce1']=0
            try: p.encode_request(bad)
            except ValueError: rejected+=1
        if rejected!=4: raise Failure(1)
    finally:
        dll=port.release_dll();handles=port.close_handles()
    if not dll or not handles: raise Failure(8)
    return dict(schemaVersion=p.VERSION,negativeSmoke=1,machine=port.machine,wireBytes=p.WIRE_BYTES,
        version=p.VERSION,rejected=rejected,hookAttempts=0,success=1)


def main(argv=None):
    try:
        # Parent also supplies DEVNULL; never expose Python exceptions or paths.
        silent=os.open(os.devnull,os.O_RDWR)
        try: os.dup2(silent,2)
        finally:
            if silent>2: os.close(silent)
        args=sys.argv[1:] if argv is None else argv
        _regular(1,empty=True)
        if len(args)==2 and args[0]=='--negative-smoke':
            row=_negative_smoke(args[1]);_write(json.dumps(row,separators=(',',':')).encode('ascii'));return 0
        if len(args)!=1: return 1
        raw=_read_request()
        request=p.decode_request(raw,now_tick=_now())
        port=WinPort(request['deadlineTick'])
        row=run_query(request,port,args[0])
        _write(p.encode_response(row))
        return 0 if row['status']==0 and port.tick()<request['deadlineTick'] else 1
    except BaseException:
        return 1


if __name__ == '__main__': raise SystemExit(main())
