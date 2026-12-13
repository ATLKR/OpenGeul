"""Synthetic compiled-export boundary; no COM, Windows, provider, or input."""
import ctypes as C
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'e2e'))


class Function:
    def __init__(self,callback): self.callback=callback;self.calls=0
    def __call__(self,*args): self.calls+=1;return self.callback(*args)


def borrowed_comparison_backend(callback):
    """Test export boundary using the real Python wire codec, no vtable lookup."""
    owner=NativeSdkTests('runTest');m=owner.module();library=owner.library()
    def compare(client,left,right,output,size):
        out=C.c_int32();hr=callback(*(C.cast(p,C.c_void_p).value for p in (client,left,right)),C.byref(out))
        row=output._obj
        for key,value in dict(magic=0x55494331,version=1,wireBytes=64,machine=0x8664,
                attempted=1,returned=1,hresultKnown=1,hresultBits=hr&0xffffffff,
                boolKnown=int(hr==0),boolBits=(out.value&0xffffffff)if hr==0 else 0).items():setattr(row,key,value)
        return 0
    library.OpenGeulUiSdkCompare.callback=compare
    return m.Backend(library,0x8664)


def borrowed_runtime_backend(resolve):
    """Synthetic SDK export with real fixed-wire decoding and original one read."""
    owner=NativeSdkTests('runTest');m=owner.module();library=owner.library()
    def runtime(element,output,size):
        raw=resolve(C.cast(element,C.c_void_p).value).GetRuntimeId()
        valid=type(raw)in(list,tuple)and len(raw)<=64 and all(type(v)is int and -(1<<31)<=v<1<<31 for v in raw)
        if valid:values=owner.runtime(raw)
        else:
            values=dict(magic=0x55495231,version=1,wireBytes=416,machine=0x8664,
                attempted=1,returned=1,hresultKnown=1,arrayPointerKnown=1,arrayPresent=int(raw is not None))
            if raw is not None:
                values.update(dimensionsKnown=1,dimensions=1,vartypeAttempted=1,vartypeHresultKnown=1,
                    vartype=11,elementSizeKnown=1,elementSize=2,destroyAttempted=1,destroyHresultKnown=1)
        row=output._obj
        for key,value in values.items():
            if key=='values':
                for index,number in enumerate(value):row.values[index]=number
            else:setattr(row,key,value)
        return 0
    library.OpenGeulUiSdkRuntime.callback=runtime
    return m.Backend(library,0x8664)


class NativeSdkTests(unittest.TestCase):
    def module(self):
        try:return importlib.import_module('native_uia_sdk')
        except ModuleNotFoundError:self.fail('Missing single-call WinSDK adapter')

    def library(self,*,machine=0x8664,compare_hr=0,bool_bits=0,runtime=None,abi_change=None):
        m=self.module()
        def abi(output,size):
            row=output._obj
            for key,value in dict(magic=0x55494142,version=1,wireBytes=64,machine=machine,
                    pointerBytes=8,hresultBytes=4,boolBytes=4,longBytes=4,
                    compareWireBytes=64,runtimeWireBytes=416,idlIntegerBytes=4).items():setattr(row,key,value)
            if abi_change:abi_change(row)
            return 0
        def compare(client,left,right,output,size):
            row=output._obj
            for key,value in dict(magic=0x55494331,version=1,wireBytes=64,machine=machine,
                    attempted=1,returned=1,hresultKnown=1,hresultBits=compare_hr&0xffffffff,
                    boolKnown=int(compare_hr==0),boolBits=bool_bits if compare_hr==0 else 0).items():setattr(row,key,value)
            return 0
        def get_runtime(element,output,size):
            row=output._obj
            for key,value in runtime.items():
                if key=='values':
                    for index,number in enumerate(value):row.values[index]=number
                else:setattr(row,key,value)
            return 0
        obj=type('Library',(),{})()
        obj.OpenGeulUiSdkAbi=Function(abi)
        obj.OpenGeulUiSdkCompare=Function(compare)
        obj.OpenGeulUiSdkRuntime=Function(get_runtime)
        return obj

    def runtime(self,values=(),**change):
        row=dict(magic=0x55495231,version=1,wireBytes=416,machine=0x8664,
            attempted=1,returned=1,hresultKnown=1,hresultBits=0,arrayPointerKnown=1,
            arrayPresent=1,dimensionsKnown=1,dimensions=1,vartypeAttempted=1,
            vartypeHresultKnown=1,vartypeHresultBits=0,vartype=3,elementSizeKnown=1,
            elementSize=4,lowerAttempted=1,lowerHresultKnown=1,lowerHresultBits=0,lowerBound=0,
            upperAttempted=1,upperHresultKnown=1,upperHresultBits=0,upperBound=len(values)-1,
            countKnown=1,count=len(values),copiedCount=len(values),
            elementHresultKnown=int(bool(values)),elementHresultBits=0,elementFailedIndexPlus1=0,
            destroyAttempted=1,destroyHresultKnown=1,destroyHresultBits=0,shapeAccepted=1,
            values=list(values))
        row.update(change);return row

    def test_exact_fixed_wire_and_metadata_without_provider_query(self):
        m=self.module();lib=self.library();backend=m.Backend(lib,0x8664)
        self.assertEqual((C.sizeof(m.AbiWire),C.sizeof(m.CompareWire),C.sizeof(m.RuntimeWire)),(64,64,416))
        self.assertEqual((m.RuntimeWire.values.offset,m.RuntimeWire.lowerBound.offset),(160,84))
        self.assertEqual((lib.OpenGeulUiSdkAbi.calls,lib.OpenGeulUiSdkCompare.calls,lib.OpenGeulUiSdkRuntime.calls),(1,0,0))
        self.assertEqual(backend.machine,0x8664)

    def test_abi_machine_size_or_reserved_drift_is_rejected(self):
        m=self.module()
        for change in (lambda row:setattr(row,'pointerBytes',4),lambda row:setattr(row,'runtimeWireBytes',400),
                lambda row:setattr(row,'version',2),lambda row:row.reserved.__setitem__(0,1)):
            lib=self.library(abi_change=change)
            with self.assertRaises(m.NativeSdkError):m.Backend(lib,0x8664)
            self.assertEqual((lib.OpenGeulUiSdkCompare.calls,lib.OpenGeulUiSdkRuntime.calls),(0,0))
        with self.assertRaises(m.NativeSdkError):m.Backend(self.library(machine=0xaa64),0x8664)

    def test_compare_preserves_false_true_and_failed_hresult_without_bool_healing(self):
        m=self.module()
        for hr,bits in ((0,0),(0,0xffffffff),(-2146233083,1)):
            lib=self.library(compare_hr=hr,bool_bits=bits);backend=m.Backend(lib,0x8664)
            out=C.c_int32(123);observation={}
            actual=backend.compare(C.c_void_p(1),C.c_void_p(2),C.c_void_p(2),C.byref(out),observation)
            self.assertEqual(actual,hr)
            self.assertEqual(out.value,(-1 if bits==0xffffffff else bits)if hr==0 else 123)
            self.assertEqual(observation['boolKnown'],int(hr==0))
            self.assertEqual(lib.OpenGeulUiSdkCompare.calls,1)
            self.assertEqual(lib.OpenGeulUiSdkRuntime.calls,0)

    def test_runtime_returns_only_original_bounded_signed_values_and_valid_empty(self):
        m=self.module()
        for values in ((),(1,-2,2147483647,-2147483648),tuple(range(64))):
            lib=self.library(runtime=self.runtime(values));backend=m.Backend(lib,0x8664);observation={}
            self.assertEqual(backend.runtime_id(C.c_void_p(2),observation),list(values))
            self.assertEqual((observation['shapeAccepted'],observation['count']),(1,len(values)))
            self.assertEqual((lib.OpenGeulUiSdkRuntime.calls,lib.OpenGeulUiSdkCompare.calls),(1,0))

    def test_changed_export_signature_is_closed_before_or_after_exactly_one_call(self):
        m=self.module()
        for during in (False,True):
            lib=self.library();backend=m.Backend(lib,0x8664)
            change=lambda:setattr(lib.OpenGeulUiSdkCompare,'argtypes',())
            if during:
                original=lib.OpenGeulUiSdkCompare.callback
                def callback(*args):
                    result=original(*args);change();return result
                lib.OpenGeulUiSdkCompare.callback=callback
            else:change()
            out=C.c_int32(23)
            with self.assertRaises(m.NativeSdkError):backend.compare(C.c_void_p(1),C.c_void_p(2),C.c_void_p(2),C.byref(out))
            self.assertEqual((lib.OpenGeulUiSdkCompare.calls,out.value),(int(during),23))

    def test_runtime_packet_is_lossless_bounded_and_unknown_is_never_empty_id(self):
        m=self.module()
        for values in ((),tuple(range(64))):
            library=self.library(runtime=self.runtime(values));backend=m.Backend(library,0x8664);prefix={}
            self.assertEqual(backend.runtime_id(C.c_void_p(1),prefix),list(values))
            packet=m.runtime_packet(prefix)
            self.assertEqual(len(packet),41+len(values))
            self.assertEqual(packet[1:37],[prefix[name]for name in m.RuntimeWire._names])
            self.assertEqual(packet[37:41],[0]*4);self.assertEqual(packet[41:],list(values))
        unknown=m.runtime_packet({});self.assertEqual(unknown,[1]+[0]*40)
        self.assertEqual(unknown[1],0,'Unknown must not acquire a valid SDK header magic')
        for change in ({'shapeAccepted':True},{'foreign':1},{'reservedPrefix':[0]*5},{'valuesPrefix':[0]*65}):
            prefix=self.runtime();prefix.pop('values');prefix.update(reservedPrefix=[0]*4,valuesPrefix=[]);prefix.update(change)
            self.assertEqual(m.runtime_packet(prefix),unknown)

    def test_null_zero_dimension_and_shape_or_cleanup_failure_stay_closed_with_prefix(self):
        m=self.module()
        changes=({'arrayPresent':0,'dimensionsKnown':0,'shapeAccepted':0},
            {'dimensions':0,'shapeAccepted':0},{'lowerBound':1},{'upperBound':65,'count':66},
            {'vartype':22},{'elementSize':8},{'copiedCount':0},
            {'upperHresultBits':0x80070057},{'destroyHresultBits':0x8002000d,'shapeAccepted':0},
            {'elementFailedIndexPlus1':1,'shapeAccepted':0},{'shapeAccepted':0})
        for change in changes:
            lib=self.library(runtime=self.runtime((3,),**change));backend=m.Backend(lib,0x8664);observation={}
            with self.subTest(fields=tuple(change)),self.assertRaises(m.NativeSdkError):
                backend.runtime_id(C.c_void_p(2),observation)
            self.assertEqual(lib.OpenGeulUiSdkRuntime.calls,1)
            self.assertEqual(observation['hresultKnown'],1)

    def test_runtime_failed_hresult_preserves_original_and_does_not_retry(self):
        m=self.module();row=self.runtime((3,),hresultBits=0x80131505,shapeAccepted=0)
        lib=self.library(runtime=row);backend=m.Backend(lib,0x8664);observation={}
        with self.assertRaises(m.NativeSdkError)as caught:backend.runtime_id(C.c_void_p(2),observation)
        self.assertEqual(caught.exception.hresult,-2146233083)
        self.assertEqual(observation['hresultBits'],0x80131505)
        self.assertEqual(lib.OpenGeulUiSdkRuntime.calls,1)


if __name__=='__main__':unittest.main()
