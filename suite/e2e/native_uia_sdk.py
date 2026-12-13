"""Host-only compiled WinSDK call adapter; never creates a UIA client or retries."""
from __future__ import annotations
import ctypes as C

VERSION=1
MACHINES=(0x8664,0xaa64)


class NativeSdkError(AssertionError):
    def __init__(self,code,*,hresult=None):
        self.code=int(code)
        if hresult is not None:self.hresult=hresult
        super().__init__(self.code)


def _need(value,code=1):
    if not value:raise NativeSdkError(code)


def _signed(value):return value if value<0x80000000 else value-0x100000000


class AbiWire(C.Structure):
    _fields_=[(name,C.c_uint32)for name in ('magic','version','wireBytes','machine',
        'pointerBytes','hresultBytes','boolBytes','longBytes','compareWireBytes',
        'runtimeWireBytes','idlIntegerBytes')]+[('reserved',C.c_uint32*5)]


class CompareWire(C.Structure):
    _fields_=[(name,C.c_uint32)for name in ('magic','version','wireBytes','machine',
        'attempted','returned','hresultKnown','hresultBits','boolKnown','boolBits')]+[('reserved',C.c_uint32*6)]


class RuntimeWire(C.Structure):
    _names=('magic','version','wireBytes','machine','attempted','returned','hresultKnown','hresultBits',
        'arrayPointerKnown','arrayPresent','dimensionsKnown','dimensions','vartypeAttempted',
        'vartypeHresultKnown','vartypeHresultBits','vartype','elementSizeKnown','elementSize',
        'lowerAttempted','lowerHresultKnown','lowerHresultBits','lowerBound','upperAttempted',
        'upperHresultKnown','upperHresultBits','upperBound','countKnown','count','copiedCount',
        'elementHresultKnown','elementHresultBits','elementFailedIndexPlus1','destroyAttempted',
        'destroyHresultKnown','destroyHresultBits','shapeAccepted')
    _fields_=[(name,C.c_int32 if name in ('lowerBound','upperBound')else C.c_uint32)for name in _names]
    _fields_ += [('reserved',C.c_uint32*4),('values',C.c_int32*64)]


_need((C.sizeof(AbiWire),C.sizeof(CompareWire),C.sizeof(RuntimeWire))==(64,64,416))
_need(RuntimeWire.values.offset==160 and RuntimeWire.lowerBound.offset==84)


def _numbers(wire):
    return {name:int(getattr(wire,name))for name,_ in wire._fields_ if name not in ('reserved','values')}


def runtime_packet(prefix):
    """Lossless fixed numeric header/value prefix, including failed calls.

    Header positions are RuntimeWire order. Magic zero is unknown, never an
    empty ID. This packet does not authorize identity or input.
    """
    unknown=[1]+[0]*40
    if type(prefix)is not dict or not prefix:return unknown
    keys=set(RuntimeWire._names)|{'reservedPrefix','valuesPrefix'}
    if not set(RuntimeWire._names)<=prefix.keys()or prefix.keys()-keys:return unknown
    header=[prefix[name]for name in RuntimeWire._names]
    if not all(type(n)is int and (-(1<<31)<=n<1<<31 if name in ('lowerBound','upperBound')else 0<=n<1<<32)
            for name,n in zip(RuntimeWire._names,header)):return unknown
    reserved=prefix.get('reservedPrefix');values=prefix.get('valuesPrefix',[])
    if not(type(reserved)is list and len(reserved)==4 and all(type(n)is int and 0<=n<1<<32 for n in reserved)
        and type(values)is list and len(values)<=64 and all(type(n)is int and -(1<<31)<=n<1<<31 for n in values)):return unknown
    return [1]+header+reserved+values


class Backend:
    """Already-loaded host DLL. Production admission belongs to preparation.load_backend.

    Borrowed COM references remain alive in the caller. No QI/AddRef/Release,
    alternate provider, thread, vtable lookup or comtypes SAFEARRAY conversion.
    """
    def __init__(self,library,machine):
        _need(type(machine)is int and machine in MACHINES and C.sizeof(C.c_void_p)==8)
        self.library=library;self.machine=machine
        self._info=self._bind('OpenGeulUiSdkAbi',(C.POINTER(AbiWire),C.c_uint32))
        self._compare=self._bind('OpenGeulUiSdkCompare',(C.c_void_p,C.c_void_p,C.c_void_p,C.POINTER(CompareWire),C.c_uint32))
        self._runtime=self._bind('OpenGeulUiSdkRuntime',(C.c_void_p,C.POINTER(RuntimeWire),C.c_uint32))
        wire=AbiWire();_need(self._info(C.byref(wire),C.sizeof(wire))==0)
        _need((wire.magic,wire.version,wire.wireBytes,wire.machine)==(0x55494142,1,64,machine))
        _need((wire.pointerBytes,wire.hresultBytes,wire.boolBytes,wire.longBytes,
            wire.compareWireBytes,wire.runtimeWireBytes,wire.idlIntegerBytes)==(8,4,4,4,64,416,4))
        _need(not any(wire.reserved))
        self._anchor=self._signature()

    def _signature(self):
        return (self.library,self.machine,type(self).compare,type(self).runtime_id,
            tuple((name,function,type(function).__call__,function.argtypes,function.restype,
                getattr(function,'errcheck',None)) for name,function in
                (('OpenGeulUiSdkAbi',self._info),('OpenGeulUiSdkCompare',self._compare),
                 ('OpenGeulUiSdkRuntime',self._runtime))))

    def snapshot(self):
        """Pure in-process export witness; never reads a file or provider."""
        current=self._signature();_need(current==self._anchor,2)
        for name,function,*_ in current[-1]:_need(getattr(self.library,name) is function,2)
        return current

    def _bind(self,name,arguments):
        function=getattr(self.library,name,None);_need(callable(function))
        function.argtypes=arguments;function.restype=C.c_int32
        return function

    def _header(self,wire,magic,size):
        _need((wire.magic,wire.version,wire.wireBytes,wire.machine)==(magic,VERSION,size,self.machine),2)
        _need(not any(wire.reserved),2)

    def compare(self,client,left,right,out,observation=None):
        anchor=self.snapshot()
        _need(all(C.cast(pointer,C.c_void_p).value for pointer in (client,left,right)),2)
        wire=CompareWire();transport=self._compare(client,left,right,C.byref(wire),C.sizeof(wire))
        if observation is not None:observation.update(_numbers(wire))
        _need(self.snapshot()==anchor,2)
        _need(type(transport)is int and transport==0,2)
        self._header(wire,0x55494331,64)
        _need((wire.attempted,wire.returned,wire.hresultKnown)==(1,1,1),2)
        hr=_signed(wire.hresultBits)
        _need(wire.boolKnown==int(hr==0) and (hr==0 or wire.boolBits==0),2)
        if hr==0:C.cast(out,C.POINTER(C.c_int32))[0]=_signed(wire.boolBits)
        return hr

    def runtime_id(self,element,observation=None):
        anchor=self.snapshot()
        _need(C.cast(element,C.c_void_p).value,3)
        wire=RuntimeWire();transport=self._runtime(element,C.byref(wire),C.sizeof(wire))
        if observation is not None:
            observation.update(_numbers(wire))
            observation['reservedPrefix']=list(wire.reserved)
            if wire.copiedCount<=64:observation['valuesPrefix']=list(wire.values)[:wire.copiedCount]
        _need(self.snapshot()==anchor,3)
        _need(type(transport)is int and transport==0,3)
        self._header(wire,0x55495231,416)
        _need((wire.attempted,wire.returned,wire.hresultKnown)==(1,1,1),3)
        hr=_signed(wire.hresultBits)
        if hr!=0:raise NativeSdkError(4,hresult=hr)
        _need(wire.shapeAccepted==1 and wire.arrayPointerKnown==wire.arrayPresent==1,5)
        _need(wire.dimensionsKnown==1 and wire.dimensions==1,5)
        _need(wire.vartypeAttempted==wire.vartypeHresultKnown==1
            and wire.vartypeHresultBits==0 and wire.vartype==3,5)
        _need(wire.elementSizeKnown==1 and wire.elementSize==4,5)
        _need(wire.lowerAttempted==wire.lowerHresultKnown==wire.upperAttempted==wire.upperHresultKnown==1
            and wire.lowerHresultBits==wire.upperHresultBits==0 and wire.lowerBound==0,5)
        count=wire.upperBound-wire.lowerBound+1
        _need(wire.countKnown==1 and 0<=count<=64 and wire.count==wire.copiedCount==count,5)
        _need(wire.elementFailedIndexPlus1==0 and wire.elementHresultBits==0
            and wire.elementHresultKnown==int(count>0),5)
        _need(wire.destroyAttempted==wire.destroyHresultKnown==1 and wire.destroyHresultBits==0,5)
        _need(not any(wire.values[count:]),5)
        return list(wire.values)[:count]
