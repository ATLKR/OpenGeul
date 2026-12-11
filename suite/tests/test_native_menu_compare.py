"""Typed SDK/vtable replacement for one profile-4 comparison; no Windows COM."""
import _thread
import ctypes as C
import importlib
from types import ModuleType,SimpleNamespace as NS
import unittest
from unittest.mock import patch

import test_native_menu_msaa_hit as metadata


class NativeMenuCompareTests(unittest.TestCase):
    def fixture(self,*,hr=0,bits=1,version=4):
        helper=importlib.import_module('native_menu_compare')
        probe_type=importlib.import_module('owned_native_menu').NativeMenuProbe
        abi=importlib.import_module('native_menu_msaa_hit');spec=metadata.sdk_fixture()
        sdk=abi.SdkAbi(**spec);state=dict(calls=0,wrapper=0,now=1.,hr=hr,bits=bits)
        prototype=C.CFUNCTYPE(C.c_int32,C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p)
        def native(client,left,right,out):
            state['calls']+=1;state['pointers']=(client,left,right)
            C.cast(out,C.POINTER(C.c_int32))[0]=(state['pair_compare'](left,right)
                if 'pair_compare' in state else state['bits'])
            if state.get('late'):state['now']=6.
            if state.get('mutate'):state['mutate']()
            return state['hr']
        callback=prototype(native);slot=sdk.slots['compare']
        table=(C.c_void_p*(slot+1))();table[slot]=C.cast(callback,C.c_void_p).value
        obj=(C.c_void_p*1)(C.cast(table,C.c_void_p).value)
        client_kind=type('Client',(C.c_void_p,),{'__com_interface__':spec['client_interface']})
        element_kind=type('Element',(C.c_void_p,),{'__com_interface__':spec['element_interface']})
        client=client_kind(C.addressof(obj));left=element_kind(100);right=element_kind(200)
        def wrapper(a,b):state['wrapper']+=1;return bool(state['bits'])
        client.CompareElements=wrapper
        probe=object.__new__(probe_type);probe._uia=NS(iuia=client);probe.provider_client=client
        from test_native_uia_sdk import borrowed_comparison_backend
        backend=borrowed_comparison_backend(native)
        probe._compiled_sdk=backend;probe._sdk_backend=lambda:backend
        probe._uia_library=NS(IUIAutomation=spec['client_interface'],IUIAutomationElement=spec['element_interface'],
            IUIAutomationLegacyIAccessiblePattern=spec['legacy_interface'])
        probe._native_point_profile=version!=1;probe._native_point_profile_version=version
        probe._native_identity_diagnostic=0;probe._provider_closed=False;probe.interop={}
        probe.clock=lambda:state['now'];probe.deadline=6.
        probe._provider_creator=dict(threadId=_thread.get_native_id(),mta=True)
        selection=object();probe.source_selection=probe._source_bound_selection=selection
        scope=dict(version=1,binding=dict(document=11,parent=55,child=56,officePid=88),
            shellPid=77,shellCreationTime=100,officeCreationTime=200,startedAt=1.,deadline=6.,
            operation='save',gesture=False)
        probe._identity_scope=scope
        probe._point_source=dict(shellHandle=8,engineHandle=9)
        probe._source_generation_binding=dict(document=11,parent=55,child=56,officePid=88,shellPid=77,
            shellCreationTime=100,shellHandleValue=8,engineCreationTime=200,engineHandleValue=9)
        probe._menu_classification_context=({key:scope[key]for key in
            ('version','binding','shellPid','shellCreationTime','officeCreationTime','startedAt','deadline')},lambda:None)
        com=ModuleType('comtypes');com.GUID=spec['guid_type'];com.HRESULT=spec['hresult_type']
        automation=ModuleType('comtypes.automation');automation.VARIANT=spec['variant_type']
        self.enterContext(patch.dict(__import__('sys').modules,{'comtypes':com,'comtypes.automation':automation}))
        self.enterContext(patch.object(C,'WINFUNCTYPE',C.CFUNCTYPE,create=True))
        state['keepalive']=(callback,table,obj)
        return helper,probe,left,right,state,spec

    def test_one_typed_call_uses_original_borrowed_pointers_and_success_bool(self):
        for bits in (0,1,-1):
            with self.subTest(bits=bits):
                _,probe,left,right,state,_=self.fixture(bits=bits)
                self.assertIs(probe._same(left,right),bool(bits))
                self.assertEqual((state['calls'],state['wrapper']),(1,0))
                self.assertEqual(state['pointers'],(probe.provider_client.value,left.value,right.value))
                observation=probe.interop['lastComparison']['nativeComparison']
                self.assertEqual((observation['actualCalls'],observation['hresultObserved'],observation['hresult'],
                    observation['boolObserved'],observation['boolBits']),(1,1,0,1,bits&0xffffffff))
                self.assertEqual(set(type(value)for value in observation.values()),{int})
                self.assertEqual(probe.interop['lastCall']['apiCode'],5)
                self.assertEqual(probe.interop['lastCall']['providerBudget']['setupComplete'],1)

    def test_failed_or_non_s_ok_hresult_does_not_observe_poisoned_bool(self):
        for hr in (-2146233083,-2147467259,1):
            with self.subTest(hr=hr):
                _,probe,left,right,state,_=self.fixture(hr=hr,bits=-1)
                with self.assertRaises(AssertionError)as caught:probe._same(left,right)
                self.assertEqual(caught.exception.hresult,hr)
                self.assertEqual((state['calls'],state['wrapper']),(1,0))
                observation=probe.interop['lastComparison']
                self.assertIs(observation['areSameObserved'],False)
                self.assertEqual((observation['nativeComparison']['boolObserved'],
                    observation['nativeComparison']['boolBits']),(0,0))
                self.assertEqual(probe.interop['lastCall']['hresult'],hr)

    def test_s_ok_false_retained_self_still_fails_the_existing_role_guard(self):
        _,probe,left,_,state,_=self.fixture(bits=0)
        probe._identity_refs={'file':left}
        with self.assertRaises(AssertionError):probe._role(left)
        self.assertEqual((state['calls'],state['wrapper']),(1,0))
        self.assertEqual(probe.interop['lastRoleComparisons'],[
            dict(roleCode=1,areSame=False,samePythonObject=True)])

    def test_source_point_inner_budget_reaches_the_real_typed_comparison(self):
        _,probe,left,right,state,_=self.fixture()
        state['pair_compare']=lambda a,b:int(a==b)
        kind=type(left)
        probe._active_target='save'
        probe._identity_refs={'file':kind(11),'bar':kind(12),'peer':kind(13),
            'contrast-edit':kind(14),'target:save':left}
        probe._require_provider_creator=lambda:dict(probe._provider_creator,sameThread=True)
        right.CurrentControlType=50033;right.CurrentProcessId=88;right.CurrentNativeWindowHandle=99
        probe._chrome=lambda *args,**kwargs:dict(rectangle=[0,0,100,100])
        probe._popup_exposure=lambda *args:dict(hwnd=99,threadId=17,ownerChain=[99,56])
        observed=[]
        class ReachedInnerComparison(Exception):pass
        def fresh(target):
            before=state['calls']
            self.assertEqual((target,probe.deadline,probe._identity_scope['deadline']),('save',2.5,6.))
            self.assertTrue(probe._same(left,left))
            observed.append((state['calls']-before,probe.deadline,probe._identity_scope['deadline']))
            raise ReachedInnerComparison()
        probe._fresh_proof_with_refs=fresh
        # This check stops before the worker/admission boundary. Only the port's
        # digest precheck is synthetic; deadline narrowing and CompareElements
        # both execute their real shared helpers.
        with patch('native_menu_msaa_hit._admission_words_v4',return_value=None):
            with self.assertRaises(ReachedInnerComparison):
                probe._provider_local_point_v4([50,70],left,right,
                    admission=NS(admission_sha256='a'*64))
        self.assertEqual(observed,[(1,2.5,6.)])
        self.assertEqual(probe.deadline,6.)
        self.assertEqual(state['wrapper'],0)

    def test_stricter_deadline_preserves_original_scope_and_hresult_bool_rules(self):
        for bits in (0,1):
            with self.subTest(bits=bits):
                _,probe,left,right,state,_=self.fixture(bits=bits)
                original=dict(probe._identity_scope,binding=dict(probe._identity_scope['binding']))
                probe.deadline=2.5
                self.assertIs(probe._same(left,right),bool(bits))
                self.assertEqual((state['calls'],state['wrapper']),(1,0))
                self.assertEqual(probe._identity_scope,original)
                self.assertEqual(probe.deadline,2.5)

    def test_inner_budget_cannot_extend_or_replace_original_source_scope(self):
        for damage in ('extension','before-start','nonfinite','context','generation'):
            with self.subTest(damage=damage):
                _,probe,left,right,state,_=self.fixture()
                probe.deadline=2.5
                if damage=='extension':probe.deadline=6.1
                elif damage=='before-start':probe.deadline=1.
                elif damage=='nonfinite':probe.deadline=float('nan')
                elif damage=='context':probe._menu_classification_context[0]['deadline']=2.5
                else:probe._source_generation_binding['engineCreationTime']+=1
                with self.assertRaises(AssertionError):probe._same(left,right)
                self.assertEqual((state['calls'],state['wrapper']),(0,0))

    def test_inner_deadline_cannot_change_during_a_native_comparison(self):
        for changed in (2.,3.,6.):
            with self.subTest(changed=changed):
                _,probe,left,right,state,_=self.fixture()
                probe.deadline=2.5
                state['mutate']=lambda:setattr(probe,'deadline',changed)
                with self.assertRaises(AssertionError):probe._same(left,right)
                self.assertEqual((state['calls'],state['wrapper']),(1,0))
                self.assertIs(probe.interop['lastComparison']['areSameObserved'],False)
                self.assertEqual(probe.interop['lastComparison']['nativeComparison']['boolObserved'],0)

    def test_unknown_abi_or_foreign_pointer_has_no_native_call(self):
        for case in ('flags','bool-width','unknown-prefix','null','wrong-element','creator','source'):
            with self.subTest(case=case):
                _,probe,left,right,state,spec=self.fixture()
                method=spec['client_interface']._methods_[1]
                if case=='flags':method.paramflags=((1,'left'),(1,'right'),(2,'out'))
                elif case=='bool-width':method.argtypes=(*method.argtypes[:2],C.POINTER(C.c_int64))
                elif case=='unknown-prefix':spec['client_interface'].__bases__[0]._methods_[0].name='Wrong'
                elif case=='null':left=type(left)(0)
                elif case=='wrong-element':left=C.c_void_p(100)
                elif case=='creator':probe._provider_creator['threadId']+=1
                else:probe._source_bound_selection=object()
                with self.assertRaises((AssertionError,ValueError)):probe._same(left,right)
                self.assertEqual((state['calls'],state['wrapper']),(0,0))
                self.assertIs(probe.interop['lastComparison']['areSameObserved'],False)

    def test_late_return_or_scope_change_cannot_be_false_identity_proof(self):
        for case in ('late','scope'):
            with self.subTest(case=case):
                _,probe,left,right,state,_=self.fixture(bits=0)
                if case=='late':state['late']=True
                else:state['mutate']=lambda:probe._identity_scope.update(officeCreationTime=201)
                with self.assertRaises(AssertionError):probe._same(left,right)
                self.assertEqual(state['calls'],1)
                self.assertIs(probe.interop['lastComparison']['areSameObserved'],False)
                self.assertEqual(probe.interop['lastComparison']['nativeComparison']['boolObserved'],0)

    def test_changed_timeout_witness_cannot_publish_a_bool(self):
        for case in ('verified','object','content'):
            with self.subTest(case=case):
                _,probe,left,right,state,_=self.fixture(bits=0)
                def mutate():
                    if case=='verified':probe.provider_timeout_verified=False
                    elif case=='object':probe._observed_call['providerBudget']=dict(probe._observed_call['providerBudget'])
                    else:probe._observed_call['providerBudget']['setupComplete']=True
                state['mutate']=mutate
                with self.assertRaises(AssertionError):probe._same(left,right)
                self.assertEqual((state['calls'],state['wrapper']),(1,0))
                self.assertIs(probe.interop['lastComparison']['areSameObserved'],False)
                self.assertEqual(probe.interop['lastComparison']['nativeComparison']['boolObserved'],0)

    def test_legacy_profiles_and_diagnostic_three_keep_the_wrapper_call(self):
        for version,diagnostic in ((1,0),(2,0),(3,0),(2,3)):
            with self.subTest(version=version,diagnostic=diagnostic):
                _,probe,left,right,state,_=self.fixture(bits=0,version=version)
                probe._native_identity_diagnostic=diagnostic
                self.assertIs(probe._same(left,right),False)
                self.assertEqual((state['calls'],state['wrapper']),(0,1))
                self.assertNotIn('nativeComparison',probe.interop['lastComparison'])

    def runtime_fixture(self,**changes):
        _,probe,node,_,state,spec=self.fixture()
        from test_native_uia_sdk import NativeSdkTests
        class Array(C.Structure):pass
        array=C.POINTER(Array);array._itemtype_=C.c_int
        spec['element_interface']._methods_.append(NS(name='GetRuntimeId',restype=C.c_int32,
            argtypes=(C.POINTER(array),),paramflags=((10,'runtimeId'),)))
        probe._hresult_type=C.c_int32;probe.interop.update(versionObserved=True,versionTuple=[1,4,17])
        owner=NativeSdkTests('runTest');module=owner.module()
        library=owner.library(runtime=owner.runtime(**changes));backend=module.Backend(library,0x8664)
        probe._compiled_sdk=backend;probe._sdk_backend=lambda:backend
        node.GetRuntimeId=lambda:self.fail('Profile 4 must not read the marshalled ID')
        return probe,node,library

    def test_profile_four_runtime_uses_one_compiled_call_and_keeps_empty_unqualified(self):
        probe,node,library=self.runtime_fixture()
        value,observation=probe._runtime(node)
        self.assertEqual(value,[])
        self.assertEqual(library.OpenGeulUiSdkRuntime.calls,1)
        self.assertEqual(library.OpenGeulUiSdkCompare.calls,0)
        from native_uia_sdk import RuntimeWire
        packet=observation['compiledRuntime']
        self.assertEqual((observation['backendCode'],packet[1+RuntimeWire._names.index('arrayPresent')],
            packet[1+RuntimeWire._names.index('dimensions')]),(1,1,1))
        self.assertNotIn('identity',observation)
        self.assertIs(observation['declaration']['hresultValueObserved'],False,
            'Generated declaration metadata must not pretend to observe the compiled return')

    def test_profile_four_null_or_failed_runtime_does_not_fall_back_or_gain_identity(self):
        for change in ({'arrayPresent':0,'shapeAccepted':0},{'hresultBits':0x80131505,'shapeAccepted':0}):
            with self.subTest(change=change):
                probe,node,library=self.runtime_fixture(**change)
                with self.assertRaises(AssertionError):probe._runtime(node)
                self.assertEqual(library.OpenGeulUiSdkRuntime.calls,1)
                self.assertIs(probe.interop['lastRuntimeObservation']['callSucceeded'],False)

    def test_profile_four_unknown_runtime_declaration_never_enters_compiled_provider(self):
        probe,node,library=self.runtime_fixture()
        type(node).__com_interface__._methods_[-1].paramflags=((2,'runtimeId'),)
        with self.assertRaises(AssertionError):probe._runtime(node)
        self.assertEqual(library.OpenGeulUiSdkRuntime.calls,0)


if __name__=='__main__':unittest.main()
