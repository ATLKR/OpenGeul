"""Existing native snapshot entry with synthetic, read-only Win32 boundaries."""
import copy
import ast
import ctypes as C
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

E2E=Path(__file__).resolve().parents[1]/'e2e'
sys.path.insert(0,str(E2E))


class Clock:
    now=1.
    def __call__(self):return self.now


class PreUiaWin32Tests(unittest.TestCase):
    def fixture(self):
        spec=importlib.util.spec_from_file_location('pre_uia_menu_candidate',E2E/'owned_native_menu.py')
        m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        p=object.__new__(m.NativeMenuProbe);c=Clock();calls=[];p.clock=c;p.deadline=6.
        binding=dict(document=11,parent=55,child=56,officePid=88)
        scope=dict(version=1,binding=dict(binding),shellPid=77,shellCreationTime=100,
            officeCreationTime=200,startedAt=1.,deadline=6.,operation='open-escape',gesture=True)
        p._identity_scope=scope
        p._menu_classification_context=({k:copy.deepcopy(v)for k,v in scope.items()if k not in ('operation','gesture')},lambda:None)
        p._source_generation_binding=dict(binding,shellPid=77,shellCreationTime=100,
            shellHandleValue=8,engineCreationTime=200,engineHandleValue=9)
        p._point_source=dict(shellHandle=8,engineHandle=9)
        p.source_selection=p._source_bound_selection=object()
        p._native_point_profile_version=4;p._native_identity_diagnostic=0
        p._source_input_use_code=3
        p._source_input_receipt=dict(target='file',inputStartedAt=1.,inputCallAttempts=1,
            requestedInputs=2,insertedInputs=2,chosenPhysicalPoint=[40,30])
        p._identity_refs={};p._physical_file_refresh=False
        p.interop={'lastCall':{'sentinel':1},'primaryFailure':{'code':9}}
        p._observed_call=object();p._diagnostic_sink=object();p.provider_client=object()
        state=NS(foreground=11,capture=99,menu=99,flags=4,focus=56,mutate=None,
            native_error=None,engine_birth=200,engine_reads=0,hit=99)
        windows={11:(77,7,11),55:(77,7,11),56:(88,9,11),99:(88,9,99),777:(999,19,777)}
        def native(name,fn):
            def call(*args):
                calls.append(name)
                if state.native_error is not None:raise state.native_error
                if state.mutate is not None:state.mutate(name)
                return fn(*args)
            return call
        def identity(hwnd,pid):
            owner,thread,_=windows[hwnd];pid._obj.value=owner;return thread
        def gui(thread,pointer):
            value=pointer._obj;value.active=11;value.focus=state.focus
            value.capture=state.capture;value.menuOwner=state.menu;value.flags=state.flags
            return 1
        def times(handle,*values):
            if handle==9:state.engine_reads+=1
            value=100 if handle==8 else state.engine_birth
            values[0]._obj.low=value;return 1
        p.user=NS(**{name:native(name,fn)for name,fn in dict(
            IsWindow=lambda hwnd:int(hwnd in windows),GetWindowThreadProcessId=identity,
            GetAncestor=lambda hwnd,kind:windows[hwnd][2],
            GetPropW=lambda hwnd,name:55 if name.endswith('ParentHwnd')else 56,
            IsChild=lambda parent,child:int((parent,child)in((11,55),(55,56),(56,56))),
            GetGUIThreadInfo=gui,GetForegroundWindow=lambda:state.foreground,
            GetWindow=lambda hwnd,kind:56 if hwnd==99 else 0,
            GetThreadDpiAwarenessContext=lambda:123,
            AreDpiAwarenessContextsEqual=lambda a,b:int(a==123 and b==-4),
            WindowFromPhysicalPoint=lambda point:state.hit).items()})
        p.kernel=NS(GetProcessId=native('GetProcessId',lambda h:77 if h==8 else 88),
            GetProcessTimes=native('GetProcessTimes',times),
            WaitForSingleObject=native('WaitForSingleObject',lambda h,ms:258))
        exports=tuple(vars(p.user).values())+tuple(vars(p.kernel).values())
        p._native_timeout_exempt=lambda function,context:any(function is f for f in exports)
        return m,p,binding,c,calls,state

    def observe(self):
        m,p,b,c,calls,state=self.fixture();m._observe_pre_uia_win32(p,b,'save')
        return m,p,b,c,calls,state,p.interop['preUiaWin32']

    def test_snapshot_observes_win32_once_before_its_original_first_uia_call(self):
        m,p,b,c,calls,state=self.fixture();primary=AssertionError('synthetic original UIA failure')
        def root(hwnd):
            calls.append('UIA')
            self.assertEqual(p.interop['preUiaWin32']['complete'],1)
            raise primary
        p._root=root
        with self.assertRaises(AssertionError)as caught:p.snapshot(b,'save')
        self.assertIs(caught.exception,primary);self.assertEqual(calls[-1],'UIA')
        self.assertEqual(calls.count('GetGUIThreadInfo'),2) # each original thread once
        self.assertEqual(p.interop['preUiaWin32']['snapshotOrdinal'],1)

    def test_closed_packet_reuses_real_attachment_and_gui_helpers(self):
        m,p,b,c,calls,state,row=self.observe()
        self.assertIs(m._pre_uia_win32_packet(row),row)
        self.assertEqual((row['complete'],row['authority'],row['readinessQualified']),(1,0,0))
        self.assertEqual(row['engineGui'][3:8],[88,11,99,99,4])
        self.assertEqual(row['pointOwner'],[99,88,9,99,2,2,1])
        self.assertLessEqual(len(json.dumps(row,separators=(',',':')).encode()),4096)
        for value in row.values():
            self.assertTrue(type(value)is int or type(value)is list and all(type(n)is int for n in value))

    def test_source_change_during_query_preserves_prefix_and_cannot_claim_complete(self):
        m,p,b,c,calls,state=self.fixture()
        def mutate(name):
            if name=='GetGUIThreadInfo':p._source_generation_binding['engineCreationTime']=201
        state.mutate=mutate;m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
        self.assertEqual((row['complete'],row['errorCode'],row['sourceUnchanged']),(0,3,0))
        self.assertEqual(calls.count('GetGUIThreadInfo'),1)

    def test_preexisting_generation_change_prevents_native_queries(self):
        m,p,b,c,calls,state=self.fixture();p._source_generation_binding['child']=777
        m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(calls,[]);self.assertEqual(p.interop['preUiaWin32']['errorCode'],1)

    def test_native_generation_readback_change_is_unknown_after(self):
        m,p,b,c,calls,state=self.fixture()
        def mutate(name):
            if name=='GetProcessTimes'and state.engine_reads:state.engine_birth=201
        state.mutate=mutate;m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
        self.assertEqual(row['complete'],0);self.assertEqual(row['errorCode'],5)
        self.assertTrue(row['knownMask']&4);self.assertFalse(row['knownMask']&512)

    def test_native_poison_cannot_change_primary_identity_or_primary_observer_state(self):
        m,p,b,c,calls,state=self.fixture()
        class Poison(BaseException):
            def __str__(self):raise AssertionError('must not format native failure')
            def __repr__(self):raise AssertionError('must not format native failure')
        state.native_error=Poison();primary=RuntimeError('original UIA boundary')
        p._root=lambda hwnd:(_ for _ in ()).throw(primary)
        before={key:getattr(p,key)for key in ('_observed_call','_diagnostic_sink','provider_client')}
        original=copy.deepcopy(p.interop)
        with self.assertRaises(RuntimeError)as caught:p.snapshot(b,'save')
        self.assertIs(caught.exception,primary)
        self.assertEqual({k:v for k,v in p.interop.items()if k!='preUiaWin32'},original)
        for key,value in before.items():self.assertIs(getattr(p,key),value)
        self.assertEqual(p.deadline,6.);self.assertEqual(p.interop['preUiaWin32']['errorCode'],7)

    def test_original_budget_is_not_extended_and_late_native_result_is_not_known(self):
        m,p,b,c,calls,state=self.fixture()
        def expire(name):c.now=6.
        state.mutate=expire;m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(len(calls),1);self.assertEqual(p.deadline,6.)
        self.assertEqual(p.interop['preUiaWin32']['errorCode'],2)
        self.assertEqual(p.interop['preUiaWin32']['knownMask'],3)

    def test_near_expiry_observation_is_skipped_without_native_call_or_sleep(self):
        m,p,b,c,calls,state=self.fixture();c.now=5.96
        m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(calls,[]);self.assertEqual(p.interop['preUiaWin32']['errorCode'],2)

    def test_foreign_foreground_and_popup_are_observed_without_becoming_admission(self):
        m,p,b,c,calls,state=self.fixture();state.foreground=777;state.hit=777
        m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
        self.assertEqual(row['foregroundBefore'][:4],[777,999,19,777])
        self.assertEqual(row['pointOwner'],[777,999,19,777,5,1,0])
        self.assertEqual((row['complete'],row['readinessQualified']),(1,0))

    def test_alt_f_context_has_no_invented_physical_point(self):
        m,p,b,c,calls,state=self.fixture();p._source_input_use_code=4
        p._source_input_receipt=dict(shortcut='ALT_F',inputStartedAt=1.,inputCallAttempts=1,requestedInputs=4,insertedInputs=4)
        m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
        self.assertEqual((row['inputUseCode'],row['shortcutCode']),(4,1))
        self.assertEqual(row['pointOwner'],[0]*7);self.assertNotIn('WindowFromPhysicalPoint',calls)

    def test_missing_or_partial_input_context_is_unknown_and_no_win32_is_read(self):
        for damage in ('absent','partial','bool'):
            m,p,b,c,calls,state=self.fixture()
            if damage=='absent':p._source_input_receipt=None
            elif damage=='partial':p._source_input_receipt['insertedInputs']=1
            else:p._source_input_receipt['inputCallAttempts']=True
            m._observe_pre_uia_win32(p,b,'save')
            self.assertEqual(calls,[]);self.assertEqual(p.interop['preUiaWin32']['complete'],0)

    def test_fixed_native_export_mutation_cannot_be_used(self):
        m,p,b,c,calls,state=self.fixture();p.kernel.GetProcessId=lambda handle:77
        m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(calls,[]);self.assertEqual(p.interop['preUiaWin32']['errorCode'],4)

    def test_source_input_values_changed_inside_native_query_are_not_current_context(self):
        for key,value in (('insertedInputs',1),('chosenPhysicalPoint',[41,30]),('chosenPhysicalPoint',[True,30]),('inputCallAttempts',True)):
            m,p,b,c,calls,state=self.fixture()
            state.mutate=lambda name:p._source_input_receipt.__setitem__(key,value)
            m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
            self.assertEqual((row['errorCode'],row['complete'],row['sourceUnchanged']),(3,0,0))
            self.assertEqual(len(calls),1)

    def test_post_attachment_export_change_does_not_promote_pre_attachment(self):
        m,p,b,c,calls,state=self.fixture();reads=[]
        original=p.user.GetPropW
        def prop(hwnd,name):
            reads.append(name)
            return 777 if len(reads)>2 else original(hwnd,name)
        p.user.GetPropW=prop
        admitted=p._native_timeout_exempt
        p._native_timeout_exempt=lambda fn,ctx:fn is prop or admitted(fn,ctx)
        m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
        self.assertTrue(row['knownMask']&8);self.assertFalse(row['knownMask']&256)
        self.assertEqual((row['complete'],row['errorCode']),(0,7))

    def test_ctypes_last_error_is_restored_without_exposing_or_reformatting_it(self):
        m,p,b,c,calls,state=self.fixture();last=[123];restored=[]
        state.mutate=lambda name:last.__setitem__(0,456)
        def restore(value):last[0]=value;restored.append(1)
        with patch.object(m.C,'get_last_error',lambda:last[0],create=True),patch.object(m.C,'set_last_error',restore,create=True):
            m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(last,[123]);self.assertEqual(restored,[1])

    def test_exact_one_call_inverse_preserves_the_entire_original_snapshot_ast(self):
        from test_focused_menu_boundary_observer import without_first_popup_observation
        tree=ast.parse(without_first_popup_observation(self,(E2E/'owned_native_menu.py').read_text()))
        probe=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='NativeMenuProbe')
        method=next(n for n in probe.body if isinstance(n,ast.FunctionDef)and n.name=='snapshot')
        expected=ast.dump(ast.parse('_observe_pre_uia_win32(self,binding,target)').body[0],include_attributes=False)
        indices=[i for i,n in enumerate(method.body)if ast.dump(n,include_attributes=False)==expected]
        self.assertEqual(len(indices),1);index=indices[0]
        self.assertEqual(ast.unparse(method.body[index-1]),'self._active_target = target')
        self.assertEqual(method.body[index+1].targets[0].id,'physical')
        method.body.pop(index)
        self.assertEqual(hashlib.sha256(ast.dump(method,include_attributes=False).encode()).hexdigest(),
            '8814bae4ef03ccda0f34c07e1f57d1c977701d63d683624c5c1480aeb71f9b90')

    def test_shared_ledger_inverse_rejects_missing_duplicate_moved_and_foreign_delta(self):
        from test_focused_menu_boundary_observer import without_pre_uia_win32,without_first_popup_observation
        source=without_first_popup_observation(self,(E2E/'owned_native_menu.py').read_text())
        call='_observe_pre_uia_win32(self,binding,target)'
        for damage in ('missing','duplicate','moved','changed','extra'):
            tree=ast.parse(source)
            probe=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='NativeMenuProbe')
            method=next(n for n in probe.body if isinstance(n,ast.FunctionDef)and n.name=='snapshot')
            index=next(i for i,n in enumerate(method.body)if ast.dump(n,include_attributes=False)==ast.dump(ast.parse(call).body[0],include_attributes=False))
            if damage=='missing':method.body.pop(index)
            elif damage=='duplicate':method.body.insert(index,copy.deepcopy(method.body[index]))
            elif damage=='moved':method.body.insert(0,method.body.pop(index))
            elif damage=='changed':method.body[index]=ast.parse('_observe_pre_uia_win32(self,binding,"file")').body[0]
            else:method.body.insert(index,ast.parse('self._root(binding["child"])').body[0])
            with self.subTest(damage=damage),self.assertRaises(ValueError):without_pre_uia_win32(tree)

    def test_retained_reference_or_export_generation_change_cannot_be_complete(self):
        for damage in ('references','export'):
            m,p,b,c,calls,state=self.fixture();admitted=p._native_timeout_exempt
            if damage=='references':state.mutate=lambda name:p._identity_refs.__setitem__('foreign',object())
            else:
                state.mutate=lambda name:setattr(state,'revoked',True)
                p._native_timeout_exempt=lambda fn,context:not getattr(state,'revoked',False)and admitted(fn,context)
            m._observe_pre_uia_win32(p,b,'save');row=p.interop['preUiaWin32']
            self.assertEqual(row['errorCode'],3 if damage=='references'else 4)
            self.assertEqual((row['complete'],len(calls)),(0,1))

    def test_latest_packet_is_bounded_and_legacy_profile_is_unchanged(self):
        m,p,b,c,calls,state=self.fixture()
        for _ in range(3):m._observe_pre_uia_win32(p,b,'save')
        self.assertEqual(p.interop['preUiaWin32']['snapshotOrdinal'],3)
        self.assertIs(type(p.interop['preUiaWin32']),dict)
        original=copy.deepcopy(p.interop);calls.clear();p._native_point_profile_version=2
        m._observe_pre_uia_win32(p,b,'save');self.assertEqual(p.interop,original);self.assertEqual(calls,[])

    def test_closed_consumer_rejects_authority_extra_keys_wrong_types_and_bounds(self):
        m,p,b,c,calls,state,row=self.observe()
        for damage in ('authority','key','bool','big','vector','known'):
            value=copy.deepcopy(row)
            if damage=='authority':value['authority']=1
            elif damage=='key':value['privateText']='not permitted'
            elif damage=='bool':value['complete']=True
            elif damage=='big':value['foregroundBefore'][0]=1<<64
            elif damage=='vector':value['hostGui'].append(0)
            else:value['knownMask']=1<<20
            with self.subTest(damage=damage),self.assertRaises((ValueError,AssertionError)):
                m._pre_uia_win32_packet(value)


if __name__=='__main__':unittest.main()
