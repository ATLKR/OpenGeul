"""Synthetic real-controller/SDK comparison observation; no Windows COM or input."""
import copy
import ctypes as C
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch
import test_owned_native_menu as boundaries
import test_native_menu_msaa_hit as metadata

class RetainedNativeCompareTests(unittest.TestCase):
    def fixture(self, *, profile=True, raw_bool=0, raw_hr=0):
        owner=boundaries.OwnedNativeMenuTests('runTest');self.addCleanup(owner.doCleanups)
        m,api,process,record,clock,b=owner.real_chrome_fixture()
        abi=importlib.import_module('native_menu_msaa_hit')
        spec=metadata.sdk_fixture()
        spec['element_interface']._methods_.append(b.interface._methods_[0])
        sdk=abi.SdkAbi(**spec);state=dict(rawCalls=0,inRole=False,thread=17,rawBool=raw_bool,rawHr=raw_hr)
        proto=C.CFUNCTYPE(C.c_int32,C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p)
        def native(this,left,right,out):
            state['rawCalls']+=1
            state.setdefault('rawBudgets',[]).append(dict(probe._observed_call['providerBudget']))
            if 'matrixPair' in state:
                hr,bits=state['matrixPair'](left,right)
            else:
                self.assertEqual(left,right);hr,bits=state['rawHr'],state['rawBool']
            C.cast(out,C.POINTER(C.c_int32))[0]=bits
            callback=state.get('afterRaw')
            if callback:callback()
            return hr
        callback=proto(native);slot=sdk.slots['compare']
        table=(C.c_void_p*(slot+1))();table[slot]=C.cast(callback,C.c_void_p).value
        obj=(C.c_void_p*1)(C.cast(table,C.c_void_p).value)
        client_type=type('SyntheticClient',(C.c_void_p,),{'__com_interface__':spec['client_interface']})
        client=client_type(C.addressof(obj))
        for name,value in vars(b.probe.uia.iuia).items():setattr(client,name,value)
        original_node=b.Node
        class Node(original_node):
            __com_interface__=spec['element_interface']
            def __init__(self,key):
                C.c_void_p.__init__(self,4096+16*(b.wrapper_count+1));original_node.__init__(self,key)
                state.setdefault('nodeRoles',{})[self.value]=key
        b.Node=Node
        high=b.compare
        def compare(left,right):
            if state['inRole'] and left is right and left.key=='file':
                if 'throwHigh' in state:raise state['throwHigh']
                return False
            return high(left,right)
        client.CompareElements=compare
        probe=b.probe;probe.uia.iuia=client;probe.provider_client=client
        from test_native_uia_sdk import borrowed_comparison_backend
        backend=borrowed_comparison_backend(native)
        probe._compiled_sdk=backend;probe._sdk_backend=lambda:backend
        probe._uia_library=NS(IUIAutomation=spec['client_interface'],IUIAutomationElement=spec['element_interface'],
            IUIAutomationLegacyIAccessiblePattern=spec['legacy_interface'])
        class Function:
            def __init__(self,fn):self.fn=fn
            def __call__(self,*args):return self.fn(*args)
        def apartment(kind,qualifier):
            kind._obj.value=1;qualifier._obj.value=0;return 0
        ole=NS(CoGetApartmentType=Function(apartment))
        probe.kernel=NS(GetCurrentThreadId=Function(lambda:state['thread']))
        probe.foreground=m.NativeActivationProbe.foreground.__get__(probe)
        probe.last_foreground_snapshot=dict(rawHwnd=11,rootHwnd=11)
        self.enterContext(patch.object(C,'WinDLL',lambda name:ole,create=True))
        self.enterContext(patch.object(C,'WINFUNCTYPE',C.CFUNCTYPE,create=True))
        com=ModuleType('comtypes');com.GUID=spec['guid_type'];com.HRESULT=spec['hresult_type']
        automation=ModuleType('comtypes.automation');automation.VARIANT=spec['variant_type']
        self.enterContext(patch.dict(sys.modules,{'comtypes':com,'comtypes.automation':automation}))
        probe._native_point_profile=profile;probe._native_point_profile_version=1;probe._native_identity_diagnostic=0
        if profile:
            process.opengeul_native_menu_point_profile=True
            probe._admit_provider_creator()
        b.native.engine['handleValue']=9
        original_role=probe._role
        def role(element):
            state['inRole']=True
            try:return original_role(element)
            finally:state['inRole']=False
        probe._role=role
        state['keepalive']=(callback,table,obj,client,Node,abi,spec)
        return m,api,process,record,clock,b,state

    def run_failure(self,fixture, before_collect=None):
        m,api,process,record,clock,b,state=fixture
        observer=None
        try:observer=importlib.import_module('native_menu_self_compare_observer')
        except ModuleNotFoundError:pass
        saved={}
        collecting_patch=None
        if observer is not None:
            original=observer.collect
            def collecting(probe,left,right):
                saved['primary']=sys.exception()
                saved['interop']=dict(probe.interop)
                saved['lastCall']=copy.deepcopy(probe.interop.get('lastCall'))
                saved['roleRows']=copy.deepcopy(probe.interop.get('lastRoleComparisons'))
                saved['attrs']={n:(n in vars(probe),vars(probe).get(n)) for n in
                    ('_diagnostic_sink','_observed_call','_last_call_exception','provider_timeout_verified','last_foreground_snapshot')}
                saved['exceptionState']=(saved['primary'].__cause__,saved['primary'].__context__,saved['primary'].__suppress_context__)
                cleanup=before_collect(fixture) if before_collect else None
                try:value=original(probe,left,right)
                finally:
                    if callable(cleanup):cleanup()
                try:
                    for n,(present,old) in saved['attrs'].items():
                        self.assertEqual(n in vars(probe),present)
                        if present:self.assertIs(vars(probe)[n],old)
                    self.assertEqual(probe.interop.get('lastCall'),saved['lastCall'])
                    self.assertEqual(probe.interop.get('lastRoleComparisons'),saved['roleRows'])
                    for k,old in saved['interop'].items():self.assertIs(probe.interop[k],old)
                except AssertionError as error:saved['observerValidationError']=error
                return value
            collecting_patch=patch.object(observer,'collect',collecting);collecting_patch.start()
        caught=None
        try:m.click_native_menu_action(api,process,11,record,'save',probe=b.probe,clock=clock)
        except BaseException as error:caught=error
        finally:
            if collecting_patch is not None:collecting_patch.stop()
        if 'observerValidationError' in saved:raise saved['observerValidationError']
        self.assertIs(type(caught),AssertionError)
        self.assertEqual(caught.args,('Retained native menu self comparison failed',))
        if saved:
            self.assertIs(caught,saved['primary'])
            self.assertEqual((caught.__cause__,caught.__context__,caught.__suppress_context__),saved['exceptionState'])
        self.assertEqual([x for x in b.native.calls if type(x) is tuple and x[0] in ('click','key')],[])
        self.assertIn(('close',9),b.native.calls);self.assertIn('dpi-restore',b.native.calls)
        action=record['nativeMenuActions'][-1]
        self.assertIs(action['success'],False);self.assertIs(action['engineHandleReleased'],True)
        self.assertIn('retainedSelfNativeObservation',b.probe.interop,
            'C2 must retain a closed observation or explicit unknown without changing its failure')
        return b.probe.interop['retainedSelfNativeObservation'],state,action

    def test_raw_success_false_and_true_never_change_the_original_failure(self):
        for value in (0,1):
            with self.subTest(value=value):
                observation,state,action=self.run_failure(self.fixture(raw_bool=value))
                self.assertEqual(state['rawCalls'],1)
                self.assertEqual(observation['statusCode'],1)
                self.assertEqual(observation['observedMask']&12,12)
                self.assertEqual(observation['outBoolBits'],value)
                self.assertEqual(observation['acceptanceEligible'],0)

    def test_normal_profile_is_explicit_unknown_and_never_synthesizes_prerequisites(self):
        fixture=self.fixture(profile=False)
        observation,state,action=self.run_failure(fixture)
        self.assertEqual(state['rawCalls'],0);self.assertEqual(observation['observedMask'],0)
        self.assertNotIn('_provider_creator',vars(fixture[5].probe))
        self.assertNotIn('_point_source',vars(fixture[5].probe))

    def test_wrong_thread_expiry_pending_foreign_binding_and_handle_make_no_raw_call(self):
        def wrong_thread(f):f[6]['thread']=18
        def expired(f):f[4].now=6.
        def pending(f):
            change=patch.object(f[6]['keepalive'][-2],'_active',NS(pending=True))
            change.start();return change.stop
        def foreign_binding(f):f[1].attachment=lambda hwnd:(55,56,999)
        def foreign_handle(f):f[5].probe._point_source['engineHandle']=10
        for change in (wrong_thread,expired,pending,foreign_binding,foreign_handle):
            with self.subTest(change=change.__name__):
                observation,state,action=self.run_failure(self.fixture(),change)
                self.assertEqual(state['rawCalls'],0)
                self.assertEqual(observation['nativeAttempted'],0)
                self.assertNotEqual(observation['statusCode'],1)

    def test_unsupported_sdk_flags_or_bool_width_make_no_raw_call(self):
        for damage in ('flags','width'):
            def change(f):
                item=f[6]['keepalive'][-1]['client_interface']._methods_[-1]
                if damage=='flags':item.paramflags=((1,'a'),(1,'b'),(2,'c'))
                else:item.argtypes=(*item.argtypes[:2],C.POINTER(C.c_int16))
            with self.subTest(damage=damage):
                observation,state,action=self.run_failure(self.fixture(),change)
                self.assertEqual(state['rawCalls'],0);self.assertNotEqual(observation['statusCode'],1)

    def test_failed_native_hresult_does_not_label_initial_out_as_false(self):
        observation,state,action=self.run_failure(self.fixture(raw_hr=-2147467259))
        self.assertEqual(state['rawCalls'],1)
        self.assertTrue(observation['observedMask']&4)
        self.assertFalse(observation['observedMask']&8)
        self.assertEqual(observation['hresultBits'],2147500037)
        self.assertEqual(observation['acceptanceEligible'],0)

    def test_expiry_after_native_return_preserves_prefix_without_completing_observation(self):
        fixture=self.fixture();fixture[6]['afterRaw']=lambda:setattr(fixture[4],'now',6.)
        observation,state,action=self.run_failure(fixture)
        self.assertEqual(state['rawCalls'],1);self.assertNotEqual(observation['statusCode'],1)
        self.assertEqual(observation['acceptanceEligible'],0)

    def test_setup_failure_and_late_foreign_owner_never_replace_the_primary(self):
        def bad_setup(f):
            def failed():raise TypeError('Synthetic setup failure')
            change=patch.object(f[5].probe,'_provider_timeout',side_effect=failed)
            change.start();return change.stop
        observation,state,action=self.run_failure(self.fixture(),bad_setup)
        self.assertEqual(state['rawCalls'],0);self.assertEqual(observation['nativeAttempted'],0)
        fixture=self.fixture();fixture[6]['afterRaw']=lambda:setattr(fixture[1],'attachment',lambda h:(55,56,999))
        observation,state,action=self.run_failure(fixture)
        self.assertEqual(state['rawCalls'],1);self.assertNotEqual(observation['statusCode'],1)

    def test_throwing_original_com_call_never_enters_c2_or_raw_observation(self):
        fixture=self.fixture();m,api,process,record,clock,b,state=fixture
        class Failure(Exception):
            def __str__(self):raise AssertionError('Exception text read')
            def __repr__(self):raise AssertionError('Exception representation read')
        primary=Failure();state['throwHigh']=primary
        caught=None
        try:m.click_native_menu_action(api,process,11,record,'save',probe=b.probe,clock=clock)
        except BaseException as error:caught=error
        self.assertIs(caught,primary);self.assertEqual(state['rawCalls'],0)
        self.assertNotIn('retainedSelfNativeObservation',b.probe.interop)

    def test_existing_diagnostic_sink_does_not_start_or_publish_another_observation(self):
        fixture=self.fixture();m,api,process,record,clock,b,state=fixture
        observer=importlib.import_module('native_menu_self_compare_observer')
        b.probe._diagnostic_sink={}
        with patch.object(observer,'collect',wraps=observer.collect) as collect:
            with self.assertRaisesRegex(AssertionError,'Retained native menu self comparison failed'):
                m.click_native_menu_action(api,process,11,record,'save',probe=b.probe,clock=clock)
        self.assertEqual(collect.call_count,0)
        self.assertEqual(state['rawCalls'],0)
        self.assertNotIn('retainedSelfNativeObservation',b.probe.interop)

    def test_collector_cannot_initialize_or_recreate_a_uia_client(self):
        def no_initialization(f):
            change=patch.object(f[5].probe,'_ensure_provider',side_effect=AssertionError('Unexpected provider initialization'))
            change.start();return change.stop
        observation,state,action=self.run_failure(self.fixture(),no_initialization)
        self.assertEqual(state['rawCalls'],1)
        self.assertEqual(observation['statusCode'],1)

    def matrix_fixture(self, *, damage=None, pair_bits=(0,1,0), pair_hr=0, mutation=None, mutate_pair=1):
        fixture=self.fixture(raw_bool=1)
        m,api,process,record,clock,b,state=fixture
        original_collect=importlib.import_module('native_menu_self_compare_observer').collect
        state['matrixReads']=[];state['matrixPairs']=[]
        def prepare(unused):
            probe=b.probe;scope=probe._identity_scope;binding=scope['binding']
            probe._native_point_profile_version=4
            selected=object();probe.source_selection=probe._source_bound_selection=selected
            probe._source_generation_binding=dict(binding,shellPid=scope['shellPid'],
                shellCreationTime=scope['shellCreationTime'],engineCreationTime=scope['officeCreationTime'],
                shellHandleValue=probe._point_source['shellHandle'],engineHandleValue=probe._point_source['engineHandle'])
            roles=['file','bar','peer','contrast-edit']
            proof=dict(scope=copy.deepcopy(scope),roles=roles,positive={r:True for r in roles},
                negative=[[a,z,False]for i,a in enumerate(roles)for z in roles[i+1:]])
            snap=dict(binding=dict(binding),identityProof=proof,
                control=dict(pid=binding['officePid'],controlType='MenuItem',rectangle=[20,20,80,40]))
            receipt=dict(target='file',chosenPhysicalPoint=[50,30],snapshots=[copy.deepcopy(snap)for _ in range(3)],
                inputCallAttempts=1,requestedInputs=2,insertedInputs=2,clickCompleted=True)
            probe._source_input_receipt=receipt;probe._source_input_use_code=3
            old=probe._identity_refs['file'];old_value=old.value
            calls=0
            def pair(left,right):
                nonlocal calls
                calls+=1
                if calls==1:return state['rawHr'],state['rawBool']
                state['matrixPairs'].append((left==old_value,state['nodeRoles'].get(left),state['nodeRoles'].get(right)))
                if damage=='late-pair':clock.now=6.
                if damage=='generation-pair':probe._source_generation_binding['engineCreationTime']+=1
                if mutation and len(state['matrixPairs'])==mutate_pair:
                    if mutation=='context':probe._observed_call=dict(probe._observed_call)
                    elif mutation=='timeout-object':probe._observed_call['providerBudget']=dict(probe._observed_call['providerBudget'])
                    elif mutation=='timeout-content':probe._observed_call['providerBudget']['setupComplete']=True
                    elif mutation=='timeout-key':probe._observed_call['providerBudget']['syntheticExtra']=1
                    else:probe.provider_timeout_verified=False
                return pair_hr,pair_bits[len(state['matrixPairs'])-1]
            state['matrixPair']=pair
            original_point=probe.provider_client.ElementFromPoint
            def point(value):
                state['matrixReads'].append('point')
                if damage=='query-error':raise RuntimeError('SYNTHETIC PRIVATE source')
                if damage=='late-query':clock.now=6.
                node=original_point(value)
                if damage=='foreign-pid':
                    class Foreign(type(node)):
                        @property
                        def CurrentProcessId(self):return 999
                    node=Foreign('file')
                if damage=='role':node=b.Node('bar')
                if damage=='reentrant':
                    nested=original_collect(probe,old,old)
                    state.setdefault('nested',[]).append(nested)
                return node
            probe.provider_client.ElementFromPoint=point
            original_root=probe.provider_client.ElementFromHandle
            def root(hwnd):
                state['matrixReads'].append('root');return original_root(hwnd)
            probe.provider_client.ElementFromHandle=root
            if damage=='receipt-target':receipt['target']='save'
            elif damage=='receipt-count':receipt['insertedInputs']=1
            elif damage=='receipt-scope':receipt['snapshots'][0]['identityProof']['scope']['deadline']-=.1
            elif damage=='generation':probe._source_generation_binding['engineCreationTime']+=1
            elif damage=='point':receipt['chosenPhysicalPoint']=[400,400]
            elif damage=='old-hr':state['rawHr']=-2147467259
            for name in ('_role','_chrome','_fresh_proof','_fresh_proof_with_refs','discover_file','_ensure_provider'):
                setattr(probe,name,lambda *a,**k:(_ for _ in ()).throw(AssertionError('Recursive or creating helper forbidden')))
        return fixture,prepare

    def test_matrix_uses_actual_primitives_and_typed_three_pairs_without_rebasing(self):
        fixture,prepare=self.matrix_fixture()
        observation,state,action=self.run_failure(fixture,prepare)
        matrix=observation.get('freshMatrix')
        self.assertIsInstance(matrix,dict,'Missing bounded fresh identity triage')
        self.assertEqual((matrix['statusCode'],matrix['pairAttemptMask'],matrix['pairHresultMask'],
            matrix['pairBoolMask'],matrix['pairEqualMask']),(1,7,7,7,2))
        self.assertEqual((state['rawCalls'],state['matrixReads']),(4,['point','point','root']))
        self.assertEqual(state['matrixPairs'],[(True,'file','file'),(False,'file','file'),(False,'file','peer')])
        self.assertEqual(matrix['acceptanceEligible'],0)
        self.assertLess(len(__import__('json').dumps(observation)),4096)
        self.assertIs(action['success'],False)

    def call_observations(self,observation):
        rows=observation.get('callObservations')
        self.assertIsInstance(rows,list,'Existing diagnostic call budgets/clocks were discarded')
        self.assertEqual(len(rows),4)
        fields={'callCode','setupComplete','providerObservedMask','providerVerifiedMask',
            'remainingMicros','requestedMs','connectionReadbackMs','transactionReadbackMs',
            'entered','completed','hresultObserved','hresultBits','boolObserved','boolBits',
            'clockObservedMask','startedOffsetMicros','finishedOffsetMicros','elapsedKnown',
            'elapsedMicros','clockClipped'}
        for code,row in enumerate(rows,1):
            self.assertEqual(set(row),fields)
            self.assertTrue(all(type(v)is int and 0<=v<1<<32 for v in row.values()))
            self.assertEqual(row['callCode'],code)
        self.assertLess(len(__import__('json').dumps(observation).encode()),4096)
        return rows

    def test_existing_four_calls_retain_timeout_clock_and_raw_outcome_rows(self):
        fixture,prepare=self.matrix_fixture(pair_bits=(1,1,0))
        clock,state=fixture[4],fixture[6]
        state['afterRaw']=lambda:setattr(clock,'now',clock.now+.125)
        observation,state,action=self.run_failure(fixture,prepare)
        rows=self.call_observations(observation)
        self.assertEqual((state['rawCalls'],state['matrixReads']),(4,['point','point','root']))
        for index,(row,budget) in enumerate(zip(rows,state['rawBudgets'])):
            for key in ('setupComplete','remainingMicros','requestedMs','connectionReadbackMs','transactionReadbackMs'):
                self.assertEqual(row[key],budget[key])
            self.assertEqual((row['providerObservedMask'],row['providerVerifiedMask']),(15,3))
            self.assertEqual((row['entered'],row['completed'],row['hresultObserved'],row['hresultBits']),(1,1,1,0))
            self.assertEqual((row['boolObserved'],row['boolBits']),(1,(1,1,1,0)[index]))
            self.assertEqual((row['clockObservedMask'],row['elapsedKnown'],row['elapsedMicros'],row['clockClipped']),(3,1,125000,0))
            self.assertEqual((row['startedOffsetMicros'],row['finishedOffsetMicros']),(index*125000,(index+1)*125000))
        self.assertIs(action['success'],False)
        self.assertEqual((action['startedAt'],action['deadline']),(1.,6.))

    def test_failed_native_hresult_retains_known_prefix_and_never_invents_bool(self):
        fixture,prepare=self.matrix_fixture(damage='old-hr')
        fixture[6]['afterRaw']=lambda:setattr(fixture[4],'now',1.25)
        observation,state,_=self.run_failure(fixture,prepare)
        rows=self.call_observations(observation)
        self.assertEqual((state['rawCalls'],state['matrixReads']),(1,[]))
        self.assertEqual((rows[0]['completed'],rows[0]['hresultObserved'],rows[0]['hresultBits']),(1,1,2147500037))
        self.assertEqual((rows[0]['boolObserved'],rows[0]['boolBits']),(0,0))
        self.assertEqual((rows[0]['elapsedKnown'],rows[0]['elapsedMicros']),(1,250000))
        self.assertTrue(all(row['entered']==row['completed']==row['hresultObserved']==row['boolObserved']==0 for row in rows[1:]))

    def test_scope_start_mutation_cannot_rebase_diagnostic_clocks(self):
        fixture=self.fixture(raw_bool=1)
        def mutate():
            fixture[4].now=1.25
            fixture[5].probe._identity_scope['startedAt']=1.1
        fixture[6]['afterRaw']=mutate
        observation,state,action=self.run_failure(fixture)
        row=self.call_observations(observation)[0]
        self.assertEqual(state['rawCalls'],1)
        self.assertEqual((row['clockObservedMask'],row['elapsedKnown'],row['clockClipped']),(3,1,0))
        self.assertEqual((row['startedOffsetMicros'],row['finishedOffsetMicros'],row['elapsedMicros']),(0,250000,250000))
        self.assertNotEqual(observation['statusCode'],1)
        self.assertIs(action['success'],False)
        self.assertEqual(action['deadline'],6.)

    def test_late_return_keeps_completed_prefix_without_inventing_a_finish_clock(self):
        fixture=self.fixture(raw_bool=1)
        fixture[6]['afterRaw']=lambda:setattr(fixture[4],'now',6.)
        observation,state,_=self.run_failure(fixture)
        first=self.call_observations(observation)[0]
        self.assertEqual(state['rawCalls'],1)
        self.assertEqual((first['entered'],first['completed'],first['hresultObserved']),(1,1,1))
        self.assertEqual((first['clockObservedMask'],first['elapsedKnown'],first['elapsedMicros']),(1,0,0))
        self.assertNotEqual(observation['statusCode'],1)

    def test_unattempted_calls_remain_explicit_numeric_unknown(self):
        observation,state,_=self.run_failure(self.fixture(profile=False))
        rows=self.call_observations(observation)
        self.assertEqual(state['rawCalls'],0)
        self.assertTrue(all(all(v==0 for k,v in row.items() if k!='callCode') for row in rows))

    def test_failed_fresh_pair_keeps_earlier_rows_and_leaves_later_calls_unknown(self):
        fixture,prepare=self.matrix_fixture(pair_hr=-2147467259)
        clock=fixture[4]
        fixture[6]['afterRaw']=lambda:setattr(clock,'now',clock.now+.125)
        observation,state,_=self.run_failure(fixture,prepare)
        rows=self.call_observations(observation)
        self.assertEqual((state['rawCalls'],state['matrixReads']),(2,['point','point','root']))
        self.assertEqual((rows[0]['hresultBits'],rows[0]['boolObserved'],rows[0]['boolBits']),(0,1,1))
        self.assertEqual((rows[1]['completed'],rows[1]['hresultObserved'],rows[1]['hresultBits']),(1,1,2147500037))
        self.assertEqual((rows[1]['boolObserved'],rows[1]['boolBits'],rows[1]['elapsedKnown'],rows[1]['elapsedMicros']),(0,0,1,125000))
        self.assertTrue(all(row['entered']==row['completed']==row['hresultObserved']==0 for row in rows[2:]))

    def test_narrowed_deadline_does_not_expand_the_original_observer_scope(self):
        fixture,prepare=self.matrix_fixture()
        def narrow(value):
            prepare(value);value[5].probe.deadline=2.5
        observation,state,action=self.run_failure(fixture,narrow)
        rows=self.call_observations(observation)
        self.assertEqual((state['rawCalls'],state['matrixReads']),(0,[]))
        self.assertTrue(all(row['entered']==row['completed']==row['clockObservedMask']==0 for row in rows))
        self.assertEqual((fixture[5].probe.deadline,action['deadline']),(2.5,6.))

    def test_invalid_receipt_source_or_point_never_starts_fresh_uia(self):
        for damage in ('receipt-target','receipt-count','receipt-scope','generation','point','old-hr'):
            with self.subTest(damage=damage):
                fixture,prepare=self.matrix_fixture(damage=damage)
                observation,state,_=self.run_failure(fixture,prepare)
                self.assertEqual(state['matrixReads'],[])
                self.assertEqual(state['rawCalls'],1)
                self.assertNotEqual(observation['freshMatrix']['statusCode'],1)

    def test_matrix_error_expiry_and_foreign_metadata_preserve_unknown_prefix(self):
        for damage in ('query-error','late-query','foreign-pid','role','late-pair','generation-pair'):
            with self.subTest(damage=damage):
                fixture,prepare=self.matrix_fixture(damage=damage)
                observation,state,_=self.run_failure(fixture,prepare)
                self.assertNotEqual(observation['freshMatrix']['statusCode'],1)
                self.assertLessEqual(state['rawCalls'],2)
                self.assertEqual(observation['freshMatrix']['pairBoolMask'],0)

    def test_matrix_hresult_and_relationships_are_numeric_not_acceptance(self):
        for hr,bits in ((-2147467259,(1,1,1)),(0,(1,0,1))):
            with self.subTest(hr=hr):
                fixture,prepare=self.matrix_fixture(pair_hr=hr,pair_bits=bits)
                observation,state,_=self.run_failure(fixture,prepare)
                matrix=observation['freshMatrix']
                self.assertEqual(matrix['acceptanceEligible'],0)
                self.assertTrue(all(type(v)is int for v in matrix.values()))
                if hr:self.assertEqual((matrix['pairBoolMask'],len(state['matrixPairs'])),(0,1))
                else:self.assertEqual((matrix['statusCode'],matrix['pairEqualMask']),(1,5))

    def test_matrix_reentrant_observation_cannot_issue_nested_provider_calls(self):
        fixture,prepare=self.matrix_fixture(damage='reentrant')
        observation,state,_=self.run_failure(fixture,prepare)
        self.assertEqual(observation['freshMatrix']['statusCode'],1)
        self.assertEqual(len(state['nested']),2)
        self.assertTrue(all(row['nativeAttempted']==0 and row['observedMask']==0 for row in state['nested']))

    def test_every_pair_rejects_changed_context_and_timeout_witness_before_bool(self):
        for ordinal in (1,2,3):
            for mutation in ('context','timeout-object','timeout-content','timeout-key','verified'):
                with self.subTest(ordinal=ordinal,mutation=mutation):
                    fixture,prepare=self.matrix_fixture(mutation=mutation,mutate_pair=ordinal)
                    observation,state,_=self.run_failure(fixture,prepare)
                    matrix=observation['freshMatrix']
                    self.assertEqual((matrix['statusCode'],len(state['matrixPairs'])),(2,ordinal))
                    self.assertEqual(matrix['pairBoolMask'],(1<<(ordinal-1))-1)
                    self.assertEqual(matrix['knownMask']&8,0)

if __name__=='__main__':unittest.main()
