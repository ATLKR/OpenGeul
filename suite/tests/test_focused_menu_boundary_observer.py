"""Exact native-menu comparison failure with synthetic existing UIA boundary."""
import ast
import copy
import importlib.util
import json
from pathlib import Path
import hashlib
import sys
from types import SimpleNamespace as NS
import unittest

BASE=Path(__file__).resolve().parents[2]
REPO=BASE
sys.path[:0]=[str(REPO/'suite/tests'),str(REPO/'suite/e2e'),str(REPO)]
import test_owned_native_menu as original


# Reverse exactly this reviewed SDK-call replacement before the original 14
# guard hashes are checked. Extra queries, weaker type guards or another branch
# cannot be normalized by this inverse. The original fixture remains immutable.
_COMPILED_RUNTIME_DELTA = "if getattr(self, '_native_point_profile_version', 1) == 4:\n    from native_menu_msaa_hit import _iid\n    kind = type(element)\n    interface = getattr(kind, '__com_interface__', None)\n    assert observation['declaration']['verified'] is True and issubclass(kind, C.c_void_p) and isinstance(interface, type) and any((_iid(base, 'element') for base in interface.__mro__)) and bool(C.cast(element, C.c_void_p).value), 'Compiled runtime-ID borrowed interface differs'\n    backend = self._sdk_backend()\n    anchor = backend.snapshot()\n    prefix = {}\n    from native_uia_sdk import runtime_packet\n    observation['backendCode'] = 1\n    try:\n        raw = self._uia_call(3, backend.runtime_id, element, prefix)\n    finally:\n        observation['compiledRuntime'] = runtime_packet(prefix)\n    assert self._sdk_backend() is backend and backend.snapshot() == anchor, 'Compiled runtime-ID backend changed'\nelse:\n    raw = self._uia_call(3, element.GetRuntimeId)"


def without_compiled_runtime(tree):
    tree=copy.deepcopy(tree)
    probe,=[node for node in tree.body if isinstance(node,ast.ClassDef)and node.name=='NativeMenuProbe']
    runtime,=[node for node in probe.body if isinstance(node,ast.FunctionDef)and node.name=='_runtime']
    candidates=[(index,node)for index,node in enumerate(runtime.body)if isinstance(node,ast.If)and any(isinstance(n,ast.Constant)and n.value=='_native_point_profile_version'for n in ast.walk(node.test))]
    if len(candidates)!=1:raise ValueError('Unexpected compiled runtime branch count')
    index,node=candidates[0]
    expected=ast.parse(_COMPILED_RUNTIME_DELTA).body[0]
    if ast.dump(node,include_attributes=False)!=ast.dump(expected,include_attributes=False):
        raise ValueError('Unreviewed compiled runtime replacement')
    runtime.body[index:index+1]=ast.parse('raw=self._uia_call(3,element.GetRuntimeId)').body
    return tree


def without_pre_uia_win32(tree):
    """Reverse only the reviewed observation call, preserving the old hashes."""
    tree=copy.deepcopy(tree)
    probe,=[node for node in tree.body if isinstance(node,ast.ClassDef)and node.name=='NativeMenuProbe']
    method,=[node for node in probe.body if isinstance(node,ast.FunctionDef)and node.name=='snapshot']
    expected=ast.dump(ast.parse('_observe_pre_uia_win32(self,binding,target)').body[0],include_attributes=False)
    found=[i for i,node in enumerate(method.body)if ast.dump(node,include_attributes=False)==expected]
    if len(found)!=1:raise ValueError('Unexpected pre-UIA observation call count')
    index=found[0]
    if (index==0 or index+1==len(method.body)
            or ast.dump(method.body[index-1],include_attributes=False)!=ast.dump(ast.parse('self._active_target=target').body[0],include_attributes=False)
            or not isinstance(method.body[index+1],ast.Assign)
            or ast.dump(method.body[index+1].targets[0],include_attributes=False)!=ast.dump(ast.Name(id='physical',ctx=ast.Store()),include_attributes=False)):
        raise ValueError('Unreviewed pre-UIA observation placement')
    method.body.pop(index)
    return tree


class FocusedBoundaryTests(unittest.TestCase):
    def test_compiled_runtime_inverse_rejects_missing_duplicate_or_changed_guards(self):
        source=(BASE/'suite/e2e/owned_native_menu.py').read_text()
        for damage in ('missing','duplicate','typeguard','extraquery'):
            tree=ast.parse(source)
            probe=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='NativeMenuProbe')
            runtime=next(n for n in probe.body if isinstance(n,ast.FunctionDef)and n.name=='_runtime')
            index=next(i for i,n in enumerate(runtime.body)if isinstance(n,ast.If)and any(isinstance(v,ast.Constant)and v.value=='_native_point_profile_version'for v in ast.walk(n.test)))
            if damage=='missing':runtime.body.pop(index)
            elif damage=='duplicate':runtime.body.insert(index,copy.deepcopy(runtime.body[index]))
            elif damage=='typeguard':runtime.body[index].body[3].test=ast.Constant(value=True)
            else:runtime.body[index].body.append(ast.parse('self._uia_call(3,element.GetRuntimeId)').body[0])
            with self.subTest(damage=damage),self.assertRaises(ValueError):without_compiled_runtime(tree)

    def setUp(self):
        path=BASE/'suite/e2e/owned_native_menu.py'
        self.assertTrue(path.is_file(),'Focused boundary candidate is missing')
        spec=importlib.util.spec_from_file_location('focused_boundary_candidate',path)
        self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)

    def fixture(self,*,target='blank'):
        owner=original.OwnedNativeMenuTests(methodName='runTest');self.addCleanup(owner.doCleanups)
        owner.feature=lambda:self.module
        m,api,process,record,clock,b=owner.real_chrome_fixture()
        p=b.probe;p._active_target='save';p._native_identity_diagnostic=0
        p.provider_client=p.uia.iuia
        p.provider_client.ConnectionTimeout=p.provider_client.TransactionTimeout=1
        p.begin_identity_scope(dict(document=11,parent=55,child=56,officePid=88),b.native.shell,b.native.engine,
            clock(),p.deadline,'keyboard-escape',True)
        p._identity_refs={'file':b.Node('file'),'bar':b.Node('bar'),'peer':b.Node('peer'),
            'contrast-edit':b.Node('edit'),'target:save':b.Node('save')}
        p.file_element=p._identity_refs['file'];p.menu_bar_element=p._identity_refs['bar'];p._uses_comparison=True
        state=NS(primary=None,originalLast=None,queries=[],calls=[],pid=88,kind=50011,offscreen=False,enabled=True,
            expire=False,pending=False,storage_failed=False,pid_failure=None,late_pid=False,phase=False,
            after_failure=None)
        class Cursor(b.Node):
            def __init__(self):super().__init__(target)
            @property
            def CurrentProcessId(self):
                state.queries.append('pid')
                if state.pid_failure is not None:raise state.pid_failure
                if state.late_pid:clock.now=p.deadline
                return state.pid
            @property
            def CurrentControlType(self):state.queries.append('kind');return state.kind
            @property
            def CurrentIsOffscreen(self):state.queries.append('offscreen');return state.offscreen
            @property
            def CurrentIsEnabled(self):state.queries.append('enabled');return state.enabled
            @property
            def CurrentNativeWindowHandle(self):
                if state.phase:raise AssertionError('Observer must not read a window handle')
                return 0
            @property
            def CurrentBoundingRectangle(self):
                if state.phase:raise AssertionError('Observer must not read geometry')
                return NS(left=0,top=0,right=1,bottom=1)
            @property
            def CurrentName(self):raise AssertionError('No name/text/title reads')
            def GetRuntimeId(self):
                if state.phase:raise AssertionError('Observer must not retry runtime identity')
                return ()
        cursor=Cursor();p.uia.iuia.GetFocusedElement=lambda:cursor
        previous_role=p._role
        def role(element):
            try:return previous_role(element)
            except BaseException as exc:
                state.primary=exc;state.originalLast=p.interop.get('lastCall');state.phase=True
                if state.expire:clock.now=p.deadline
                if state.pending:p._msaa_lease=NS(pending=True)
                if state.after_failure is not None:state.after_failure()
                raise
        p._role=role
        call=p._uia_call
        def counted(code,method,*args):state.calls.append(code);return call(code,method,*args)
        p._uia_call=counted
        return p,b,clock,state

    def assert_original_failure(self,p,state):
        with self.assertRaises(AssertionError) as caught:p._focused_menu([{'runtimeId':[]},{'runtimeId':[]}],0,1)
        self.assertIs(caught.exception,state.primary)
        self.assertEqual(caught.exception.args,('Native menu identity is unknown or ambiguous',))
        self.assertIs(p.interop['lastCall'],state.originalLast)
        self.assertEqual((p.interop['lastCall']['apiCode'],p.interop['lastCall']['failed']),(5,False))
        return p.interop.get('focusedBoundary')

    def test_original_role_failure_stays_failed_and_owned_numeric_observation_is_separate(self):
        p,b,clock,state=self.fixture();deadline=p.deadline
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict)
        self.assertEqual((row['observedMask'],row['ownerMatchesOriginalEngine'],row['kindCode'],row['visible'],row['enabled']),(15,True,50011,1,1))
        self.assertEqual((row['diagnosticOnly'],row['acceptanceEligible'],row['complete']),(1,0,1))
        self.assertEqual(state.queries,['pid','kind','offscreen','enabled'])
        self.assertEqual(state.calls,[15,7,3,5,5,5,5,5,8,9,11,12])
        self.assertEqual(len(b.compares),5)
        self.assertEqual(p.deadline,deadline)
        self.assertEqual(p.interop['focusedWalk']['rows'][0]['observedMask'],0)
        self.assertEqual((p.interop['focusedWalk']['failed'],p.interop['focusedWalk']['rows'][0]['failed']),(1,1))
        self.assertEqual(b.native.calls,[])
        encoded=json.dumps(row)
        for key in ('"pid"','officePid','hwnd','runtimeId','Name','Text','Title','SYNTHETIC_PRIVATE'):
            self.assertNotIn(key,encoded)

    def test_foreign_owner_stops_before_other_properties(self):
        p,b,clock,state=self.fixture();state.pid=999
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict)
        self.assertEqual((row['observedMask'],row['ownerMatchesOriginalEngine'],row['complete']),(1,False,0))
        self.assertIsNone(row['kindCode']);self.assertIsNone(row['visible']);self.assertIsNone(row['enabled'])
        self.assertEqual(state.queries,['pid'])

    def test_expired_original_budget_performs_no_optional_query(self):
        p,b,clock,state=self.fixture();state.expire=True
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict);self.assertEqual(row['observedMask'],0)
        self.assertEqual(state.queries,[]);self.assertEqual(state.calls,[15,7,3,5,5,5,5,5])

    def test_pending_original_provider_performs_no_optional_query(self):
        p,b,clock,state=self.fixture();state.pending=True
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict);self.assertEqual(row['observedMask'],0)
        self.assertEqual(state.queries,[])

    def test_profile3_diagnostic_is_not_turned_into_acceptance_or_an_observer_retry(self):
        p,b,clock,state=self.fixture();p._native_identity_diagnostic=3
        self.assert_original_failure(p,state)
        self.assertEqual(state.queries,[])
        self.assertNotIn('focusedBoundary',p.interop)

    def test_observer_com_failure_restores_primary_and_sink_context_without_reading_text(self):
        class COMError(Exception):
            hresult=-2147467259
            def __str__(self):raise AssertionError('No original exception text export')
        p,b,clock,state=self.fixture();state.pid_failure=COMError()
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict)
        self.assertEqual((row['failed'],row['complete'],row['observedMask']),(1,0,0))
        self.assertIsNone(row['ownerMatchesOriginalEngine'])
        self.assertEqual(row['lastCall']['apiCode'],8)
        self.assertEqual(state.queries,['pid'])
        self.assertIsNone(p._observed_call)
        self.assertIsNone(p._last_call_exception)
        self.assertNotIn('_diagnostic_sink',p.__dict__)

    def test_late_pid_return_never_authorizes_following_properties(self):
        p,b,clock,state=self.fixture();state.late_pid=True
        row=self.assert_original_failure(p,state)
        self.assertIsInstance(row,dict);self.assertEqual((row['failed'],row['observedMask']),(1,0))
        self.assertEqual(state.queries,['pid']);self.assertIsNone(row['kindCode'])

    def test_invalid_scalar_never_exports_raw_value_or_authorizes_more_properties(self):
        for field,raw,mask in (('pid',True,0),('pid',0,0),('kind',99999,1),
            ('kind','SYNTHETIC_PRIVATE',1),('offscreen',2,3),('enabled',None,7)):
            with self.subTest(field=field):
                p,b,clock,state=self.fixture();setattr(state,field,raw)
                row=self.assert_original_failure(p,state)
                self.assertEqual((row['failed'],row['complete'],row['observedMask']),(1,0,mask))
                self.assertNotIn('SYNTHETIC_PRIVATE',json.dumps(row))

    def test_provider_setter_and_readback_failures_do_not_claim_getter_entry(self):
        class COMError(Exception):
            hresult=-2147024809
            def __str__(self):raise AssertionError('No raw COM exception text')
        for failed_step in (1,2):
            with self.subTest(failed_step=failed_step):
                p,b,clock,state=self.fixture();original_client=p.provider_client
                class Client:
                    def __init__(self):self.__dict__.update(original_client.__dict__)
                    def __setattr__(self,name,value):
                        if state.phase and name=='ConnectionTimeout' and failed_step==1:raise COMError()
                        object.__setattr__(self,name,value)
                    def __getattribute__(self,name):
                        if state.phase and name=='ConnectionTimeout' and failed_step==2:raise COMError()
                        return object.__getattribute__(self,name)
                p.provider_client=p.uia.iuia=Client()
                row=self.assert_original_failure(p,state);call=row['lastCall']
                self.assertEqual((call['apiCode'],call['providerStep'],call['calleeEntered'],call['callCompleted']),(8,failed_step,False,False))
                self.assertEqual((row['failed'],row['observedMask']),(1,0))
                self.assertEqual(state.queries,[])

    def test_previous_sink_observed_context_exception_and_timeout_flag_are_restored(self):
        p,b,clock,state=self.fixture()
        sink={'existing':1};context={'apiCode':999};prior=RuntimeError('SYNTHETIC_PRIVATE_PRIOR')
        def prepare_context():
            p._diagnostic_sink=sink;p._observed_call=context;p._last_call_exception=prior
            p.provider_timeout_verified=False
        state.after_failure=prepare_context
        row=self.assert_original_failure(p,state)
        self.assertEqual(row['complete'],1)
        self.assertIs(p._diagnostic_sink,sink);self.assertEqual(sink,{'existing':1})
        self.assertIs(p._observed_call,context);self.assertEqual(context,{'apiCode':999})
        self.assertIs(p._last_call_exception,prior);self.assertIs(p.provider_timeout_verified,False)
        self.assertIsNone(p._focus_identity)

    def test_failed_diagnostic_storage_preserves_original_failure_and_reads_nothing(self):
        p,b,clock,state=self.fixture()
        class Sink(dict):
            def __setitem__(self,key,value):
                if key=='focusedBoundary':raise KeyboardInterrupt()
                return super().__setitem__(key,value)
        p.interop=Sink(p.interop)
        self.assert_original_failure(p,state);self.assertEqual(state.queries,[])

    def test_retained_success_path_adds_no_boundary_observation(self):
        p,b,clock,state=self.fixture(target='file')
        result,matched=p._focused_menu([{'runtimeId':[]},{'runtimeId':[]}],0,1)
        self.assertTrue(matched);self.assertEqual(len(result),1)
        self.assertNotIn('focusedBoundary',p.interop)

    def test_original_guard_input_budget_cleanup_and_identity_bodies_unchanged(self):
        raw=(BASE/'suite/tests/fixtures/focused-menu-guard-ast.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'c5ee5f6c1cd51d0bc8662798762e9897904a4e3ea06275dd456f79513364ded5')
        baseline=json.loads(raw)
        self.assertEqual(baseline['baseSourceSha256'],'a663fe7836e27d35a022066622cc40172e3d857e4df2cdc16488e20e3cda8bff')
        names=('_run','_role','_chrome','_runtime','_provider_timeout','_call','_uia_call',
            '_validate','_keyboard_recipient','_arm_source_input','_require_source_point_uses','close_provider','keyboard')
        def functions(text):
            result={}
            def visit(node,prefix=()):
                for child in ast.iter_child_nodes(node):
                    scoped=isinstance(child,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))
                    path=prefix+(child.name,) if scoped else prefix
                    if isinstance(child,ast.FunctionDef) and child.name in names:
                        result['.'.join(path)]=hashlib.sha256(ast.dump(child,include_attributes=False).encode()).hexdigest()
                    visit(child,path)
            tree=without_pre_uia_win32(without_compiled_runtime(ast.parse(text)))
            probe,=[node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='NativeMenuProbe']
            # Independently reviewed final Base source 441b2892. These are new
            # boundaries, not replacements for any of the immutable 14 hashes.
            # Snapshot/query/helper bodies must match before _run is normalized.
            reviewed_first_save={
                '_EmptyMenuQuery':'1e1fb521796003f4b0945c7a9b51314a6d968c659bd1e716a696758304748888',
                '_FirstSavePending':'a439ccb64d8f6c48125f2349dfc16a37506184091bd58f9ec0e892312825b45a',
                '_save_state_value':'7b1669c20ec89475f2a757cbc21a15a581c466d643ae12899d370ab62d1db24c',
                '_FirstSaveReadiness':'0caea97bc8ce47330b3b387733b3c32eaf80870877da46e78a1e4542ad8238c7',
                'NativeMenuProbe._find_labels':'a0d89930e8df15c5049a0a1612b4bd7621c9623306ed4c16b6803a1f25c6083e',
                'NativeMenuProbe.snapshot':'8814bae4ef03ccda0f34c07e1f57d1c977701d63d683624c5c1480aeb71f9b90',
            }
            additions=[(node.name,node)for node in tree.body
                if isinstance(node,(ast.ClassDef,ast.FunctionDef))and node.name in reviewed_first_save]
            additions.extend(('NativeMenuProbe.'+node.name,node)for node in probe.body
                if isinstance(node,ast.FunctionDef)and 'NativeMenuProbe.'+node.name in reviewed_first_save)
            self.assertEqual(len(additions),len(reviewed_first_save))
            self.assertEqual({name:hashlib.sha256(ast.dump(node,include_attributes=False).encode()).hexdigest()
                for name,node in additions},reviewed_first_save)
            sentinels=[node for node in tree.body if isinstance(node,ast.Assign)
                and any(isinstance(target,ast.Name)and target.id=='_SAVE_STATE_MISSING'for target in node.targets)]
            self.assertEqual(len(sentinels),1)
            self.assertEqual(ast.dump(sentinels[0],include_attributes=False),
                ast.dump(ast.parse('_SAVE_STATE_MISSING=object()').body[0],include_attributes=False))
            role,=[node for node in probe.body if isinstance(node,ast.FunctionDef) and node.name=='_role']
            loop,=[node for node in role.body if isinstance(node,ast.For)]
            # Admit only the reviewed diagnostic wrapper: the original assert,
            # sink exclusion, collector arguments, catch types and bare rethrow
            # must all match before restoring the original C2 statement.
            reviewed_c2=ast.parse(
                "try:assert not same_python_object or same, 'Retained native menu self comparison failed'\n"
                "except AssertionError:\n"
                "    try:\n"
                "        if getattr(self,'_diagnostic_sink',None) is None:\n"
                "            from native_menu_self_compare_observer import collect\n"
                "            self.interop['retainedSelfNativeObservation']=collect(self,element,original)\n"
                "    except BaseException:pass\n"
                "    raise").body[0]
            self.assertEqual(ast.dump(loop.body[3],include_attributes=False),
                ast.dump(reviewed_c2,include_attributes=False))
            loop.body[3]=reviewed_c2.body[0]
            # Reverse only the exact reviewed self-FALSE rejection and numeric
            # observation. The original comparison and whole _role hash stay fixed.
            reviewed_role=ast.parse(
                "same=self._same(element,original);same_python_object=element is original\n"
                "rows.append(dict(roleCode=IDENTITY_ROLES.index(role)+1,areSame=same,samePythonObject=same_python_object))\n"
                "assert not same_python_object or same, 'Retained native menu self comparison failed'").body
            self.assertEqual([ast.dump(node,include_attributes=False) for node in loop.body[:4]],
                [ast.dump(node,include_attributes=False) for node in reviewed_role])
            loop.body[:4]=ast.parse(
                "same=self._same(element,original)\n"
                "rows.append(dict(roleCode=IDENTITY_ROLES.index(role)+1,areSame=same))").body
            run,=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='_run']
            # This narrow readiness path is the only new _run boundary. Match
            # every admission/check/retry statement before undoing it; a generic
            # pending catch or a missing owner check cannot be stripped away.
            observe,=[node for node in ast.walk(run)
                if isinstance(node,ast.FunctionDef) and node.name=='observe']
            def dumped(nodes):return [ast.dump(node,include_attributes=False) for node in nodes]
            reviewed_start=ast.parse(
                "first_save=None\n"
                "if (source_admission is not None and type(probe) is NativeMenuProbe and gesture\n"
                "        and operation=='open-escape' and target=='save'\n"
                "        and len(value['pointers'])==1 and not value['keys']):\n"
                "    first_save=_FirstSaveReadiness(probe,process,value,source_admission)").body
            self.assertEqual(len(observe.body),3)
            self.assertEqual(dumped(observe.body[:2]),dumped(reviewed_start))
            wait=observe.body[2];self.assertIsInstance(wait,ast.While)
            reviewed_wait=ast.parse(
                "if first_save:first_save.check()\n"
                "measured=dict(stageCode=20,targetCode=tuple(LABELS).index(target)+1)\n"
                "value.update(menuObservation=measured,observationStage=20,observationPhase=0)\n"
                "continuity()\n"
                "measured['stageCode']=21;value['observationStage']=21\n"
                "if first_save:first_save.check()\n"
                "try:\n"
                "    row=(probe.snapshot(binding,target,_first_save=first_save) if first_save\n"
                "        else probe.snapshot(binding,target))\n"
                "except _FirstSavePending as pending:\n"
                "    assert first_save is not None\n"
                "    first_save.retry(pending);continuity();first_save.check();budget()\n"
                "    time.sleep(min(.01,max(0,deadline-clock())));budget()\n"
                "    continue\n"
                "except NativeMenuPending:\n"
                "    if source_admission is not None:raise\n"
                "    if diagnostic:raise NativeIdentityDiagnosticTerminal('Diagnostic source was not ready') from None\n"
                "    budget();time.sleep(min(.01,max(0,deadline-clock())));continue").body
            self.assertEqual(dumped(wait.body[:len(reviewed_wait)]),dumped(reviewed_wait))
            original_wait=ast.parse(
                "measured=dict(stageCode=20,targetCode=tuple(LABELS).index(target)+1)\n"
                "value.update(menuObservation=measured,observationStage=20,observationPhase=0)\n"
                "continuity()\n"
                "measured['stageCode']=21;value['observationStage']=21\n"
                "try:row=probe.snapshot(binding,target)\n"
                "except NativeMenuPending:\n"
                "    if source_admission is not None:raise\n"
                "    if diagnostic:raise NativeIdentityDiagnosticTerminal('Diagnostic source was not ready') from None\n"
                "    budget();time.sleep(min(.01,max(0,deadline-clock())));continue").body
            wait.body[:len(reviewed_wait)]=original_wait
            observe.body=[wait]
            # The other reviewed behavior change skips an unused initial Save
            # snapshot for normal open-escape; diagnostic profile 3 keeps it.
            # Reverse exactly that elif into the original else. The immutable
            # whole-body ledger must then match; no new _run hash is admitted.
            reviewed=ast.dump(ast.parse("operation!='open-escape' or diagnostic",mode='eval').body,
                include_attributes=False)
            changes=[(node,node.orelse[0]) for node in ast.walk(run)
                if isinstance(node,ast.If) and len(node.orelse)==1 and isinstance(node.orelse[0],ast.If)
                and ast.dump(node.orelse[0].test,include_attributes=False)==reviewed]
            self.assertEqual(len(changes),1)
            parent,branch=changes[0];self.assertEqual(branch.orelse,[])
            parent.orelse=branch.body
            visit(tree);return result
        self.assertEqual(len(baseline['functionAstSha256']),14)
        expected=dict(baseline['functionAstSha256'])
        # Reviewed numerical observation-only additions; the original fixture
        # remains immutable. Exact clock/order/five-second behavior is also
        # checked separately by the native-menu interop totals tests.
        expected.update({
            'NativeMenuProbe._call':'623593105c52e0ca55123a5657219db5c4f8d5185df633410061fdc529eed8bf',
            'NativeMenuProbe._provider_timeout':'59f21ee61a2f3b1db167293603a1b1bf9e2d5e06e530c7453792ba1606ea434b',
        })
        source=(BASE/'suite/e2e/owned_native_menu.py').read_text()
        self.assertEqual(expected,functions(source))
        for before,after in (
                ('assert not same_python_object or same,','assert same_python_object or same,'),
                ('assert not same_python_object or same,','assert True,'),
                ('same_python_object=element is original','same_python_object=True'),
                ('same=self._same(element,original)','same=self._same(element,element)')):
            with self.subTest(rejectedRoleMutation=before):
                self.assertEqual(source.count(before),1)
                with self.assertRaises(AssertionError):functions(source.replace(before,after,1))
        role,=[node for node in ast.walk(ast.parse(source))
            if isinstance(node,ast.FunctionDef) and node.name=='_role']
        role_source=ast.get_source_segment(source,role)
        self.assertIsInstance(role_source,str);self.assertEqual(source.count(role_source),1)
        for before,after in (
                ("if getattr(self,'_diagnostic_sink',None) is None:",
                 "if getattr(self,'_diagnostic_sink',None) is not None:"),
                ('collect(self,element,original)','collect(None,element,original)'),
                ('collect(self,element,original)','collect(self,original,original)'),
                ('collect(self,element,original)','collect(self,element,element)'),
                ('except AssertionError:','except Exception:'),
                ('except BaseException:pass','except Exception:pass'),
                ('except BaseException:pass','except BaseException:raise'),
                ('from native_menu_self_compare_observer import collect',
                 'from native_menu_self_compare_observer import collect as other'),
                ("self.interop['retainedSelfNativeObservation']", "self.interop['otherObservation']"),
                ("'Retained native menu self comparison failed'", "'Changed primary exception'"),
                ('\n                raise\n','\n                raise AssertionError()\n'),
                ('\n                raise\n','\n                return None\n')):
            with self.subTest(rejectedC2DiagnosticMutation=before):
                self.assertEqual(role_source.count(before),1)
                with self.assertRaises(AssertionError):
                    functions(source.replace(role_source,role_source.replace(before,after,1),1))
        condition="elif operation!='open-escape' or diagnostic:"
        self.assertEqual(source.count(condition),1)
        for wrong in ("elif operation!='open-escape':","elif True:"):
            with self.subTest(rejectedCondition=wrong):
                with self.assertRaises(AssertionError):functions(source.replace(condition,wrong,1))
        for before,after in (
                ('except _FirstSavePending as pending:','except NativeMenuPending as pending:'),
                ('except _FirstSavePending as pending:','except Exception as pending:'),
                ('if first_save:first_save.check()','if first_save:pass'),
                ('first_save.retry(pending);continuity();first_save.check();budget()',
                 'first_save.retry(pending);first_save.check();budget()'),
                ('first_save.retry(pending);continuity();first_save.check();budget()',
                 'first_save.retry(pending);continuity();budget()'),
                ('type(probe) is NativeMenuProbe','True'),
                ("and operation=='open-escape' and target=='save'", "and target=='save'"),
                ("and len(value['pointers'])==1 and not value['keys']", "and not value['keys']"),
                ('if source_admission is not None:raise','if source_admission is not None:pass')):
            with self.subTest(rejectedReadinessBoundaryMutation=before):
                boundary,=[node for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and node.name=='_run']
                segment=ast.get_source_segment(source,boundary);self.assertIn(before,segment)
                with self.assertRaises(AssertionError):functions(source.replace(segment,segment.replace(before,after,1),1))
        for before,after in (
                ('_SAVE_STATE_MISSING=object()','_SAVE_STATE_MISSING=None'),
                ('self.attempts>=101','self.attempts>=102'),
                ("self.attempts<101, 'First Save observation limit exceeded'",
                 "self.attempts<102, 'First Save observation limit exceeded'"),
                ('assert self.state()==self.original,','assert True,'),
                ('assert p.source_selection is p._source_bound_selection is self.selection','assert True'),
                ("assert error.labels is LABELS['save'] and error.row is probe.interop.get('menuDiscovery')",'assert True'),
                ('raise _FirstSavePending(self) from None',
                 "raise NativeMenuPending('Synthetic generic pending')"),
                ('return (kind,value)','return value'),
                ('row is not None and type(raw_count) is int and count==0','row is not None and count==0'),
                ('_first_save.enter(self,binding,target)',"_first_save.enter(self,binding,'file')"),
                ('_first_save.absent(self,query_file,empty)','_first_save.absent(self,query_file,None)'),
                ('if _first_save is not None:_first_save.found()','if _first_save is not None:pass')):
            with self.subTest(rejectedReadinessHelperMutation=before):
                self.assertIn(before,source)
                with self.assertRaises(AssertionError):functions(source.replace(before,after,1))
        # Inversion preserves every original statement, including the profile3
        # observation, budget and cleanup. It cannot erase unrelated mutations.
        mutations=(("                    discarded_observe('save')\n                    if diagnostic:",
                    "                    pass\n                    if diagnostic:"),
                   ('def budget():assert clock()<deadline,','def budget():assert clock()<=deadline,'),
                   ('probe.close_engine(handle)','True'))
        run,=[node for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and node.name=='_run']
        run_source=ast.get_source_segment(source,run)
        self.assertIsInstance(run_source,str);self.assertEqual(source.count(run_source),1)
        for before,after in mutations:
            with self.subTest(protectedStatement=before.split('(')[0].strip()):
                self.assertEqual(run_source.count(before),1)
                changed=functions(source.replace(run_source,run_source.replace(before,after,1),1))
                self.assertNotEqual(changed['_run'],expected['_run'])
                self.assertEqual({k:v for k,v in changed.items() if k!='_run'},
                    {k:v for k,v in expected.items() if k!='_run'})



if __name__=='__main__':unittest.main()
