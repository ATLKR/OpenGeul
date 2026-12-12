"""Synthetic scenario boundaries; no actual Windows UI is exercised here."""
import contextlib
import copy
import ctypes
import importlib.util
import io
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

E2E = Path(__file__).resolve().parents[1] / 'e2e'
sys.path.insert(0, str(E2E))


def load_smoke():
    path = E2E / 'native_menu_smoke.py'
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location('native_menu_scenario_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_source_cli_dispatch(test,module,helper_name,inputs):
    """CLI-only boundary double. No process/Gate/source qualification is claimed."""
    import native_menu_smoke as common
    folder=Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    paths={name:folder/name for name in ('suite',*inputs)}
    for value in paths.values():value.mkdir()
    prepared=object();pending=lambda:False
    for architecture in (None,'arm64'):
        output=folder/('default' if architecture is None else 'selected')
        argv=[part for name,path in paths.items() for part in ('--'+name,str(path))]+['--output',str(output)]
        if architecture:argv+=['--source-qualified-menu',architecture]
        order=[]
        @contextlib.contextmanager
        def cohort(suite,arch,evidence):
            test.assertEqual((suite,arch,evidence),(paths['suite'],'arm64',output));order.append('enter')
            try:yield prepared,pending
            finally:order.append('finish')
        def run(*args,**options):
            order.append('run')
            if architecture:
                test.assertIs(options['source_prepared'],prepared);test.assertIs(options['stop_if_pending'],pending)
            else:test.assertEqual(options,{})
            return 17
        with patch.object(module,'os',SimpleNamespace(name='nt')), \
                patch.object(module,helper_name,run),patch.object(common,'source_menu_cohort',cohort):
            test.assertEqual(module.main(argv),17)
        test.assertEqual(order,['run'] if architecture is None else ['enter','run','finish'])


class SourceMenuCohortCliTests(unittest.TestCase):
    """Caller wiring only: synthetic boundaries never qualify native source bytes."""
    def setUp(self):
        self.smoke=load_smoke()
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_source_cli_option_is_explicit_closed_and_default_off(self):
        parser=self.smoke.argument_parser()
        self.assertIn('source_qualified_menu',[a.dest for a in parser._actions])
        base=['--suite','suite','--fixtures','fixtures','--output','output']
        self.assertIsNone(parser.parse_args(base).source_qualified_menu)
        for arch in ('x64','arm64'):
            self.assertEqual(parser.parse_args(base+['--source-qualified-menu',arch]).source_qualified_menu,arch)
        with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            parser.parse_args(base+['--source-qualified-menu','auto'])

    def test_source_context_retains_the_real_fence_before_configure_failure(self):
        method=getattr(self.smoke,'source_menu_cohort',None)
        self.assertTrue(callable(method),'Source-only outer controller context is missing')
        from native_menu_controller_fence import _ControllerFence
        order=[]
        def pending():
            order.append('finish')
            with (self.folder/'source-menu-controller-failure.json').open() as stream:
                self.assertFalse(json.load(stream)['acceptanceEligible'])
            return None
        fence=_ControllerFence(pending,lambda *args:self.fail('No pending termination'),1,
            lambda *args:self.fail('No pending fallback'))
        def setup(retain):
            retain(fence);order.append('configure');raise ValueError('synthetic configure failure')
        with self.assertRaises(ValueError):
            with method(self.folder,'arm64',self.folder,setup=setup):self.fail('Failed setup entered cohort')
        self.assertEqual(order,['configure','finish'])

    def test_source_context_prepares_once_and_closes_before_finish(self):
        method=getattr(self.smoke,'source_menu_cohort',None)
        self.assertTrue(callable(method),'Source-only outer controller context is missing')
        from native_menu_controller_fence import _ControllerFence
        order=[];prepared=object();helper=SimpleNamespace(pending_msaa_hit=lambda:None)
        fence=_ControllerFence(lambda:order.append('finish'),lambda *a:None,1,lambda *a:None)
        def setup(retain):retain(fence);order.append('configure');return helper
        def prepare(suite,arch,*,deadline):
            self.assertEqual((suite,arch),(self.folder,'x64'));self.assertEqual(deadline,160.)
            order.append('prepare');return prepared
        with method(self.folder,'x64',self.folder,setup=setup,prepare=prepare,clock=lambda:10.) as (value,pending):
            self.assertIs(value,prepared);self.assertFalse(pending());order.append('evidence-closed')
        self.assertEqual(order,['configure','prepare','evidence-closed','finish'])

    def test_source_pending_unknown_is_closed_and_never_a_fake_admission(self):
        method=getattr(self.smoke,'source_menu_pending',None)
        self.assertTrue(callable(method),'Source cohort boundary pending check is missing')
        for value,expected in ((None,False),(SimpleNamespace(pending=False),False),
                               (SimpleNamespace(pending=True),True),(SimpleNamespace(pending=0),True)):
            self.assertIs(method(SimpleNamespace(pending_msaa_hit=lambda:value)),expected)
        def failed():raise ValueError('synthetic registry failure')
        self.assertTrue(method(SimpleNamespace(pending_msaa_hit=failed)))

    def test_source_summary_and_detached_hwp_replay_require_explicit_actual_context(self):
        import inspect
        self.assertIn('source_prepared',inspect.signature(self.smoke.run_modules).parameters)
        self.assertIn('source_admission',inspect.signature(self.smoke.require_hwp_launcher_receipt).parameters)

    def test_source_selected_cleanup_retires_the_existing_capsule_without_legacy_flags(self):
        import native_menu_msaa_hit as hit
        session=self.smoke.WindowsSession(self.folder,self.folder,self.folder,'writer')
        session.source_prepared=object()  # Cleanup dispatch only, never source authority.
        session.engine=SimpleNamespace(exited=lambda seconds:True,handle=88,close_handle=lambda handle:True)
        class Lease:
            pending=True
            def retire(self,deadline):
                self.pending=False;return dict(retired=1)
        lease=Lease();record={}
        with patch.object(hit,'pending_msaa_hit',return_value=lease):
            result=session.cleanup(record)
        self.assertFalse(lease.pending,'Selected source capsule skipped the original bounded retirement')
        self.assertTrue(result);self.assertTrue(record['nativePointCallbackRetired'])

    def test_source_cli_dispatch_does_not_relabel_the_default_diagnostic(self):
        import inspect
        self.assertIn('_run_source_qualified',inspect.getsource(self.smoke.main))
        for arch,expected in ((None,3),('arm64',4)):
            suite=self.folder/'suite';fixtures=self.folder/'fixtures';suite.mkdir(exist_ok=True);fixtures.mkdir(exist_ok=True)
            output=self.folder/('out-default' if arch is None else 'out-source')
            options=['--suite',str(suite),'--fixtures',str(fixtures),'--output',str(output)]
            if arch:options+=['--source-qualified-menu',arch]
            with patch.object(self.smoke,'os',SimpleNamespace(name='nt')), \
                    patch.object(self.smoke,'_run_point_profile',return_value=3) as legacy, \
                    patch.object(self.smoke,'_run_source_qualified',return_value=4) as selected:
                self.assertEqual(self.smoke.main(options),expected)
            self.assertEqual(selected.call_count,int(arch is not None));self.assertEqual(legacy.call_count,int(arch is None))

    def test_source_pending_terminal_keeps_case_evidence_before_outer_fence(self):
        import native_menu_msaa_hit as hit
        class PendingTerminal(BaseException):pass
        boundary=Session()
        def failed(record):raise PendingTerminal()
        boundary.open=failed
        try:
            with patch.object(hit,'pending_msaa_hit',return_value=SimpleNamespace(pending=True)):
                value=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',
                    session_factory=lambda *args:boundary,source_prepared=object())
        except PendingTerminal:self.fail('Pending terminal escaped before a partial menu case was returned')
        self.assertTrue(value['cleanupConfirmed']);self.assertFalse(value['success'])
        self.assertEqual(value['errorType'],'PendingTerminal');self.assertNotIn('sourceMenuAdmission',value)

    def test_source_actual_setup_orders_imports_install_retain_and_configure(self):
        import builtins
        import native_menu_controller_fence as fences
        order=[]
        fence=fences._ControllerFence(lambda:None,lambda *a:None,1,lambda *a:None)
        def configure(*,pending_fence):
            self.assertIs(pending_fence.__self__,fence);order.append('configure')
        helper=SimpleNamespace(pending_msaa_hit=lambda:None,configure_native_launch=configure)
        original=builtins.__import__
        def imported(name,*args,**options):
            if name in ('pywinauto','comtypes'):
                order.append(name);return SimpleNamespace()
            if name=='native_menu_msaa_hit':return helper
            return original(name,*args,**options)
        def install(pending,*,enabled):
            self.assertIs(pending,helper.pending_msaa_hit);self.assertIs(enabled,True)
            order.append('install');return fence
        def retain(value):self.assertIs(value,fence);order.append('retain')
        with patch.object(builtins,'__import__',imported),patch.object(fences,'install',install):
            self.assertIs(self.smoke._configure_source_menu(retain),helper)
        self.assertEqual(order,['pywinauto','comtypes','install','retain','configure'])

    def test_source_report_joins_real_prepared_identity_and_never_qualifies_synthetic_ui(self):
        import time
        from test_native_menu_source_selection import SourceMenuSelectionTests
        fixture=SourceMenuSelectionTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        prepared=fixture.prepared();selection=fixture.selected(prepared)
        import native_menu_source_admission as gate
        self.assertIs(type(prepared.admission),gate.SourceMenuAdmission)
        def factory(*args):
            session=Session();session.source_prepared=prepared
            session.process=SimpleNamespace(opengeul_source_menu_selection=selection)
            return session
        output=self.folder/'selected';output.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            value=self.smoke.run_modules(fixture.suite,self.folder,output,
                session_factory=factory,source_prepared=prepared)
        self.assertEqual(value['nativePointProfileVersion'],4)
        self.assertEqual(value['sourceSelectionMatchedCaseCount'],6)
        expected=json.loads(json.dumps(prepared.admission.summary(),default=dict,allow_nan=False))
        self.assertEqual(value['sourceMenuAdmission'],expected)
        for invalid in (True,expected):
            with self.assertRaises(ValueError):self.smoke.source_menu_admission_summary(invalid)
        self.assertFalse(value['actualWindowsExecuted']);self.assertFalse(value['success'])

    def test_source_no_popen_or_mixed_context_cannot_claim_v4_or_fallback_to_diagnostic(self):
        from test_native_menu_source_selection import SourceMenuSelectionTests
        fixture=SourceMenuSelectionTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        prepared=fixture.prepared()
        for index,factory in enumerate((lambda *a:(_ for _ in ()).throw(ValueError('synthetic no Popen')),
                                        lambda *a:Session())):
            output=self.folder/('unselected-'+str(index));output.mkdir()
            with contextlib.redirect_stdout(io.StringIO()):
                value=self.smoke.run_modules(fixture.suite,self.folder,output,
                    session_factory=factory,source_prepared=prepared)
            self.assertFalse(value['success']);self.assertEqual(value['nativePointProfileVersion'],0)
            self.assertNotIn('sourceMenuAdmission',value);self.assertNotIn('diagnosticProfile',value)

    def test_source_pending_before_preflight_closes_empty_cohort_without_native_launch(self):
        import native_menu_msaa_hit as hit
        @contextlib.contextmanager
        def context(*args):yield object(),lambda:True
        with patch.object(self.smoke,'source_menu_cohort',context), \
                patch.object(hit,'verify_native_thread_boundary',return_value=dict(nativeBoundaryPassed=0)) as launch, \
                patch.object(self.smoke,'run_modules',return_value=dict(success=False)) as modules:
            code=self.smoke._run_source_qualified(self.folder,self.folder,self.folder,'arm64')
        self.assertEqual(code,1);launch.assert_not_called();modules.assert_called_once()


class NativeSourceEpochObservationTests(unittest.TestCase):
    def setUp(self):
        import time
        from test_native_menu_source_selection import SourceMenuSelectionTests
        self.smoke=load_smoke()
        self.owner=SourceMenuSelectionTests();self.owner.setUp();self.addCleanup(self.owner.doCleanups)
        self.api=self.owner.implementation();self.prepared=self.owner.prepared()
        self.selection=self.owner.selected(self.prepared)
        self.deadline=time.monotonic()+5
        self.current=list(self.prepared.payload_epoch)
        index=next(i for i,row in enumerate(self.current) if row.path==str(self.owner.suite/'Office/program'))
        values=list(self.current[index].identity);values[4]+=1
        self.current[index]=self.api._FileEpoch(self.current[index].path,tuple(values))

    def boundary(self, prepared=None):
        prepared=self.prepared if prepared is None else prepared
        session=Session();session.source_prepared=prepared
        selection=self.selection if prepared is self.prepared else self.owner.selected(prepared)
        session.process=SimpleNamespace(opengeul_source_menu_selection=selection,
            args=self.owner.command,opengeul_suite_root=self.owner.suite)
        return session

    def run_boundary(self, session, *, prepared=None, module='writer'):
        return self.smoke.run_case(self.owner.suite,self.owner.output,self.owner.output,module,
            session_factory=lambda *args:session,source_prepared=self.prepared if prepared is None else prepared)

    def test_native_open_and_first_probe_record_only_the_same_sealed_epoch_exception(self):
        import time
        for stage in ('open','open-escape'):
            session=self.boundary();caught=[];built=[]
            def reject(*args):
                try:
                    self.api.selected_native_menu_probe(session.process,self.deadline,time.monotonic,
                        build=lambda selected:built.append(selected))
                except ValueError as exc:
                    caught.append(exc);raise
            if stage=='open':session.open=reject
            else:session.gesture=lambda name,record:reject()
            with self.subTest(stage=stage),patch.object(self.api,'_payload_epoch',return_value=tuple(self.current)) as payload, \
                    patch.object(self.api,'_input_epoch',side_effect=AssertionError('No later input epoch')), \
                    patch.object(self.api.gate,'_hash_file',side_effect=AssertionError('No later byte query')):
                value=self.run_boundary(session)
            self.assertEqual((len(caught),payload.call_count,len(built)),(1,1,0))
            self.assertEqual(value['stage'],stage);self.assertEqual(value['errorType'],'ValueError')
            self.assertFalse(value['success']);self.assertTrue(value['cleanupConfirmed'])
            self.assertEqual(value.get('gestures'),[])
            self.assertEqual(value.get('sourceEpochFailure'),self.api._source_epoch_failure_summary(caught[0],self.prepared))
            self.assertIsNotNone(value.get('sourceEpochFailure'))
            self.assertEqual(value['sourceEpochFailure']['schemaVersion'],2)
            self.assertEqual(value['sourceEpochFailure']['rows'][0]['prefixCode'],2)
            self.assertFalse(value['nativeMenuVerified'])
            if stage=='open':self.assertNotIn('sourceMenuAdmission',value)

    def test_native_epoch_observation_does_not_cross_exception_prepared_stage_or_case(self):
        import copy
        error=self.api._source_epoch_exception(self.prepared,1,tuple(self.current),self.deadline)
        other=self.owner.prepared()
        contexts=(('plain',ValueError(*error.args),self.prepared,self.prepared,'open'),
            ('copied',copy.copy(error),self.prepared,self.prepared,'open'),
            ('other-prepared',error,other,other,'open'),
            ('mixed-session',error,self.prepared,other,'open'),
            ('readiness',error,self.prepared,self.prepared,'require-native-menu'),
            ('screenshot',error,self.prepared,self.prepared,'capture-initial-owned-blank-chrome'))
        for label,failure,prepared,session_prepared,stage in contexts:
            session=self.boundary(session_prepared)
            def reject(*args,**kwargs):raise failure
            if stage=='open':session.open=reject
            elif stage=='require-native-menu':session.ready=reject
            else:session.screenshot=reject
            with self.subTest(context=label):
                value=self.run_boundary(session,prepared=prepared)
                self.assertNotIn('sourceEpochFailure',value)
                self.assertFalse(value['success']);self.assertTrue(value['cleanupConfirmed'])
        first=self.boundary();first.open=lambda record:(_ for _ in ()).throw(error)
        first_value=self.run_boundary(first)
        self.assertIn('sourceEpochFailure',first_value)
        second=self.boundary();second.open=lambda record:(_ for _ in ()).throw(ValueError(*error.args))
        second_value=self.run_boundary(second,module='calc')
        self.assertNotIn('sourceEpochFailure',second_value)
        self.assertFalse(second_value['success'])


def status_sample(at, started, completed, *, target=True, preview=True, menu_visible=True):
    """Synthetic numeric publisher evidence, never a Windows status RPC."""
    return dict(observedAt=at, targetMatched=target,
        state=dict(statusSequenceRaw=(1 << 56) | (started << 28) | completed,
            nativeMenuBarCount=int(menu_visible if target else not menu_visible),
            previewIndicatorCount=int(preview)),
        statusSequence=dict(version=1, started=started, completed=completed))


class Session:
    """External Windows boundary double, deliberately never native evidence."""
    actual_windows = False

    def __init__(self, *, ready=True, fail=None, cleanup=True, initial_error=None):
        self.readiness, self.fail, self.cleanup_result = ready, fail, cleanup
        self.initial_error = initial_error
        self.calls = []

    def open(self, record):
        self.calls.append('open')

    def ready(self):
        self.calls.append('ready')
        return self.readiness

    def gesture(self, name, record):
        self.calls.append(name)
        if self.fail == name:
            raise AssertionError('synthetic menu recipient rejection')
        return dict(gesture=name, success=True, kind='owned-native-menu-inspection')

    def screenshot(self, record, *, initial=False):
        self.calls.append('initial-screenshot' if initial else 'screenshot')
        if initial and self.initial_error:
            record['initialScreenshotErrorType'] = self.initial_error
            return None
        record['initialScreenshotScope' if initial else 'screenshotScope'] = 'owned-fresh-blank-form-top-240-pixels'
        return record['case'] + ('-initial-chrome.png' if initial else '-chrome.png')

    def view_roundtrip(self, record):
        self.calls.append('view-roundtrip')
        return dict(kind='native-view-roundtrip', success=True, module=record['module'])

    def hwp_launcher(self, record):
        self.calls.append('hwp-launcher')
        return dict(kind='owned-native-hwp-launcher', success=True)

    def finish(self, record):
        self.calls.append('finish')
        return True

    def cleanup(self, record):
        self.calls.append('cleanup')
        if self.cleanup_result == 'raise':
            raise RuntimeError('synthetic cleanup failure')
        return self.cleanup_result


class NativeMenuSmokeTests(unittest.TestCase):
    def setUp(self):
        self.smoke = load_smoke()
        self.assertIsNotNone(self.smoke, 'The fixed six-module native menu runner is missing')

    def run_case(self, session, module='writer'):
        return self.smoke.run_case(Path('/synthetic/suite'), Path('/synthetic/fixtures'),
            Path('/synthetic/output'), module, session_factory=lambda *args: session)

    def test_dedicated_cli_selects_diagnostic_three_without_changing_the_native_preflight_schema(self):
        from test_native_menu_point_cli import preflight
        output=Path(self.enterContext(tempfile.TemporaryDirectory()))
        boundary=preflight();events=[]
        helper=SimpleNamespace(verify_native_thread_boundary=lambda deadline:boundary)
        setup=lambda:(SimpleNamespace(finish=lambda:events.append('fence')),helper)
        def modules(suite,fixtures,folder,*,session_factory,point_preflight,identity_diagnostic):
            self.assertEqual(point_preflight['schemaVersion'],1)
            session=session_factory(suite,fixtures,folder,'writer')
            self.assertIs(session.native_point_profile,True)
            self.assertEqual(getattr(session,'native_point_profile_version',None),2)
            self.assertEqual(getattr(session,'native_identity_diagnostic',None),3)
            self.assertEqual(identity_diagnostic,3)
            events.append('modules');return dict(success=False)
        with patch.object(self.smoke,'run_modules',side_effect=modules):
            self.assertEqual(self.smoke._run_point_profile(Path('/suite'),Path('/fixtures'),output,setup=setup),1)
        self.assertEqual(events,['modules','fence'])
        default=self.smoke.WindowsSession(Path('/suite'),Path('/fixtures'),output,'writer')
        self.assertIs(default.native_point_profile,False)
        self.assertEqual(getattr(default,'native_point_profile_version',None),1)
        self.assertEqual(getattr(default,'native_identity_diagnostic',None),0)

    def test_diagnostic_case_never_promotes_a_returned_gesture_or_continues_other_scenarios(self):
        session=Session();session.native_identity_diagnostic=3
        result=self.run_case(session)
        self.assertEqual(session.calls,['open','ready','initial-screenshot','open-escape','cleanup'])
        self.assertEqual(result.get('diagnosticProfile'),3)
        self.assertEqual(result.get('diagnosticOnly'),1)
        self.assertEqual(result.get('acceptanceEligible'),0)
        for key in ('success','nativeMenuVerified','scenarioCompleted','viewPhysicalVerified','nativeHwpMenuLaunchExecuted'):
            self.assertIs(result[key],False)

    def test_actual_open_copies_only_the_explicit_profile_before_attachment(self):
        import windows_smoke
        class StopAtAttachment(Exception):pass
        for enabled,version,diagnostic in ((False,1,0),(True,1,0),(True,2,0),(True,2,3)):
            with self.subTest(enabled=enabled,version=version,diagnostic=diagnostic):
                process=SimpleNamespace()
                session=self.smoke.WindowsSession(Path('/suite'),Path('/fixtures'),Path('/output'),'writer')
                session.native_point_profile=enabled;session.native_point_profile_version=version
                session.native_identity_diagnostic=diagnostic
                with patch.object(self.smoke.os,'name','nt'), \
                        patch.dict(sys.modules,{'pywinauto':SimpleNamespace(Desktop=object)}), \
                        patch.object(windows_smoke,'new_document_command',return_value=['synthetic-launch']), \
                        patch.object(windows_smoke,'launch_suite',return_value=process), \
                        patch.object(windows_smoke,'Windows',return_value=object()), \
                        patch.object(windows_smoke,'verified_attachment',side_effect=StopAtAttachment):
                    with self.assertRaises(StopAtAttachment):session.open(dict(case='native-menu-writer'))
                self.assertEqual(getattr(process,'opengeul_native_menu_point_profile',False),enabled)
                self.assertEqual(getattr(process,'opengeul_native_menu_point_profile_version',None),version if enabled else None)
                self.assertEqual(getattr(process,'opengeul_native_menu_identity_diagnostic',0),diagnostic)

    def test_report_declares_profile_two_only_with_the_existing_preflight(self):
        from test_native_menu_point_cli import preflight
        for boundary,expected in ((None,0),(preflight(),2)):
            with self.subTest(profile=expected),tempfile.TemporaryDirectory() as folder, \
                    contextlib.redirect_stdout(io.StringIO()):
                report=self.smoke.run_modules(Path('/suite'),Path('/fixtures'),Path(folder),
                    session_factory=lambda *args:Session(),point_preflight=boundary)
                self.assertEqual(report['nativePointProfileVersion'],expected)
                self.assertIs(report['acceptanceEligible'],False)

    def test_diagnostic_report_is_separate_from_point_two_and_never_counts_scenarios_as_passed(self):
        from test_native_menu_point_cli import preflight
        def factory(*args):
            session=Session();session.native_identity_diagnostic=3;return session
        with tempfile.TemporaryDirectory() as folder,contextlib.redirect_stdout(io.StringIO()):
            report=self.smoke.run_modules(Path('/suite'),Path('/fixtures'),Path(folder),
                session_factory=factory,point_preflight=preflight(),identity_diagnostic=3)
        self.assertEqual(report['nativePointProfileVersion'],0)
        self.assertEqual((report['diagnosticProfile'],report['diagnosticOnly'],report['acceptanceEligible']),(3,1,0))
        self.assertEqual((report['completedCaseCount'],report['passedCaseCount']),(6,0))
        for row in report['tests']:
            self.assertEqual((row['diagnosticProfile'],row['diagnosticOnly'],row['acceptanceEligible']),(3,1,0))
            self.assertEqual(row['gestures'],[])
            for key in ('success','nativeMenuVerified','scenarioCompleted'):
                self.assertIs(row[key],False)

    def test_writer_requires_native_hwp_launcher_before_finish_without_certifying_synthetic_input(self):
        session=Session();record=self.run_case(session)
        self.assertIn('hwp-launcher',session.calls)
        self.assertLess(session.calls.index('hwp-launcher'),session.calls.index('finish'))
        self.assertTrue(record['hwpLauncherCompleted'])
        self.assertFalse(record['nativeHwpMenuLaunchExecuted'])
        session=Session();session.hwp_launcher=lambda record:dict(kind='owned-native-hwp-launcher',success=False)
        record=self.run_case(session)
        self.assertFalse(record['success']);self.assertNotIn('finish',session.calls)
        self.assertEqual(record['stage'],'native-hwp-launcher')

    def test_actual_adapter_rejects_hwp_success_flags_without_shared_receipt_proof(self):
        boundary=Session();session=self.smoke.WindowsSession(Path('/synthetic/suite'),
            Path('/synthetic/fixtures'),Path('/synthetic/output'),'writer')
        for name in ('open','ready','gesture','screenshot','view_roundtrip','hwp_launcher','finish','cleanup'):
            setattr(session,name,getattr(boundary,name))
        record=self.smoke.run_case(session.suite,session.fixtures,session.output,'writer',session_factory=lambda *args:session)
        self.assertFalse(record['success']);self.assertEqual(record['errorType'],'ValueError')
        self.assertEqual(record['stage'],'native-hwp-launcher');self.assertNotIn('finish',boundary.calls)

    def hwp_session(self, *, damage=None, pending=False, exit_code=0):
        import lifecycle_smoke as lifecycle
        folder=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        executable=folder/'HWP/OpenGeul.exe';executable.parent.mkdir();executable.write_bytes(b'synthetic')
        session=self.smoke.WindowsSession(folder,folder,folder,'writer')
        session.hwnd,session.parent,session.child,session.office_pid,session.home_hwnd=11,55,56,88,99
        session.process=SimpleNamespace(pid=77,_handle=10,poll=lambda:None)
        state=SimpleNamespace(live=True,launched=False);calls=[]
        session.engine=SimpleNamespace(handle=30,exited=lambda seconds:False,close_handle=lambda handle:calls.append(('engine-release',handle)) or True)
        class Function:
            def __init__(self,call):self.call=call
            def __call__(self,*args):return self.call(*args)
        def image(handle,flags,buffer,size):
            text=str(folder/'OpenGeul.Office.exe' if handle==10 else executable)
            buffer.value=text;ctypes.cast(size,ctypes.POINTER(lifecycle.wintypes.DWORD)).contents.value=len(text)
            return 1
        def times(handle,created,*unused):
            value=ctypes.cast(created,ctypes.POINTER(lifecycle.wintypes.FILETIME)).contents
            value.dwLowDateTime=(101 if damage=='shell-generation' and state.launched else 100) if handle==10 else 300
            value.dwHighDateTime=0
            if handle==20 and not state.live:
                exited=ctypes.cast(unused[0],ctypes.POINTER(lifecycle.wintypes.FILETIME)).contents
                exited.dwLowDateTime=301;exited.dwHighDateTime=0
            return 1
        def code(handle,value):
            ctypes.cast(value,ctypes.POINTER(lifecycle.wintypes.DWORD)).contents.value=259 if handle==10 else exit_code
            return 1
        def open_process(access,inherit,pid):
            self.assertEqual((access,inherit,pid),(0x100000|0x1000,False,123));calls.append(('bind',pid));return 20
        kernel=SimpleNamespace(GetProcessId=Function(lambda handle:77 if handle==10 else 123),
            QueryFullProcessImageNameW=Function(image),GetProcessTimes=Function(times),GetExitCodeProcess=Function(code),
            WaitForSingleObject=Function(lambda handle,timeout:258 if handle==10 or state.live else 0),
            OpenProcess=Function(open_process),CloseHandle=Function(lambda handle:calls.append(('handle-release',handle)) or 1))
        self.enterContext(patch.object(lifecycle,'hwp_kernel',return_value=kernel))
        def census(pid,path,*,shell_creation,evidence):
            self.assertEqual((pid,path,shell_creation),(77,executable,100))
            matched=state.launched or damage=='existing'
            created=150 if damage=='stale' else 300
            match=dict(pid=123,parentPid=77,executable=str(executable),creationFileTime=created) if matched else None
            if damage=='foreign' and matched:match['parentPid']=90
            clock=400 if matched else 200
            def stamp(value):return dict(low=value,high=0,fileTime=value)
            candidate=dict(pid=123,parentPid=match['parentPid'],snapshotExeName='OpenGeul.exe',parentMatches=True,nameMatches=True,
                queryAttempted=True,handleOpened=True,handleClosed=True,matched=True,nativeImage=str(executable),nativeImageLength=len(str(executable)),
                image=str(executable),nativeCreation=stamp(created),creationFileTime=created,imageMatches=True,generationWithinSnapshot=True) if matched else None
            candidates=[candidate] if matched else []
            if damage=='unrelated':
                candidates.insert(0,dict(pid=999,parentPid=90,snapshotExeName='OpenGeul.exe',parentMatches=False,nameMatches=True,
                    queryAttempted=False,handleOpened=False,handleClosed=False,matched=False))
            evidence.update(schemaVersion=1,kind='native-hwp-child-census',clockApi='GetSystemTimePreciseAsFileTime',shellPid=77,
                shellCreationFileTime=100,expectedExecutable=str(executable),snapshotClock=stamp(clock),snapshotStartedFileTime=clock,
                snapshotHandleCreated=True,snapshotClosed=True,enumerationComplete=True,candidates=candidates,match=match,success=True)
            return match
        self.enterContext(patch.object(lifecycle,'_hwp_child_process',side_effect=census))
        from test_owned_native_menu import OwnedNativeMenuTests, Probe, Clock
        menu=OwnedNativeMenuTests().feature();clock=Clock();probe=Probe(folder,clock)
        probe.shell['handleValue']=10
        session.process.opengeul_suite_root=folder
        session.process.opengeul_evidence_output=folder
        session.process.opengeul_evidence_case='native-menu-writer'
        session.process.args=[str(folder/'OpenGeul.Office.exe')]
        menu_api=SimpleNamespace(attachment=lambda document:(55,56,88),user=SimpleNamespace(GetPropW=lambda hwnd,name:1))
        def command(name,record):
            self.assertEqual(name,'new-hwp');calls.append(('menu',name))
            result=menu.click_native_menu_action(menu_api,session.process,11,record,name,probe=probe,clock=clock)
            state.launched=True;return result
        session._native_command=command;session._owned_blank=lambda:calls.append(('writer-live',))
        session._home_ready=lambda **options:True
        def close(hwnd,pid):
            self.assertEqual((hwnd,pid),(500,123));calls.append(('close',hwnd,pid))
            if not pending:state.live=False
        session.api=SimpleNamespace(windows=lambda pid:[500] if state.live else [],class_name=lambda hwnd:'Tauri Window',pid=lambda hwnd:123,
            attachment=lambda document:(55,56,88),
            request_close=close,require_foreground=lambda hwnd:None,
            user=SimpleNamespace(IsWindow=lambda hwnd:state.live,IsWindowVisible=lambda hwnd:True,IsWindowEnabled=lambda hwnd:True,GetAncestor=lambda hwnd,flags:hwnd))
        browser=SimpleNamespace(handle=501,class_name=lambda:'Chrome_RenderWidgetHostHWND')
        session.desktop=lambda **options:SimpleNamespace(window=lambda **options:SimpleNamespace(wrapper_object=lambda:SimpleNamespace(descendants=lambda:[browser])))
        def wait(function,seconds=0):
            value=function()
            if not value:raise AssertionError('Synthetic bounded observation incomplete')
            return value
        session.native=SimpleNamespace(wait_for=wait,activate_owned_suite=lambda *args:calls.append(('activate-writer',)),
            stop_owned_test_process=lambda *args:calls.append(('forbidden-tree-cleanup',)))
        return session,calls,state

    def test_native_hwp_launcher_uses_real_retained_binding_exit_and_releases_only_its_handle(self):
        for damage in (None,'unrelated'):
            with self.subTest(damage=damage):
                session,calls,_=self.hwp_session(damage=damage)
                self.assertTrue(callable(getattr(session,'hwp_launcher',None)))
                record=dict(module='writer',case='native-menu-writer',shellPid=77,windowHwnd=11,parentHwnd=55,childHwnd=56,
                    officePid=88,officeCreationTime=200,originalHomeHwnd=99,
                    nativeArchiveGeneration=dict(pid=88,creationTime=200,image=str(session.suite/'Office/program/soffice.bin')),
                    windowActivations=[dict(suiteHwnd=11,originalProcess=dict(pid=77,handleValue=10,creationTime=100,
                        image=str(session.suite/'OpenGeul.Office.exe'),waitResult=258))])
                result=session.hwp_launcher(record)
                self.assertIs(self.smoke.require_hwp_launcher_receipt(result,record,session.suite),result)
                self.assertTrue(result['success']);self.assertEqual(result['kind'],'owned-native-hwp-launcher')
                self.assertEqual(result['exit']['exitCode'],0)
                self.assertEqual(result['liveBinding']['handleValue'],result['exit']['handleValue'])
                self.assertTrue(result['handleReleased']);self.assertFalse(session.hwp_unretired)
                self.assertEqual([row for row in calls if row[0] in ('menu','bind','close','handle-release')],
                    [('menu','new-hwp'),('bind',123),('close',500,123),('handle-release',20)])

    def test_hwp_existing_foreign_or_stale_generation_never_closes_a_process(self):
        for damage in ('existing','foreign','stale','shell-generation'):
            with self.subTest(damage=damage):
                session,calls,_=self.hwp_session(damage=damage)
                self.assertTrue(callable(getattr(session,'hwp_launcher',None)))
                with self.assertRaises(AssertionError):session.hwp_launcher({})
                self.assertFalse(any(row[0] in ('bind','close','handle-release') for row in calls))
                if damage=='existing':self.assertFalse(any(row[0]=='menu' for row in calls))

    def test_hwp_nonzero_exit_preserves_failure_and_releases_the_same_handle(self):
        session,calls,_=self.hwp_session(exit_code=7);record={}
        self.assertTrue(callable(getattr(session,'hwp_launcher',None)))
        with self.assertRaises(AssertionError):session.hwp_launcher(record)
        self.assertEqual(record['nativeHwpLauncher']['exit']['exitCode'],7)
        self.assertFalse(record['nativeHwpLauncher']['success']);self.assertIn(('handle-release',20),calls)

    def test_hwp_pending_normal_close_suppresses_shell_tree_cleanup_and_fails_the_gate(self):
        session,calls,_=self.hwp_session(pending=True);record={}
        self.assertTrue(callable(getattr(session,'hwp_launcher',None)))
        with self.assertRaises(AssertionError):session.hwp_launcher(record)
        self.assertTrue(session.hwp_unretired);self.assertIn(('handle-release',20),calls)
        self.assertFalse(session.cleanup(record));self.assertTrue(record['shellCleanupSuppressedForHwp'])
        self.assertFalse(any(row[0]=='forbidden-tree-cleanup' for row in calls))

    def test_fixed_six_modules_and_four_distinct_gestures_include_repeat_open(self):
        self.assertEqual(self.smoke.MODULES,
            ('writer', 'calc', 'impress', 'draw', 'math', 'base'))
        for module in self.smoke.MODULES:
            with self.subTest(module=module):
                session = Session()
                record = self.run_case(session, module)
                view = ['view-roundtrip'] if module in ('writer', 'calc') else []
                self.assertEqual(session.calls, ['open', 'ready', 'initial-screenshot', 'open-escape',
                    'open-outside', 'keyboard-escape', 'open-escape',
                    *view, 'screenshot', *(['hwp-launcher'] if module=='writer' else []), 'finish', 'cleanup'])
                self.assertTrue(record['success'])
                self.assertTrue(record['scenarioCompleted'])
                self.assertFalse(record['actualWindowsExecuted'])
                self.assertFalse(record['nativeMenuVerified'])
                self.assertIs(record.get('viewRoundtripCompleted'), module in ('writer', 'calc'))
                self.assertIs(record.get('viewPhysicalVerified'), False)
                self.assertEqual([r['gesture'] for r in record['gestures']],
                    list(self.smoke.GESTURES))

    def test_missing_or_malformed_readiness_never_sends_menu_input(self):
        for ready in (False, None, 1, 'ready'):
            with self.subTest(ready=ready):
                session = Session(ready=ready)
                record = self.run_case(session)
                self.assertFalse(record['success'])
                self.assertEqual(record['errorType'], 'AssertionError')
                self.assertEqual(session.calls, ['open', 'ready', 'cleanup'])

    def test_initial_chrome_precedes_a_first_gesture_failure_without_qualifying_success(self):
        for error in (None, 'OSError'):
            with self.subTest(initialError=error):
                session = Session(fail='open-escape', initial_error=error)
                record = self.run_case(session)
                self.assertEqual(session.calls, ['open', 'ready', 'initial-screenshot', 'open-escape', 'cleanup'])
                self.assertEqual(record['errorType'], 'AssertionError')
                self.assertFalse(record['success']); self.assertFalse(record['scenarioCompleted'])
                self.assertFalse(record['nativeMenuVerified']); self.assertFalse(record['viewPhysicalVerified'])
                self.assertEqual(record['gestures'], [])
                self.assertNotIn('screenshot', record)
                if error:
                    self.assertEqual(record['initialScreenshotErrorType'], 'OSError')
                    self.assertNotIn('initialScreenshot', record)
                else:
                    self.assertEqual(record['initialScreenshot'], 'native-menu-writer-initial-chrome.png')
                    self.assertEqual(record['initialScreenshotScope'], 'owned-fresh-blank-form-top-240-pixels')

    def capture_session(self, height=600, *, capture_error=False, lose_owner=False):
        from PIL import Image
        from test_windows_attachment import native as windows, User32
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        session = self.smoke.WindowsSession(folder, folder, folder, 'writer')
        session.hwnd, session.parent, session.child, session.office_pid = 11, 55, 56, 88
        session.process = SimpleNamespace(pid=77, poll=lambda: None)
        witnesses, captures = [], []
        session.engine = SimpleNamespace(exited=lambda seconds: witnesses.append(seconds) or False)
        session.api = object.__new__(windows.Windows); session.api.user = User32()
        session.api.user.GetForegroundWindow = lambda: 11
        def capture():
            captures.append(11)
            self.assertEqual(session.api.user.counts[('GetPropW', 11, 'OpenGeul.Office.ParentHwnd')], len(captures)*2-1)
            if lose_owner: session.api.user.pids[55] = 99
            if capture_error: raise OSError('Synthetic private capture detail must not be retained')
            return Image.new('RGB', (640, height), 'white')
        def desktop(*, backend):
            self.assertEqual(backend, 'win32')
            def window(*, handle):
                self.assertEqual(handle, 11)
                return SimpleNamespace(wrapper_object=lambda: SimpleNamespace(capture_as_image=capture))
            return SimpleNamespace(window=window)
        session.desktop = desktop
        return session, captures, witnesses

    def capture(self, session, record, *, initial):
        try: return session.screenshot(record, initial=initial)
        except TypeError:
            self.fail('The real Windows screenshot adapter must support a distinct initial capture')

    def test_actual_initial_and_final_chrome_are_guarded_cropped_and_never_overwritten(self):
        from PIL import Image
        for height in (120, 600):
            with self.subTest(height=height):
                session, captures, witnesses = self.capture_session(height)
                record = dict(case='native-menu-writer')
                initial = self.capture(session, record, initial=True)
                final = self.capture(session, record, initial=False)
                self.assertEqual(initial, 'native-menu-writer-initial-chrome.png')
                self.assertEqual(final, 'native-menu-writer-chrome.png')
                self.assertEqual(captures, [11,11]); self.assertEqual(witnesses, [0,0,0,0])
                for name in (initial, final):
                    with Image.open(session.output/name) as image:
                        self.assertEqual(image.size, (640, min(height,240)))
                before = {name:(session.output/name).read_bytes() for name in (initial,final)}
                duplicate = dict(case='native-menu-writer')
                self.assertIsNone(self.capture(session, duplicate, initial=True))
                self.assertEqual(duplicate, dict(case='native-menu-writer', initialScreenshotErrorType='FileExistsError'))
                with self.assertRaises(FileExistsError): self.capture(session, record, initial=False)
                self.assertEqual({name:(session.output/name).read_bytes() for name in (initial,final)}, before)

    def test_actual_capture_failure_is_content_free_and_keeps_both_owner_checks(self):
        session, captures, witnesses = self.capture_session(capture_error=True)
        record = dict(case='native-menu-writer')
        self.assertIsNone(self.capture(session, record, initial=True))
        self.assertEqual(record, dict(case='native-menu-writer', initialScreenshotErrorType='OSError'))
        self.assertEqual(captures,[11]); self.assertEqual(witnesses,[0,0])
        self.assertEqual(list(session.output.iterdir()), [])

    def test_foreign_owner_is_fatal_before_or_after_capture_without_retaining_an_image(self):
        for after in (False,True):
            with self.subTest(afterCapture=after):
                session, captures, witnesses = self.capture_session(lose_owner=after)
                if not after: session.api.user.pids[55] = 99
                record = dict(case='native-menu-writer')
                with self.assertRaises(AssertionError): self.capture(session, record, initial=True)
                self.assertEqual(captures, [11] if after else [])
                self.assertEqual(record, dict(case='native-menu-writer'))
                self.assertEqual(list(session.output.iterdir()), [])

    def opening_focus_session(self):
        from test_windows_attachment import native as windows, User32
        class FocusUser(User32):
            def __init__(self):
                super().__init__();self.focus=11;self.on_query=None
            def GetForegroundWindow(self):return 11
            def GetGUIThreadInfo(self,thread,pointer):
                self.call('GetGUIThreadInfo',thread)
                if self.on_query:self.on_query()
                value=pointer._obj;value.hwndActive=11;value.hwndFocus=self.focus
                value.hwndCapture=value.hwndMenuOwner=value.flags=0
                return 1
        session=self.smoke.WindowsSession(Path('/suite'),Path('/fixtures'),Path('/output'),'writer')
        session.hwnd,session.parent,session.child,session.office_pid=11,55,56,88
        session.native=windows;session.api=object.__new__(windows.Windows);session.api.user=FocusUser()
        session.process=SimpleNamespace(pid=77,_handle=8,poll=lambda:None)
        session.engine=SimpleNamespace(handle=9,creation_time=200,exited=lambda seconds:False)
        record=dict(nativeArchiveGeneration=dict(pid=88,creationTime=200,image='/suite/Office/program/soffice.bin'))
        return session,record

    def test_opening_focus_observation_uses_actual_windows_api_and_records_only_numbers(self):
        session,record=self.opening_focus_session();user=session.api.user
        user.properties[11,'OpenGeul.Office.NativeMenuReady']=0
        observer=getattr(session,'_observe_open_focus',None)
        self.assertTrue(callable(observer),'Initial host focus needs an actual read-only adapter')
        observer(record,1)
        user.properties[11,'OpenGeul.Office.NativeMenuReady']=1
        observer(record,2);observer(record,3)
        rows=record['openingFocusObservations']
        self.assertEqual([row['phaseCode'] for row in rows],[1,2,3])
        self.assertEqual([row['nativeReadyHint'] for row in rows],[0,1,1])
        self.assertEqual([row['attachReadyObserved'] for row in rows],[0,1,1])
        for row in rows:
            self.assertEqual((row['hostGui']['focusHwnd'],row['engineGui']['focusHwnd']),(11,11))
            self.assertEqual(row['foreground'],dict(hwnd=11,pid=77,rootHwnd=11))
            def numeric(value):
                if type(value) is dict:
                    for child in value.values():numeric(child)
                else:self.assertIs(type(value),int)
            numeric(row)
        self.assertEqual([call for call in user.calls if call[0]=='GetGUIThreadInfo'],
            [('GetGUIThreadInfo',7),('GetGUIThreadInfo',9)]*3)
        self.assertNotIn('GetWindowTextW',{call[0] for call in user.calls})
        with self.assertRaises(AssertionError):observer(record,3)
        self.assertEqual(len(rows),3)

    def test_opening_focus_observation_rejects_owner_or_retained_handle_change_before_retention(self):
        for change in ('before-parent','after-parent','engine-handle','shell-handle','engine-generation'):
            with self.subTest(change=change):
                session,record=self.opening_focus_session();user=session.api.user
                observer=getattr(session,'_observe_open_focus',None)
                self.assertTrue(callable(observer),'Initial ownership must be checked by the actual adapter')
                if change=='before-parent':user.pids[55]=99
                elif change=='after-parent':user.on_query=lambda:user.pids.update({55:99})
                elif change=='engine-handle':user.on_query=lambda:setattr(session.engine,'handle',10)
                elif change=='shell-handle':user.on_query=lambda:setattr(session.process,'_handle',10)
                else:session.engine.creation_time=201
                with self.assertRaises(AssertionError):observer(record,1)
                self.assertNotIn('openingFocusObservations',record)
                if change in ('before-parent','engine-generation'):
                    self.assertFalse(any(call[0]=='GetGUIThreadInfo' for call in user.calls))

    def test_actual_open_samples_focus_before_and_after_maximize_and_existing_activation(self):
        import startup_smoke
        import windows_smoke
        import owned_native_menu
        session,record=self.opening_focus_session();events=[];user=session.api.user
        record['case']='native-menu-writer';api=session.api;process=session.process;engine=session.engine
        observer=getattr(session,'_observe_open_focus',None)
        self.assertTrue(callable(observer),'The real open path must emit the three numeric phases')
        def sample(value,phase):events.append(('observe',phase));return observer(value,phase)
        session._observe_open_focus=sample
        def maximize():events.append('maximize')
        def desktop(*,backend):
            self.assertEqual(backend,'win32')
            return SimpleNamespace(window=lambda *,handle:SimpleNamespace(wrapper_object=lambda:SimpleNamespace(maximize=maximize)))
        def activate(*args):events.append('activate')
        def await_ready(value,deadline):
            self.assertIs(value,record)
            self.assertEqual(deadline,160.)
            self.assertEqual((session.hwnd,session.parent,session.child,session.office_pid),(11,55,56,88))
            self.assertEqual([row['phaseCode'] for row in record['openingFocusObservations']],[1,2,3])
            events.append(('await-ready',deadline))
        with patch.object(self.smoke.time,'monotonic',return_value=10.), \
             patch.object(session,'_await_native_menu_ready',side_effect=await_ready), \
             patch.object(self.smoke.os,'name','nt'), \
             patch.dict(sys.modules,{'pywinauto':SimpleNamespace(Desktop=desktop)}), \
             patch.object(windows_smoke,'launch_suite',return_value=process), \
             patch.object(windows_smoke,'new_document_command',return_value=['synthetic-launch']), \
             patch.object(windows_smoke,'Windows',return_value=api), \
             patch.object(windows_smoke,'verified_attachment',return_value=(11,55,56,88)), \
             patch.object(windows_smoke,'capture_native_archive_generation',return_value=record['nativeArchiveGeneration']), \
             patch.object(startup_smoke,'EngineProcessWitness',return_value=engine), \
             patch.object(windows_smoke,'activate_owned_suite',side_effect=activate), \
             patch.object(api,'home',return_value=22), \
             patch.object(session,'_home_ready',return_value=True):
            session.open(record)
        self.assertEqual(events,[('observe',1),'maximize',('observe',2),'activate',('observe',3),('await-ready',160.)])
        self.assertEqual(len(record['openingFocusObservations']),3)
        self.assertFalse(record.get('nativeMenuVerified',False))

    def test_failed_gesture_is_not_retried_and_later_input_is_not_sent(self):
        session = Session(fail='open-outside')
        record = self.run_case(session)
        self.assertFalse(record['success'])
        self.assertEqual(session.calls,
            ['open', 'ready', 'initial-screenshot', 'open-escape', 'open-outside', 'cleanup'])
        self.assertEqual(len(record['gestures']), 1)
        self.assertEqual(record['errorType'], 'AssertionError')

    def test_cleanup_failure_cannot_turn_a_completed_scenario_into_success(self):
        for outcome in (False, 'raise'):
            with self.subTest(outcome=outcome):
                record = self.run_case(Session(cleanup=outcome))
                self.assertTrue(record['scenarioCompleted'])
                self.assertFalse(record['success'])
                self.assertFalse(record['cleanupConfirmed'])
                self.assertFalse(record['nativeMenuVerified'])

    def test_primary_gesture_failure_survives_cleanup_failure(self):
        record = self.run_case(Session(fail='open-escape', cleanup='raise'))
        self.assertEqual(record['errorType'], 'AssertionError')
        self.assertEqual(record['cleanupErrorType'], 'RuntimeError')

    def test_unknown_module_is_rejected_before_constructing_a_session(self):
        calls = []
        with self.assertRaises(ValueError):
            self.smoke.run_case(Path('/suite'), Path('/fixtures'), Path('/output'),
                'unknown', session_factory=lambda *args: calls.append(args))
        self.assertEqual(calls, [])

    def test_synthetic_six_case_success_never_claims_actual_ui_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.redirect_stdout(io.StringIO()):
                report = self.smoke.run_modules(Path('/suite'), Path('/fixtures'), Path(folder),
                    session_factory=lambda *args: Session())
            self.assertTrue(report['scenarioSuccess'])
            self.assertFalse(report['success'])
            self.assertFalse(report['actualWindowsExecuted'])
            self.assertFalse(report['nativeMenuVerified'])
            self.assertIs(report.get('viewPhysicalVerified'), False)
            self.assertEqual(report.get('viewPhysicalExpectedCaseCount'), 2)
            self.assertEqual(report.get('viewPhysicalVerifiedCaseCount'), 0)
            self.assertFalse(report['acceptanceEligible'])
            self.assertIs(report.get('nativeHwpMenuLaunchExecuted'), False)
            self.assertIs(report.get('disabledCommandsPhysicalVerified'), False)
            self.assertEqual(report['expectedCaseCount'], 6)
            self.assertEqual(report['completedCaseCount'], 6)
            self.assertIn('save-as-cancel', report['externalAcceptanceGates'])
            from native_uia_sdk_preparation import closed_cached_packet
            self.assertEqual(report['hostSdkPreparation'],closed_cached_packet())
            self.assertEqual(report['hostSdkPreparation']['authority'],0)
            with (Path(folder)/'results.json').open()as stream:
                self.assertEqual(json.load(stream)['hostSdkPreparation'],report['hostSdkPreparation'])

    def test_unconfirmed_cleanup_stops_cohort_before_another_engine_is_launched(self):
        calls = []
        def factory(*args):
            calls.append(args[-1])
            return Session(cleanup=False)
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.redirect_stdout(io.StringIO()):
                report = self.smoke.run_modules(Path('/suite'), Path('/fixtures'), Path(folder),
                    session_factory=factory)
        self.assertEqual(calls, ['writer'])
        self.assertFalse(report['success'])
        self.assertEqual(report['missingModules'], ['calc', 'impress', 'draw', 'math', 'base'])

    def test_synthetic_session_cannot_claim_physical_views_by_claiming_windows(self):
        class Impostor(Session):
            actual_windows = True
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(self.smoke, 'os', SimpleNamespace(name='nt')), \
                contextlib.redirect_stdout(io.StringIO()):
            report = self.smoke.run_modules(Path('/suite'), Path('/fixtures'), Path(folder),
                session_factory=lambda *args: Impostor())
        self.assertTrue(report['scenarioSuccess'])
        self.assertFalse(report['success'])
        self.assertIs(report['viewPhysicalVerified'], False)
        self.assertEqual(report['viewPhysicalVerifiedCaseCount'], 0)
        self.assertTrue(all(row['viewPhysicalVerified'] is False for row in report['tests']))

    def test_failed_roundtrip_returns_to_cleanup_without_screenshot_or_finish_input(self):
        session = Session()
        def fail(record):
            session.calls.append('view-roundtrip')
            raise AssertionError('synthetic failed first view observation')
        session.view_roundtrip = fail
        record = self.run_case(session, 'calc')
        self.assertFalse(record['success'])
        self.assertIs(record['viewRoundtripCompleted'], False)
        self.assertIs(record['viewPhysicalVerified'], False)
        self.assertEqual(session.calls, ['open', 'ready', 'initial-screenshot', 'open-escape', 'open-outside',
            'keyboard-escape', 'open-escape', 'view-roundtrip', 'cleanup'])

    def test_cli_cannot_select_a_subset_and_relabel_it_as_the_complete_matrix(self):
        parser = self.smoke.argument_parser()
        args = parser.parse_args(['--suite', '/suite', '--fixtures', '/fixtures', '--output', '/output'])
        self.assertEqual(args.suite, Path('/suite'))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(['--suite', '/suite', '--fixtures', '/fixtures',
                '--output', '/output', '--modules', 'writer'])

    def test_native_unready_is_one_passive_check_without_a_wait_or_fallback(self):
        session = self.smoke.WindowsSession(Path('/suite'), Path('/fixtures'), Path('/output'), 'writer')
        calls, waits = [], []
        session.api = session.process = object()
        session.hwnd = 11
        session.menu = SimpleNamespace(native_menu_active=lambda *args: calls.append(args) or False)
        session.native = SimpleNamespace(wait_for=lambda check, seconds: waits.append(seconds) or check())
        self.assertIs(session.ready(), False)
        self.assertEqual(len(calls), 1)
        self.assertEqual(waits, [])

    def test_engine_handle_release_result_is_required_for_cleanup_confirmation(self):
        import windows_smoke
        for released in (True, False):
            with self.subTest(released=released):
                session = self.smoke.WindowsSession(Path('/suite'), Path('/fixtures'), Path('/output'), 'writer')
                calls = []
                session.process = SimpleNamespace(pid=77,poll=lambda: 0)
                session.native = windows_smoke
                session.engine = SimpleNamespace(handle=123, exited=lambda seconds: True,
                    close_handle=lambda handle: calls.append(handle) or released, close=lambda: None)
                record = {}
                self.assertIs(session.cleanup(record), released)
                self.assertEqual(calls, [123])
                self.assertIs(record['engineHandleReleased'], released)
                self.assertIs(record['nativePointCallbackRetired'], True)
                self.assertEqual(session.engine.handle, None if released else 123)

    def test_launched_process_without_retained_engine_witness_cannot_confirm_cleanup(self):
        import windows_smoke
        session = self.smoke.WindowsSession(Path('/suite'), Path('/fixtures'), Path('/output'), 'writer')
        session.process = SimpleNamespace(pid=77,poll=lambda: 0)
        session.native = windows_smoke
        self.assertIs(session.cleanup({}), False)

    def retained_cleanup_boundary(self, mode='confirmed', *, exit_code=7, mutate=None):
        import windows_smoke
        clock=SimpleNamespace(now=10.);calls=[]
        class Process:
            pid=77;_handle=456;returncode=exit_code if mode=='already-exited' else None
            def poll(process):
                if mode=='timeout-then-exit' and clock.now>=17.:process.returncode=exit_code
                if mode=='immediate-zero' and calls:process.returncode=0
                return process.returncode
            def wait(process,*,timeout):
                self.assertEqual(process._handle,456);self.assertTrue(0<timeout<=5)
                calls.append(('shell-wait',timeout))
                if mode=='timeout-then-exit':
                    clock.now=17.;raise windows_smoke.subprocess.TimeoutExpired('owned shell',timeout)
                clock.now=17.1 if mode=='late' else 16.
                process.returncode=exit_code;return exit_code
        process=Process();session=self.smoke.WindowsSession(Path('/suite'),Path('/fixtures'),Path('/output'),'writer')
        session.process=process
        session.engine=SimpleNamespace(handle=909,exited=lambda seconds:(calls.append(('engine-wait',seconds)) or True),
            close_handle=lambda handle:(calls.append(('release',handle)) or True))
        def stop(original,record):
            self.assertIs(original,process);windows_smoke.stop_owned_test_process(original,record)
            if mutate:mutate(record)
        session.native=SimpleNamespace(stop_owned_test_process=stop)
        def command(argv,**options):
            self.assertEqual(argv,['taskkill.exe','/PID','77','/T','/F']);self.assertEqual(options['timeout'],15)
            calls.append(('command',128));clock.now=12.
            raise windows_smoke.subprocess.CalledProcessError(128,argv)
        record=dict(success=False,errorType='COMError',error='original UIA failure')
        with patch.object(windows_smoke.time,'monotonic',side_effect=lambda:clock.now), \
                patch.object(windows_smoke.subprocess,'run',side_effect=command):
            confirmed=session.cleanup(record)
        return confirmed,record,calls

    def test_cleanup_consumer_keeps_timeout_or_late_wait_unconfirmed_after_a_later_poll_exit(self):
        for mode in ('timeout-then-exit','late'):
            with self.subTest(mode=mode):
                confirmed,record,calls=self.retained_cleanup_boundary(mode)
                self.assertFalse(confirmed,'A later cached exit cannot replace an unconfirmed bounded wait')
                self.assertEqual(record['shellExitCode'],7)
                self.assertEqual(record['testProcessCleanup']['disposition'],'stop-unconfirmed')
                self.assertFalse(record['shellCleanupConfirmed'])
                self.assertFalse(record['success']);self.assertEqual(record['errorType'],'COMError')
                self.assertEqual(sum(row[0]=='command' for row in calls),1)
                self.assertTrue(record['engineHandleReleased'])

    def test_cleanup_consumer_requires_the_original_shell_receipt_and_bounded_wait_proof(self):
        mutations=[lambda r:r.pop('testProcessCleanup')]
        for key,value in (('shellPid',78),('shellExitCode',0),('forceRequested',None),
                          ('disposition','stop-unconfirmed'),('exitWaitStageCode',1),
                          ('exitWaitDeadline',18.),('exitWaitReturnedAt',18.),
                          ('commandExitCode',5),('gracefulShutdownVerified',True),
                          ('commandBudgetSeconds',15.),('exitWaitBudgetSeconds',5.)):
            mutations.append(lambda r,key=key,value=value:r['testProcessCleanup'].__setitem__(key,value))
        for index,mutate in enumerate(mutations):
            with self.subTest(index=index):
                confirmed,record,_=self.retained_cleanup_boundary(mutate=mutate)
                self.assertFalse(confirmed,'Unbound or incomplete shell cleanup evidence must fail closed')
                self.assertEqual(record['shellExitCode'],7);self.assertFalse(record['success'])

    def test_cleanup_consumer_accepts_only_observed_forced_or_existing_exit_receipts_without_passing_case(self):
        for mode,code in (('confirmed',0),('confirmed',7),('already-exited',0),('already-exited',7),('immediate-zero',0)):
            with self.subTest(mode=mode,code=code):
                confirmed,record,calls=self.retained_cleanup_boundary(mode,exit_code=code)
                self.assertTrue(confirmed);self.assertTrue(record['shellCleanupConfirmed'])
                self.assertFalse(record['success']);self.assertEqual(record['errorType'],'COMError')
                self.assertFalse(record['testProcessCleanup']['gracefulShutdownVerified'])
                self.assertEqual(sum(row[0]=='command' for row in calls),0 if mode=='already-exited' else 1)
                if mode!='confirmed':self.assertFalse(any(row[0]=='shell-wait' for row in calls))

    def test_actual_helper_gesture_receipt_is_preserved_and_bound_to_its_command(self):
        session = self.smoke.WindowsSession(Path('/suite'), Path('/fixtures'), Path('/output'), 'writer')
        session.api = session.process = object()
        session.hwnd = 11
        receipt = dict(kind='owned-native-menu-action', command='open-escape', gesture=True, success=True)
        session.menu = SimpleNamespace(inspect_native_menu=lambda *args: receipt)
        result = session.gesture('open-escape', {})
        self.assertEqual(result['gesture'], 'open-escape')
        self.assertIs(result['receipt'], receipt)
        for change in ({'gesture': False}, {'command': 'open-outside'},
                       {'kind': 'owned-shell-control-action'}, {'success': False}):
            bad = receipt | change
            session.menu = SimpleNamespace(inspect_native_menu=lambda *args: bad)
            with self.subTest(change=change), self.assertRaises(AssertionError):
                session.gesture('open-escape', {})

    def test_default_session_on_linux_cannot_claim_actual_windows_execution(self):
        with patch.object(self.smoke, 'os', SimpleNamespace(name='posix')):
            record = self.smoke.run_case(Path('/suite'), Path('/fixtures'), Path('/output'), 'writer')
        self.assertFalse(record['success'])
        self.assertFalse(record['actualWindowsExecuted'])
        self.assertEqual(record['errorType'], 'AssertionError')

    def finish_session(self, module):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        suite, fixtures, output = (folder / name for name in ('Suite 한글', 'fixtures', 'output'))
        for path in (suite, fixtures, output):
            path.mkdir()
        session = self.smoke.WindowsSession(suite, fixtures, output, module)
        calls, live = [], {9, 11, 13}
        session.hwnd, session.parent, session.child, session.office_pid, session.home_hwnd = 11, 12, 13, 88, 9
        session.process = SimpleNamespace(pid=77, returncode=None)
        session.process.poll = lambda: session.process.returncode
        def waited(timeout):
            calls.append(('wait-shell', timeout))
            assert session.process.returncode == 0
        session.process.wait = waited
        session.engine = SimpleNamespace(exited=lambda seconds: 13 not in live, code=lambda: 0)
        def command(*args):
            name = args[-1]; calls.append(('menu', name))
            if name in ('home', 'close') or name == 'exit' and module != 'calc':
                live.discard(11); live.discard(13)
            if name == 'exit' and module != 'calc':
                live.discard(9); session.process.returncode = 0
            return dict(kind='owned-native-menu-action', success=True, gesture=False, command=name)
        def close_document(*args, **kwargs):
            calls.append(('qualified-close', kwargs.get('calc_close_proof')))
            live.discard(11); live.discard(13)
        def close_home(*args):
            calls.append(('close-home',)); live.discard(9); session.process.returncode = 0
        def saved(*args):
            calls.append(('base-save',))
            args[-1]['baseSaveMenuAction'] = dict(kind='owned-native-menu-action')
            return Path(folder) / 'blank.odb'
        def wait_for(check, seconds):
            value = check(); assert value, 'synthetic condition not satisfied'
            return value
        session.native = SimpleNamespace(close_document=close_document, close_home=close_home,
            wait_for=wait_for, save_new_base=saved, saved_base_evidence=lambda p: {'sha256': 'a' * 64})
        session.menu = SimpleNamespace(click_native_menu_action=command,
            native_menu_active=lambda *args: 11 in live,
            inspect_native_menu=lambda *args: calls.append(('inspect', args[-1])) or dict(
                kind='owned-native-menu-action', success=True, gesture=True, command=args[-1]))
        session.api = SimpleNamespace(home=lambda p: 9 if 9 in live else None,
            pid=lambda h: 88 if h == 13 else 77, title=lambda h: 'OpenGeul Office',
            require_foreground=lambda h: h in live,
            user=SimpleNamespace(IsWindow=lambda h: h in live or h == 12,
                IsWindowVisible=lambda h: h in live, GetAncestor=lambda h, f: h if h in (9, 11) else 11,
                GetForegroundWindow=lambda: 9 if 11 not in live else 11,
                IsChild=lambda p, c: (p, c) in ((11, 12), (12, 13), (11, 13)),
                GetPropW=lambda h, name: (12 if name.endswith('ParentHwnd') else 13) if h == 11 else 0))
        session._cancel_calc_exit = lambda record, **kwargs: calls.append(('cancel-exit',)) or True
        return session, calls

    def view_boundaries(self, session, calls, *, bad_observation=None, bad_fullscreen=None):
        """Synthetic external input/provider boundaries around the real runner."""
        shell = dict(pid=77, creationTime=1000, image=str(session.suite/'OpenGeul.Office.exe'),
            handleValue=777, waitResult=258)
        engine = dict(pid=88, creationTime=1001, image=str(session.suite/'Office/program/soffice.bin'),
            handleValue=888, waitResult=258)
        binding = dict(document=11, parent=12, child=13, officePid=88,
            officeCreationTime=1001, expectedImage=engine['image'])
        session.process._handle = 777
        common = dict(schemaVersion=1, startedAt=0, deadline=5, finishedAt=1,
            binding=binding, originalProcess=shell, originalEngine=engine,
            engineHandleReleased=True, providerClientReleased=True,
            dpiScope=dict(verified=True, restored=True), focusReturned=True)
        original_command = session.menu.click_native_menu_action
        session.menu.click_native_menu_action = lambda *args: common | original_command(*args)
        observation_index = [0]
        def observe(*args, **kwargs):
            self.assertEqual(args[:3], (session.api, session.process, session.hwnd))
            self.assertEqual(kwargs, dict(module=session.module, preview=kwargs['preview'],
                menu_visible=kwargs['menu_visible'], hold_seconds=3, seconds=5))
            calls.append(('observe', kwargs['preview'], kwargs['menu_visible']))
            baseline, start = 10 + 2 * observation_index[0], 4 * observation_index[0]
            observation_index[0] += 1
            row = dict(schemaVersion=1, kind='owned-native-view-observation', success=True,
                module=session.module, preview=kwargs['preview'], menuVisible=kwargs['menu_visible'],
                holdSeconds=3, startedAt=start, deadline=start+5, finishedAt=start+3.1, observedSeconds=(start+3.1)-start,
                samples=[status_sample(start,baseline,baseline-1,preview=kwargs['preview'],menu_visible=kwargs['menu_visible']),
                    status_sample(start+3.1,baseline+1,baseline+1,preview=kwargs['preview'],menu_visible=kwargs['menu_visible'])],
                settledAt=start,statusSequenceVersion=1,firstTargetStartedSequence=baseline,lastTargetCompletedSequence=baseline+1,
                binding=binding, originalProcess=shell, originalEngine=engine,
                engineHandleReleased=True, providerClientReleased=True,
                dpiScope=dict(verified=True, restored=True), statusRpcProved=True, inputCallAttempts=0)
            change = bad_observation(row) if callable(bad_observation) else bad_observation
            return row | (change or {})
        def inspect(*args):
            self.assertEqual(args[:3], (session.api, session.process, session.hwnd))
            calls.append(('inspect', args[-1]))
            return common | dict(kind='owned-native-menu-action', success=True, gesture=True,
                command=args[-1], coreCommandsVerified=True, coreCommands=[
                    'new-hwp', 'home', 'new', 'open', 'save', 'saveAs', 'close'],
                coreSnapshots=[{} for _ in range(7)], focusReturned=True)
        def toggle(*args, **kwargs):
            self.assertEqual(args[:3], (session.api, session.process, session.hwnd))
            self.assertEqual(kwargs, dict(module=session.module, seconds=5))
            calls.append(('fullscreen',))
            row = common | dict(schemaVersion=1, kind='owned-native-fullscreen-toggle', success=True,
                module=session.module, inputCallAttempts=1, requestedInputs=6, insertedInputs=6,
                startedAt=0, deadline=5, finishedAt=1, binding=binding,
                originalProcess=shell, originalEngine=engine, engineHandleReleased=True,
                providerClientReleased=True, dpiScope=dict(verified=True, restored=True))
            return row | (bad_fullscreen or {})
        session.menu.observe_native_view, session.menu.inspect_native_menu = observe, inspect
        self.enterContext(patch.dict(sys.modules, {'owned_fullscreen': SimpleNamespace(
            toggle_native_fullscreen=toggle)}))
        return dict(pid=engine['pid'], creationTime=engine['creationTime'], image=engine['image'])

    def test_real_session_view_roundtrip_keeps_original_recipient_and_exact_action_order(self):
        for module in ('writer', 'calc'):
            with self.subTest(module=module):
                session, calls = self.finish_session(module)
                generation = self.view_boundaries(session, calls)
                function = getattr(session, 'view_roundtrip', None)
                self.assertTrue(callable(function), 'The real WindowsSession view runner is missing')
                record = dict(module=module, keyboardInputVerified=False, contentMutationVerified=False,
                    nativeArchiveGeneration=generation)
                result = function(record)
                self.assertTrue(result['success'])
                self.assertEqual((result['kind'], result['module']), ('native-view-roundtrip', module))
                self.assertEqual(calls, [('menu', 'printPreview'), ('observe', True, True),
                    ('menu', 'printPreview'), ('observe', False, True), ('inspect', 'core-commands'),
                    ('fullscreen',), ('observe', False, False), ('fullscreen',),
                    ('observe', False, True), ('inspect', 'core-commands')])
                self.assertIs(record['keyboardInputVerified'], False)
                self.assertIs(record['contentMutationVerified'], False)

    def test_failed_view_observation_stops_before_another_preview_or_fullscreen_input(self):
        session, calls = self.finish_session('writer')
        generation = self.view_boundaries(session, calls, bad_observation={'success': False})
        function = getattr(session, 'view_roundtrip', None)
        self.assertTrue(callable(function), 'The real WindowsSession view runner is missing')
        with self.assertRaises(AssertionError):
            function(dict(module='writer', nativeArchiveGeneration=generation))
        self.assertEqual(calls, [('menu', 'printPreview'), ('observe', True, True)])

    def test_view_roundtrip_cannot_pass_after_original_home_disappears(self):
        session, calls = self.finish_session('writer')
        generation = self.view_boundaries(session, calls)
        session.api.home = lambda process: None
        with self.assertRaises(AssertionError):
            session.view_roundtrip(dict(module='writer', nativeArchiveGeneration=generation))
        self.assertEqual(calls[-1], ('inspect', 'core-commands'))

    def test_partial_fullscreen_insertion_stops_without_a_retry_or_inverse_input(self):
        session, calls = self.finish_session('calc')
        generation = self.view_boundaries(session, calls, bad_fullscreen={'insertedInputs': 5})
        function = getattr(session, 'view_roundtrip', None)
        self.assertTrue(callable(function), 'The real WindowsSession view runner is missing')
        with self.assertRaises(AssertionError):
            function(dict(module='calc', nativeArchiveGeneration=generation))
        self.assertEqual(calls, [('menu', 'printPreview'), ('observe', True, True),
            ('menu', 'printPreview'), ('observe', False, True), ('inspect', 'core-commands'),
            ('fullscreen',)])

    def test_view_observation_rejects_wrong_state_generation_cleanup_or_budget_before_more_input(self):
        changes = ({'kind': 'owned-native-menu-action'}, {'module': 'calc'}, {'preview': False},
            {'menuVisible': False}, {'holdSeconds': 2}, {'observedSeconds': 2.9},
            {'observedSeconds': 5}, {'observedSeconds': 4},
            {'samples': []}, {'samples': [{} for _ in range(65)]},
            {'inputCallAttempts': True}, {'statusRpcProved': False}, {'finishedAt': 5},
            {'engineHandleReleased': False}, {'providerClientReleased': False},
            {'dpiScope': {'verified': True, 'restored': False}},
            {'binding': dict(document=11, parent=12, child=99, officePid=88)})
        for change in changes:
            with self.subTest(change=change):
                session, calls = self.finish_session('writer')
                generation = self.view_boundaries(session, calls, bad_observation=change)
                with self.assertRaises(AssertionError):
                    session.view_roundtrip(dict(module='writer', nativeArchiveGeneration=generation))
                self.assertEqual(calls, [('menu', 'printPreview'), ('observe', True, True)])

    def test_status_completion_requires_fresh_numeric_samples_after_the_final_target_baseline(self):
        def samples(edit):
            values = [status_sample(0,10,9), status_sample(3.1,11,11)]
            edit(values)
            return {'samples': values}
        changes = [
            {'statusSequenceVersion': None}, {'statusSequenceVersion': True},
            {'firstTargetStartedSequence': None}, {'firstTargetStartedSequence': True},
            {'firstTargetStartedSequence': -1}, {'firstTargetStartedSequence': 1 << 28},
            {'lastTargetCompletedSequence': None}, {'lastTargetCompletedSequence': True},
            {'lastTargetCompletedSequence': 10}, {'lastTargetCompletedSequence': 1 << 28},
            {'firstTargetStartedSequence': 9}, {'lastTargetCompletedSequence': 12},
            samples(lambda rows: rows[0].pop('statusSequence')),
            samples(lambda rows: rows[0]['state'].pop('statusSequenceRaw')),
            samples(lambda rows: rows[0]['state'].update(statusSequenceRaw=True)),
            samples(lambda rows: rows[0]['state'].update(statusSequenceRaw=(2 << 56) | (10 << 28) | 9)),
            samples(lambda rows: rows[0]['statusSequence'].update(version=True)),
            samples(lambda rows: rows[0]['statusSequence'].update(started=10.0)),
            samples(lambda rows: rows[0]['statusSequence'].update(completed=10)),
            {'samples': [status_sample(0,10,9),status_sample(1,12,11),status_sample(3.1,11,11)]},
            {'samples': [status_sample(0,10,9),status_sample(1,12,12),status_sample(3.1,12,11)]},
            {'samples': [status_sample(0,10,10),status_sample(3.1,10,10)]},
            {'samples': [status_sample(0,10,9),status_sample(3.1,11,10)]},
            samples(lambda rows: rows[0].update(targetMatched=1)),
            samples(lambda rows: rows[0].update(observedAt=True)),
            samples(lambda rows: rows[0].update(observedAt=float('nan'))),
            samples(lambda rows: rows[0].update(observedAt=-1)),
            samples(lambda rows: rows[-1].update(observedAt=5)),
            {'samples': [status_sample(0,10,9),status_sample(3.1,11,11,target=False)]},
            {'samples': [status_sample(0,10,9),status_sample(1,11,11,target=False),
                status_sample(1.1,11,11),status_sample(3.1,12,12)],'lastTargetCompletedSequence':12},
            {'samples': [status_sample(0,10,9),status_sample(.5,11,11,target=False),
                status_sample(1,11,11),status_sample(4,11,11)],'finishedAt':4,
                'settledAt':1,'observedSeconds':3},
            {'settledAt': True}, {'settledAt': .1},
        ]
        for index, change in enumerate(changes):
            with self.subTest(index=index, change=change):
                session, calls = self.finish_session('writer')
                generation = self.view_boundaries(session, calls, bad_observation=change)
                with self.assertRaises((AssertionError, KeyError)):
                    session.view_roundtrip(dict(module='writer', nativeArchiveGeneration=generation))
                self.assertEqual(calls, [('menu','printPreview'),('observe',True,True)])

    def test_status_baseline_resets_after_settling_without_reusing_an_earlier_completion(self):
        session, calls = self.finish_session('writer')
        def settled(row):
            at, baseline = row['startedAt'], row['firstTargetStartedSequence']
            flags = dict(preview=row['preview'], menu_visible=row['menuVisible'])
            return dict(samples=[status_sample(at,baseline-1,baseline-1,target=False,**flags),
                status_sample(at+.1,baseline,baseline-1,**flags),
                status_sample(at+3.1,baseline+1,baseline+1,**flags)], settledAt=at+.1,
                observedSeconds=(at+3.1)-(at+.1))
        generation = self.view_boundaries(session, calls, bad_observation=settled)
        self.assertTrue(session.view_roundtrip(dict(module='writer',nativeArchiveGeneration=generation))['success'])

    def test_status_samples_cannot_roll_back_or_replay_between_the_four_observations(self):
        for reason in ('sequence','clock'):
            session, calls = self.finish_session('writer')
            prior = []
            def replay(row):
                if not prior:
                    prior.append(copy.deepcopy(row)); return {}
                if reason=='clock':
                    shift=row['startedAt']
                    changed=copy.deepcopy(row)
                    for key in ('startedAt','deadline','finishedAt','settledAt'):changed[key]-=shift
                    for sample in changed['samples']:sample['observedAt']-=shift
                    return changed
                changed=copy.deepcopy(prior[0])
                changed.update(preview=row['preview'],menuVisible=row['menuVisible'])
                for sample in changed['samples']:
                    sample['state']['previewIndicatorCount']=int(row['preview'])
                    sample['state']['nativeMenuBarCount']=int(row['menuVisible'])
                return changed
            generation=self.view_boundaries(session,calls,bad_observation=replay)
            with self.subTest(reason=reason), self.assertRaises(AssertionError):
                session.view_roundtrip(dict(module='writer',nativeArchiveGeneration=generation))
            self.assertEqual(calls,[('menu','printPreview'),('observe',True,True),
                ('menu','printPreview'),('observe',False,True)])

    def test_finish_fixture_roots_are_absolute_resolved_owned_siblings(self):
        session, _ = self.finish_session('calc')
        for path in (session.suite, session.fixtures, session.output):
            self.assertTrue(path.is_absolute(), 'Real freeze boundary requires a drive-qualified absolute fixture')
            self.assertEqual(path, path.resolve())
            self.assertTrue(path.is_dir())
            self.assertEqual(path.parent, session.output.parent,
                'Suite, fixtures and output must belong to the same temporary test root')
        self.assertEqual(len({session.suite, session.fixtures, session.output}), 3)

    def test_writer_home_command_closes_only_original_document_then_same_home_is_closed(self):
        session, calls = self.finish_session('writer'); record = {}
        self.assertIs(session.finish(record), True)
        self.assertEqual([c for c in calls if c[0] == 'menu'], [('menu', 'home')])
        self.assertNotIn(('qualified-close', None), calls)
        self.assertTrue(record['nativeHomeVerified'])

    def test_draw_and_math_close_use_the_native_menu_without_a_second_close_input(self):
        for module in ('draw', 'math'):
            with self.subTest(module=module):
                session, calls = self.finish_session(module); record = {}
                self.assertIs(session.finish(record), True)
                self.assertEqual([c for c in calls if c[0] == 'menu'], [('menu', 'close')])
                self.assertFalse(any(c[0] == 'qualified-close' for c in calls))
                self.assertTrue(record['nativeCloseVerified'])

    def test_saved_base_native_exit_retires_shell_without_another_document_or_home_close(self):
        session, calls = self.finish_session('base'); record = {}
        self.assertIs(session.finish(record), True)
        self.assertIn(('menu', 'exit'), calls)
        self.assertLess(calls.index(('base-save',)), calls.index(('menu', 'exit')))
        self.assertFalse(any(c[0] in ('qualified-close', 'close-home') for c in calls))
        self.assertTrue(record['nativeExitVerified'])

    def test_calc_exit_cancel_precedes_first_blank_token_and_qualified_close(self):
        session, calls = self.finish_session('calc'); token = object(); record = {}
        with patch('generated_calc_close.freeze_generated_blank_calc',
                side_effect=lambda *args: calls.append(('freeze',)) or token):
            self.assertIs(session.finish(record), True)
        self.assertEqual([c[0] for c in calls if c[0] in
            ('menu', 'cancel-exit', 'inspect', 'freeze', 'qualified-close')],
            ['menu', 'cancel-exit', 'inspect', 'freeze', 'qualified-close'])
        self.assertIn(('menu', 'exit'), calls)
        self.assertIn(('qualified-close', token), calls)
        self.assertTrue(record['nativeExitCancelVerified'])

    def test_calc_real_freeze_accepts_the_runner_record_without_relabeling_its_case(self):
        import generated_calc_close as generated
        import lifecycle_smoke as lifecycle
        session, calls = self.finish_session('calc')
        session.actual_windows = False
        session.process.args = [str(session.suite/'OpenGeul.Office.exe'), '--module', 'calc']
        session.process._handle, session.process.opengeul_evidence_case = 777, 'native-menu-calc'
        retained = []
        class Bound:
            def __init__(self, pid, image):
                self.pid, self.handle, self.creation, self.kernel = pid, pid, 1000 if pid == 77 else 1001, None
                retained.append(self)
            def live(self):
                return session.process.poll() is None if self.pid == 77 else session.api.user.IsWindow(13)
            def close(self):
                self.handle = None
        def identity(kernel, handle):
            return (session.suite/'OpenGeul.Office.exe', 1000) if handle in (77, 777) else (
                session.suite/'Office/program/soffice.bin', 1001)
        session.open = lambda record: record.update(shellPid=77, windowHwnd=11, childHwnd=13,
            officePid=88, officeCreationTime=1001, nativeArchiveGeneration=dict(pid=88,
                creationTime=1001, image=str(session.suite/'Office/program/soffice.bin')))
        session.screenshot = lambda record, *, initial=False: record['case'] + (
            '-initial-chrome.png' if initial else '-chrome.png')
        session.cleanup = lambda record: True
        close = session.native.close_document
        def qualified(*args, **kwargs):
            proof = kwargs['calc_close_proof']
            self.assertIsInstance(proof, generated.GeneratedBlankCalc)
            generated.verify_generated_blank_calc(args[0], args[1], args[2], args[3], args[4], proof)
            close(*args, **kwargs)
            proof.engine.close(); proof.shell.close()
        session.native.close_document = qualified
        self.view_boundaries(session, calls)
        with patch.object(lifecycle, 'BoundHwpProcess', Bound), \
                patch.object(lifecycle, 'process_identity', side_effect=identity):
            record = self.smoke.run_case(session.suite, session.fixtures, session.output, 'calc',
                session_factory=lambda *args: session)
        self.assertTrue(record['success'], record.get('errorType'))
        self.assertEqual((record['kind'], record['case'], record['module']),
            ('native-menu-gesture-case', 'native-menu-calc', 'calc'))
        self.assertFalse(record['actualWindowsExecuted'])
        self.assertEqual(len(retained), 2)
        self.assertTrue(all(item.handle is None for item in retained))

    def test_calc_cancel_deadline_starts_before_native_exit_and_is_not_restarted(self):
        session, calls = self.finish_session('calc'); now, observed = [7], []
        original = session._native_command
        def command(name, record):
            result = original(name, record); now[0] += 4
            return result
        session._native_command = command
        session._cancel_calc_exit = lambda record, **kwargs: observed.append(kwargs.get('deadline')) or True
        with patch.object(self.smoke.time, 'monotonic', side_effect=lambda: now[0]), \
                patch('generated_calc_close.freeze_generated_blank_calc', return_value=object()):
            self.assertIs(session.finish({}), True)
        self.assertEqual(observed, [27])

    def cancel_session(self):
        session = self.smoke.WindowsSession(Path('/suite'), Path('/fixtures'), Path('/output'), 'calc')
        live = {21}; calls = []
        session.hwnd, session.process = 11, SimpleNamespace(pid=77)
        session.api = SimpleNamespace(windows=lambda pid: [21], pid=lambda h: 77,
            title=lambda h: 'OpenGeul Calc', class_name=lambda h: '#32770',
            require_foreground=lambda h: calls.append(('foreground', h)),
            user=SimpleNamespace(GetWindow=lambda h, f: 11, IsWindow=lambda h: h in live))
        session.native = SimpleNamespace(wait_for=lambda check, **kwargs: check(),
            require_dialog_identity=lambda *args: calls.append(('identity', args)))
        session.desktop = lambda **kwargs: self.fail('Unbounded UIA discovery must not be used')
        return session, live, calls

    def test_calc_cancel_uses_only_bounded_helper_schema_proof_and_original_remaining(self):
        session, live, calls = self.cancel_session(); observed = []
        receipt = dict(success=True, kind='owned-shell-menu-cancel',
            snapshots=[dict(promptSchemaVerified=True) for _ in range(3)])
        def cancel(*args, **kwargs):
            observed.append((args, kwargs)); live.remove(21)
            return receipt
        record = {}
        with patch.object(self.smoke.time, 'monotonic', return_value=18), \
                patch('owned_menu_cancel.cancel_native_menu_prompt', side_effect=cancel):
            self.assertIs(session._cancel_calc_exit(record, deadline=20), True)
        self.assertEqual(observed[0][0], (session.api, session.process, 11, record, 21, 'OpenGeul Calc'))
        self.assertEqual(observed[0][1], {'seconds': 2})
        self.assertIs(record['nativeExitCancelAction'], receipt)

    def test_calc_cancel_rejects_missing_or_unverified_prompt_schema_receipt(self):
        for snapshots in (None, [], [dict(promptSchemaVerified=False)], [{}]):
            with self.subTest(snapshots=snapshots):
                session, live, calls = self.cancel_session()
                result = dict(success=True, kind='owned-shell-menu-cancel', snapshots=snapshots)
                def cancel(*args, **kwargs):
                    live.remove(21); return result
                with patch.object(self.smoke.time, 'monotonic', return_value=18), \
                        patch('owned_menu_cancel.cancel_native_menu_prompt', side_effect=cancel), \
                        self.assertRaises(AssertionError):
                    session._cancel_calc_exit({}, deadline=20)


class InitialFocusStderrTests(unittest.TestCase):
    """Synthetic C# serializer shapes; no native query, focus or real log reads."""
    def setUp(self):
        self.smoke = load_smoke()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.session = self.smoke.WindowsSession(self.folder/'suite', self.folder, self.folder, 'writer')
        self.session.hwnd, self.session.parent, self.session.child, self.session.office_pid = 11, 12, 13, 88
        self.session.process = SimpleNamespace(pid=77, _handle=777, opengeul_evidence_output=self.folder,
            opengeul_evidence_case='native-menu-writer', opengeul_suite_root=self.folder/'suite')
        self.session.engine = SimpleNamespace(handle=888, creation_time=200)
        self.session._opening_focus_identity = (77,777,888,200,11,12,13,88)
        self.expected_identity = self.session._opening_focus_identity
        self.record = dict(case='native-menu-writer',module='writer',shellPid=77,windowHwnd=11,
            parentHwnd=12,childHwnd=13,officePid=88,officeCreationTime=200,
            nativeArchiveGeneration=dict(pid=88,creationTime=200,
                image=str(self.folder/'suite/Office/program/soffice.bin')),
            windowActivations=[dict(suiteHwnd=11,shellPid=77,originalProcess=dict(pid=77,handleValue=777,creationTime=100,
                image=str(self.folder/'suite/OpenGeul.Office.exe'),waitResult=258))],
            openingFocusObservations=[dict(phaseCode=1,hostGui=dict(threadId=9),engineGui=dict(threadId=10))])
        self.path = self.folder/'native-menu-writer-stderr.log'

    def snapshot(self):
        def window(hwnd, pid, thread, parent):
            return dict(Hwnd=hwnd,Pid=pid,ThreadId=thread,Root=11 if hwnd else 0,Parent=parent,
                Exists=bool(hwnd),Visible=bool(hwnd),Enabled=bool(hwnd),ClassName='synthetic class, never exported')
        zero = window(0,0,0,0)
        return dict(Shell=dict(Pid=77,CreationTime=100,Image=str(self.folder/'suite/OpenGeul.Office.exe'),Alive=True),
            Engine=dict(Pid=88,CreationTime=200,Image=str(self.folder/'suite/Office/program/soffice.bin'),Alive=True),
            Form=window(11,77,9,0),Panel=window(12,77,9,11),Child=window(13,88,10,12),
            Foreground=window(11,77,9,0),Focus=window(11,77,9,0),EditorFocus=window(11,77,9,0),
            Capture=dict(zero),EditorCapture=dict(zero),CurrentThread=9,GuiQueriesSucceeded=True,GuiFlags=0,
            FormOwnsPanel=True,PanelOwnsChild=True,FocusWithinEditor=False,EditorFocusWithinEditor=False,
            RegisteredPanel=12,RegisteredChild=13,HostMenuOwner=0,EditorMenuOwner=0)

    def event(self, stage='initial', sequence=1, *, reason='initialPending', before=True):
        result = dict(Verified=False,Attempted=False,Reason=reason,Before=self.snapshot() if before else None,
            After=None,PreviousFocus=0,NativeError=0)
        details = dict(available=False,pending=True,result=result) if stage=='initial' else (
            dict(queued=True,pending=True) if stage=='initial.queued' else dict(pending=True,result=result))
        return dict(event='suite.editorFocus',component='host',stage=stage,sequence=sequence,
            utc='2026-11-06T00:00:00+00:00',processId=77,managedThreadId=1,
            workerProcessId=99,traceId='a'*32,details=details)

    def write(self, rows, *, suffix=b''):
        self.path.write_bytes(b''.join((json.dumps(row,separators=(',',':'))+'\r\n').encode()
            for row in rows)+suffix)

    def capture(self, **options):
        method=getattr(self.smoke,'capture_initial_focus_trace',None)
        self.assertTrue(callable(method),'Bounded numeric initial-focus trace capture is missing')
        if options.get('retired'):options.setdefault('expected_identity',self.expected_identity)
        return method(self.session,self.record,**options)

    def retire(self, record=None):
        """Synthetic retained cleanup proof, without opening any native handle."""
        target=self.record if record is None else record
        self.session.process.poll=lambda:7
        self.session.engine.handle=None
        target.update(cleanupConfirmed=True,shellCleanupConfirmed=True,shellExitCode=7,
            officeExitedAfterCleanup=True,engineHandleReleased=True,nativePointCallbackRetired=True,
            testProcessCleanup=dict(shellPid=77,shellExitCode=7,forceRequested=False,
                gracefulShutdownVerified=False,disposition='already-exited'))

    def test_retired_read_uses_only_historical_identity_after_confirmed_retirement(self):
        self.write([self.event()]);self.retire()
        self.session.engine.exited=lambda *args: self.fail('Closed engine must not be queried')
        value=self.capture(retired=True)
        self.assertTrue(value['known']);self.assertTrue(value['retirementConfirmed'])
        self.assertEqual(value['captureModeCode'],2);self.assertTrue(value['historicalIdentityOnly'])
        self.assertFalse(value['acceptanceEligible']);self.assertTrue(value['eventCompletenessUnknown'])
        self.assertEqual(value['scope']['officePid'],88)
        self.assert_unknown(self.capture())

    def test_retired_read_requires_every_cleanup_proof_before_opening_the_file(self):
        self.write([self.event()])
        keys=('cleanupConfirmed','shellCleanupConfirmed','officeExitedAfterCleanup',
            'engineHandleReleased','nativePointCallbackRetired')
        for key in keys:
            for bad in (None,False,1):
                with self.subTest(key=key,bad=bad):
                    self.retire();self.record[key]=bad;opened=[]
                    with patch.object(self.smoke.os,'open',side_effect=lambda *args:opened.append(1)):
                        value=self.capture(retired=True)
                    self.assert_unknown(value);self.assertEqual(opened,[])
                    self.assertFalse(value['retirementConfirmed'])

    def test_retired_read_rejects_foreign_original_or_unreleased_state_without_file_access(self):
        changes=(lambda:self.session.process.__setattr__('pid',78),
            lambda:self.session.engine.__setattr__('creation_time',201),
            lambda:self.session.engine.__setattr__('handle',888),
            lambda:self.session.process.__setattr__('_handle',778),
            lambda:self.session.process.__setattr__('poll',lambda:None),
            lambda:self.session.process.__setattr__('poll',lambda:0),
            lambda:self.record.__setitem__('shellExitCode',False),
            lambda:self.record['testProcessCleanup'].__setitem__('shellPid',78),
            lambda:self.record['testProcessCleanup'].__setitem__('disposition','stop-unconfirmed'),
            lambda:self.session.__setattr__('_opening_focus_identity',(77,777,0,200,11,12,13,88)),
            lambda:self.session.__setattr__('_opening_focus_identity',(77,777,889,200,11,12,13,88)),
            lambda:self.session.__setattr__('_opening_focus_identity',(77,777,888,201,11,12,13,88)),
            lambda:self.session.__setattr__('_opening_focus_identity',(77,777,888,200,11,12,14,88)))
        for index,change in enumerate(changes):
            with self.subTest(index=index):
                self.setUp();self.write([self.event()]);self.retire();change();opened=[]
                with patch.object(self.smoke.os,'open',side_effect=lambda *args:opened.append(1)):
                    value=self.capture(retired=True)
                self.assert_unknown(value);self.assertEqual(opened,[])

    def test_retired_read_requires_an_immutable_precleanup_anchor_not_receipt_selection(self):
        self.write([self.event()]);self.retire()
        for expected in (None,list(self.expected_identity),(77,777,889,200,11,12,13,88)):
            value=self.capture(retired=True,expected_identity=expected)
            self.assert_unknown(value)

    def test_retired_partial_late_and_unknown_fields_remain_numeric_unknown(self):
        row=self.event();row['details']['result']['Before']['Form']['ClassName']='synthetic private sentinel'
        self.write([row]);self.retire();value=self.capture(retired=True)
        self.assertTrue(value['known'])
        self.assertNotIn('synthetic private sentinel',json.dumps(value))
        row['details']['result']['Text']='synthetic forbidden document sentinel'
        self.write([row]);value=self.capture(retired=True);self.assert_unknown(value)
        self.assertNotIn('synthetic forbidden document sentinel',json.dumps(value))
        self.write([self.event()],suffix=b'partial')
        self.assert_unknown(self.capture(retired=True))
        self.write([self.event()])
        with patch.object(self.smoke.time,'monotonic',side_effect=[0.,0.,2.]):
            value=self.capture(retired=True)
        self.assert_unknown(value);self.assertEqual(value['errorCode'],10)

    def test_after_retirement_captures_late_positive_and_preserves_before_snapshot_and_primary_failure(self):
        self.write([self.event()]);boundary=Session(fail='open-escape');calls=[]
        opening=copy.deepcopy(self.record)
        def open_session(record):
            boundary.open(record);record.update(copy.deepcopy(opening))
        for name in ('ready','gesture','screenshot','view_roundtrip','hwp_launcher','finish'):
            setattr(self.session,name,getattr(boundary,name))
        self.session.open=open_session
        def cleanup(record):
            calls.append('cleanup')
            late=self.event('initial.activation',2,reason='editorFocused')
            late['details'].update(pending=False)
            late['details']['result'].update(Attempted=True,Verified=True,After=self.snapshot())
            self.write([self.event(),late]);self.retire(record);return True
        self.session.cleanup=cleanup
        capture=self.smoke.capture_initial_focus_trace
        def observed(session,record,**options):
            calls.append('retired' if options.get('retired') else 'live')
            return capture(session,record,**options)
        with patch.object(self.smoke,'capture_initial_focus_trace',observed):
            record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:self.session)
        self.assertEqual(calls,['live','cleanup','retired'])
        self.assertEqual(len(record['initialFocusTrace']['rows']),1)
        after=record['initialFocusTraceAfterRetirement']
        self.assertTrue(after['known']);self.assertEqual(len(after['rows']),2)
        self.assertTrue(after['rows'][1]['verified']);self.assertTrue(after['eventCompletenessUnknown'])
        self.assertEqual(record['errorType'],'AssertionError');self.assertEqual(record['stage'],'open-escape')
        self.assertFalse(record['success']);self.assertTrue(record['cleanupConfirmed'])

    def test_unconfirmed_or_skipped_cleanup_never_attempts_the_after_read(self):
        for outcome in (False,'raise'):
            boundary=Session(cleanup=outcome);calls=[]
            def capture(session,record,**options):
                calls.append(options.get('retired',False));return self.smoke._initial_focus_unknown(6)
            with patch.object(self.smoke,'capture_initial_focus_trace',capture):
                record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:boundary)
            self.assertEqual(calls,[False]);after=record['initialFocusTraceAfterRetirement']
            self.assertFalse(after['attempted']);self.assert_unknown(after)
            self.assertFalse(after['retirementConfirmed']);self.assertFalse(record['cleanupConfirmed'])
        def fail_factory(*args):raise RuntimeError('synthetic construction failure')
        with patch.object(self.smoke,'capture_initial_focus_trace',side_effect=AssertionError('Forbidden read')):
            record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=fail_factory)
        self.assertFalse(record['initialFocusTraceAfterRetirement']['attempted'])

    def test_after_retirement_capture_exception_preserves_success_cleanup_and_primary_error(self):
        for fail in (None,'open-escape'):
            boundary=Session(fail=fail);calls=[]
            def capture(session,record,**options):
                calls.append(options.get('retired',False))
                if options.get('retired'):raise RuntimeError('synthetic private after-read failure')
                return self.smoke._initial_focus_unknown(6)
            with patch.object(self.smoke,'capture_initial_focus_trace',capture):
                record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:boundary)
            self.assertEqual(calls,[False,True]);self.assertTrue(record['cleanupConfirmed'])
            self.assertEqual(record['success'],fail is None)
            self.assertEqual(record.get('errorType'),'AssertionError' if fail else None)
            self.assert_unknown(record['initialFocusTraceAfterRetirement'])
            self.assertNotIn('synthetic private after-read failure',json.dumps(record))

    def test_cleanup_cannot_replace_the_precleanup_private_engine_identity(self):
        self.write([self.event()]);boundary=Session(fail='open-escape');opening=copy.deepcopy(self.record)
        def open_session(record):record.update(copy.deepcopy(opening))
        self.session.open=open_session
        for name in ('ready','gesture','screenshot','view_roundtrip','hwp_launcher','finish'):
            setattr(self.session,name,getattr(boundary,name))
        def cleanup(record):
            self.retire(record)
            self.session._opening_focus_identity=(77,777,889,200,11,12,13,88)
            return True
        self.session.cleanup=cleanup
        record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:self.session)
        self.assertTrue(record['initialFocusTrace']['known'])
        self.assert_unknown(record['initialFocusTraceAfterRetirement'])
        self.assertFalse(record['success']);self.assertTrue(record['cleanupConfirmed'])
        self.assertEqual(record['errorType'],'AssertionError')

    def activation_observed(self, sequence=1, *, source=1, mask=0, receiver=11, owner_same=True, pending=True):
        row=self.event('initial.activationObserved',sequence)
        row['details']=dict(sourceCode=source,rejectBitmask=mask,pendingBefore=True,pending=pending,
            originalFormHwnd=11,originalPanelHwnd=12,receivedHwnd=receiver,ownerSame=owner_same)
        return row

    def assert_unknown(self, value):
        self.assertIs(value['known'],False)
        self.assertEqual(value['rows'],[])
        self.assertIs(type(value['errorCode']),int)
        self.assertGreater(value['errorCode'],0)

    def flow_event(self, sequence=1, *, observation=1, phase=1, group=0, mask=0,
                   true_mask=0, first=0, complete=False):
        row=self.event(sequence=sequence)
        row.update(event='suite.initialEditorFocusFlow',stage='observe')
        row['details']=dict(schemaVersion=1,observationId=observation,sourceCode=4,phaseCode=phase,
            gateGroupCode=group,evaluatedMask=mask,trueMask=true_mask,firstRejectId=first,
            evaluationComplete=complete,pendingKnown=False,pending=False,
            queueReturnKnown=False,queueReturn=False,originalFormHwnd=11,originalPanelHwnd=12)
        return row

    def capture_flow(self, **options):
        method=self.smoke.capture_initial_focus_trace
        self.assertIn('flow_out',method.__code__.co_varnames,
            'A separate optional numeric flow projection is missing')
        flow={};value=self.capture(flow_out=flow,**options)
        return value,flow

    def counter_event(self,sequence=2,*,stage='prefix',**changes):
        from test_initial_focus_final_counters import final_row,prefix_row
        row=self.event(sequence=sequence);row.update(event='suite.initialEditorFocusFlow',stage=stage)
        details=(prefix_row if stage=='prefix' else final_row)()
        details.pop('sequence')
        details.update(shellPid=77,shellCreationTime=100,officePid=88,officeCreationTime=200,
            originalFormHwnd=11,originalPanelHwnd=12,originalChildHwnd=13,
            shellThreadId=9,editorThreadId=10,managedThreadId=1)
        details.update(changes);row['details']=details
        return row

    def capture_counters(self,**options):
        self.assertIn('counter_out',self.smoke.capture_initial_focus_trace.__code__.co_varnames,
            'Independent same-read numeric counter projection is missing')
        flow={};counter={};old=self.capture(flow_out=flow,counter_out=counter,**options)
        return old,flow,counter

    def test_counter_final_same_read_preserves_old_and_observe_projections(self):
        self.retire();self.write([self.event(),self.flow_event()])
        old,flow=self.capture_flow(retired=True)
        self.write([self.event(),self.flow_event(),self.counter_event(),
            self.counter_event(3,stage='final',snapshotRevision=2)])
        with patch.object(self.smoke.os,'read',wraps=os.read) as read:
            current,observed,counter=self.capture_counters(retired=True)
        self.assertEqual(read.call_count,1);self.assertEqual((current,observed),(old,flow))
        self.assertEqual((counter['known'],counter['zeroCountsUsable'],counter['counterIntervalComplete']),(1,1,1))
        self.assertEqual(counter['scope']['managedThreadId'],1)
        self.assertNotIn('moduleCode',counter['scope']);self.assertEqual(counter['latest']['snapshotKindCode'],2)

    def test_counter_prefix_retains_partial_counts_and_never_completes_after_cleanup(self):
        self.write([self.event(),self.flow_event(),self.counter_event(activatedCount=3,appActiveCount=2)])
        for retired in (False,True):
            if retired:self.retire()
            old,flow,counter=self.capture_counters(retired=retired)
            self.assertTrue(old['known']);self.assertTrue(flow['known'])
            self.assertEqual((counter['known'],counter['zeroCountsUsable'],counter['counterIntervalComplete']),(0,0,0))
            self.assertEqual((counter['latest']['activatedCount'],counter['latest']['appActiveCount']),(3,2))

    def test_counter_stage_code_scope_and_closed_fields_fail_only_counter(self):
        self.write([self.event(),self.flow_event()]);old,flow=self.capture_flow()
        mutations=(lambda r:r['details'].update(snapshotKindCode=2),
            lambda r:r.update(stage='final'),lambda r:r['details'].update(snapshotKindCode=True),
            lambda r:r.update(workerProcessId=100),lambda r:r.update(traceId='b'*32),
            lambda r:r.update(managedThreadId=2),lambda r:r['details'].update(originalChildHwnd=99),
            lambda r:r['details'].update(officeCreationTime=201),lambda r:r['details'].update(extra=0))
        for change in mutations:
            with self.subTest(mutation=mutations.index(change)):
                row=self.counter_event();change(row);self.write([self.event(),self.flow_event(),row])
                current,observed,counter=self.capture_counters()
                self.assertEqual((current,observed),(old,flow));self.assertEqual(counter['zeroCountsUsable'],0)
                self.assertEqual(counter['latest'],{})
        malformed=b'{"event":"suite.initialEditorFocusFlow","component":"host","stage":"final",bad}\n'
        self.write([self.event(),self.flow_event()],suffix=malformed)
        current,observed,counter=self.capture_counters()
        self.assertEqual((current,observed),(old,flow));self.assertEqual(counter['latest'],{})
        # A malformed observe payload retains its original error while the
        # separately authenticated final ledger remains independently usable.
        observe=self.flow_event();observe['details']['extra']=0
        self.retire();self.write([self.event(),observe,self.counter_event(stage='final')])
        current,observed,counter=self.capture_counters(retired=True)
        self.assertTrue(current['known']);self.assertFalse(observed['known']);self.assertEqual(counter['known'],1)

    def test_counter_budget_does_not_revoke_fixed_old_or_flow_results(self):
        self.write([self.event(),self.flow_event()]);old,flow=self.capture_flow()
        self.write([self.event(),self.flow_event(),self.counter_event()]);now=[0.];decode=self.smoke.json.loads
        def late_counter(raw,**options):
            value=decode(raw,**options)
            if value.get('stage')=='prefix':now[0]=2.
            return value
        with patch.object(self.smoke.time,'monotonic',side_effect=lambda:now[0]),patch.object(self.smoke.json,'loads',late_counter):
            current,observed,counter=self.capture_counters()
        self.assertEqual((current,observed),(old,flow));self.assertEqual(counter['zeroCountsUsable'],0)
        self.assertEqual(counter['latest'],{});self.assertEqual(counter['errorCode'],10)

    def test_counter_missing_or_unanchored_identity_never_bootstraps_itself(self):
        self.write([self.event()]);old,_,counter=self.capture_counters()
        self.assertTrue(old['known']);self.assertEqual(counter['latest'],{});self.assertEqual(counter['known'],0)
        self.write([self.counter_event(stage='final')]);old,_,counter=self.capture_counters()
        self.assertFalse(old['known']);self.assertEqual(counter['latest'],{})
        self.write([self.event(),self.counter_event(stage='final')]);self.retire();counter={}
        self.capture(retired=True,counter_out=counter)
        self.assertEqual(counter['known'],1)
        def numeric(value):
            if type(value)is dict:return all(numeric(v) for v in value.values())
            if type(value)is list:return all(numeric(v) for v in value)
            return type(value)is int
        self.assertTrue(numeric(counter))

    def test_counter_caller_preserves_prefix_when_failed_cleanup_skips_after_capture(self):
        self.write([self.event(),self.counter_event(activatedCount=2)])
        boundary=Session(fail='open-escape',cleanup=False);opening=copy.deepcopy(self.record)
        def open_session(record):boundary.open(record);record.update(copy.deepcopy(opening))
        self.session.open=open_session
        for name in ('ready','gesture','screenshot','view_roundtrip','hwp_launcher','finish','cleanup'):
            setattr(self.session,name,getattr(boundary,name))
        record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:self.session)
        self.assertIn('initialFocusCounters',record,'Caller did not retain the same-read counter projection')
        before=record['initialFocusCounters'];after=record['initialFocusCountersAfterRetirement']
        self.assertEqual(before['latest']['activatedCount'],2);self.assertEqual(before['known'],0)
        self.assertEqual(after['errorCode'],12);self.assertEqual(after['zeroCountsUsable'],0)
        self.assertFalse(record['cleanupConfirmed']);self.assertEqual(record['errorType'],'AssertionError')

    def test_flow_reuses_one_read_and_preserves_the_original_projection(self):
        self.write([self.event()]);original=self.capture()
        self.write([self.flow_event(),self.event(),self.flow_event(2,phase=2,group=1,
            mask=3,true_mask=2,first=2,complete=True)])
        with patch.object(self.smoke.os,'read',wraps=os.read) as read:
            value,flow=self.capture_flow()
        self.assertEqual(read.call_count,1);self.assertEqual(value,original)
        self.assertTrue(flow['known']);self.assertFalse(flow['acceptanceEligible'])
        self.assertTrue(flow['eventCompletenessUnknown'])
        self.assertEqual(flow['scope'],original['scope'])
        self.assertEqual(flow['rows'][1]['firstRejectId'],2)
        self.assertEqual(self.capture(),original)

    def test_flow_observation_ids_join_late_callbacks_without_monotonic_assumptions(self):
        self.write([self.event(),self.flow_event(observation=2),
            self.flow_event(2,observation=1,phase=5),self.flow_event(3,observation=2,phase=11)])
        value,flow=self.capture_flow();self.assertTrue(value['known']);self.assertTrue(flow['known'])
        self.assertEqual([r['observationId'] for r in flow['rows']],[2,1,2])
        for sequence in (1,True,129):
            self.write([self.event(),self.flow_event(),self.flow_event(sequence,phase=5)])
            value,flow=self.capture_flow();self.assertTrue(value['known']);self.assert_unknown(flow)
            self.assertEqual(flow['errorCode'],4)
        changed=self.flow_event(2,phase=5);changed['details']['sourceCode']=1
        self.write([self.event(),self.flow_event(),changed]);value,flow=self.capture_flow()
        self.assertTrue(value['known']);self.assert_unknown(flow)

    def test_flow_scopes_shapes_and_types_fail_only_the_separate_stream(self):
        self.write([self.event()]);original=self.capture()
        mutations=(lambda r:r.update(processId=78),lambda r:r.update(workerProcessId=100),
            lambda r:r.update(managedThreadId=2),lambda r:r.update(traceId='b'*32),
            lambda r:r.update(stage='initial'),lambda r:r['details'].update(extra=0),
            lambda r:r['details'].pop('pendingKnown'),lambda r:r['details'].update(schemaVersion=True),
            lambda r:r['details'].update(originalFormHwnd=99),lambda r:r['details'].update(sourceCode=6),
            lambda r:r['details'].update(phaseCode=0),lambda r:r['details'].update(observationId=True),
            lambda r:r['details'].update(pendingKnown=0),lambda r:r['details'].update(pending=True),
            lambda r:r['details'].update(queueReturn=True),lambda r:r['details'].update(evaluatedMask=1),
            lambda r:r['details'].update(evaluationComplete=True),lambda r:r['details'].update(trueMask=1))
        for change in mutations:
            with self.subTest(mutation=mutations.index(change)):
                row=self.flow_event();change(row);self.write([self.event(),row])
                value,flow=self.capture_flow();self.assertEqual(value,original)
                self.assert_unknown(flow)
                if mutations.index(change) in (0,1,2,3,8):self.assertEqual(flow['errorCode'],1)

    def test_flow_requires_original_rich_scope_and_reports_absent_and_gaps(self):
        self.write([self.event()]);value,flow=self.capture_flow()
        self.assertTrue(value['known']);self.assert_unknown(flow);self.assertEqual(flow['errorCode'],2)
        self.write([self.flow_event()]);value,flow=self.capture_flow()
        self.assert_unknown(value);self.assert_unknown(flow);self.assertEqual(flow['errorCode'],1)
        self.write([self.event(),self.flow_event(2),self.flow_event(5,phase=5)])
        value,flow=self.capture_flow();self.assertTrue(flow['known']);self.assertEqual(flow['gapCount'],3)
        self.assertTrue(flow['gapObserved']);self.assertTrue(flow['eventCompletenessUnknown'])

    def test_flow_first_false_and_incomplete_prefix_are_distinct_numeric_observations(self):
        rows=[self.flow_event(phase=6,group=3),
            self.flow_event(2,phase=7,group=3,mask=15,true_mask=7,first=4,complete=True),
            self.flow_event(3,observation=2,phase=7,group=3,mask=3,true_mask=3)]
        self.write([self.event(),*rows]);_,flow=self.capture_flow();self.assertTrue(flow['known'])
        self.assertEqual(flow['rows'][1]['firstRejectId'],4)
        self.assertFalse(flow['rows'][2]['evaluationComplete'])
        self.assertEqual(flow['rows'][2]['firstRejectId'],0)
        for changes in (dict(evaluatedMask=5),dict(trueMask=16),dict(firstRejectId=3),
                        dict(evaluatedMask=7,trueMask=7,firstRejectId=0)):
            row=copy.deepcopy(rows[1]);row['details'].update(changes)
            self.write([self.event(),row]);value,bad=self.capture_flow()
            self.assertTrue(value['known']);self.assert_unknown(bad)

    def test_flow_budget_and_malformed_json_do_not_revoke_a_fixed_old_projection(self):
        self.write([self.event()]);original=self.capture()
        self.write([self.event(),self.flow_event()]);decode=self.smoke.json.loads;now=[0.]
        def decode_flow(raw,**kwargs):
            value=decode(raw,**kwargs)
            if value.get('event')=='suite.initialEditorFocusFlow':now[0]=2.
            return value
        with patch.object(self.smoke.time,'monotonic',side_effect=lambda:now[0]), \
                patch.object(self.smoke.json,'loads',decode_flow):
            value,flow=self.capture_flow()
        self.assertEqual(value,original);self.assert_unknown(flow);self.assertEqual(flow['errorCode'],5)
        self.write([self.event()],suffix=b'{"event":"suite.initialEditorFocusFlow","component":"host",bad}\n')
        value,flow=self.capture_flow();self.assertEqual(value,original);self.assert_unknown(flow)
        duplicate=(json.dumps(self.flow_event(),separators=(',',':')).replace(
            '"schemaVersion":1','"schemaVersion":1,"schemaVersion":1')+'\n').encode()
        self.write([self.event()],suffix=duplicate)
        value,flow=self.capture_flow();self.assertEqual(value,original);self.assert_unknown(flow)

    def test_flow_retired_projection_is_historical_and_never_exports_trace_or_text(self):
        self.write([self.event(),self.flow_event()]);self.retire()
        value,flow=self.capture_flow(retired=True)
        self.assertTrue(value['known']);self.assertTrue(flow['known'])
        self.assertTrue(flow['historicalIdentityOnly']);self.assertTrue(flow['retirementConfirmed'])
        def numeric(item):
            if type(item) is dict:return all(numeric(v) for v in item.values())
            if type(item) is list:return all(numeric(v) for v in item)
            return type(item) in (int,bool)
        self.assertTrue(numeric(flow))
        exported=json.dumps(flow)
        for forbidden in ('suite.initialEditorFocusFlow','observe',str(self.folder),'a'*32):
            self.assertNotIn(forbidden,exported)

    def test_flow_caller_joins_top_level_evidence_without_changing_primary_failure(self):
        self.write([self.event(),self.flow_event()]);boundary=Session(fail='open-escape')
        opening=copy.deepcopy(self.record)
        def open_session(record):
            boundary.open(record);record.update(copy.deepcopy(opening))
        self.session.open=open_session
        for name in ('ready','gesture','screenshot','view_roundtrip','hwp_launcher','finish'):
            setattr(self.session,name,getattr(boundary,name))
        def cleanup(record):self.retire(record);return True
        self.session.cleanup=cleanup
        record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:self.session)
        self.assertTrue(record['initialFocusTrace']['known']);self.assertTrue(record['initialFocusFlow']['known'])
        self.assertTrue(record['initialFocusFlowAfterRetirement']['historicalIdentityOnly'])
        self.assertEqual(record['initialFocusFlow']['rows'],record['initialFocusFlowAfterRetirement']['rows'])
        self.assertFalse(record['success']);self.assertTrue(record['cleanupConfirmed'])
        self.assertEqual((record['stage'],record['errorType']),('open-escape','AssertionError'))

    def test_flow_source_observers_preserve_getters_core_and_existing_logger(self):
        source=(E2E.parent/'shell/OfficeDocumentForm.cs').read_text()
        self.assertIn('new("suite.initialEditorFocusFlow")',source)
        import re
        available=source[source.index('private bool EditorFocusAvailable('):source.index('private void TryInitialEditorFocus()')]
        operands=re.findall(r'InitialFocusGate\(flow, (\d+), ([^\n]+?)\)',available)
        expected=['Environment.CurrentManagedThreadId == uiThreadId','attached','worker is not null',
            '!loading','!busy','!closing','!closeApproved','!IsDisposed','!Disposing',
            'IsHandleCreated','Enabled','Visible','!Modal','ActiveForm == this']
        self.assertEqual(operands,[(str(i),v) for i,v in enumerate(expected,1)])
        self.assertEqual(available.count(' &&'),13)
        queue=source[source.index('private void QueueInitialEditorFocus()'):source.index('private void TraceInitialActivation(')]
        operands=re.findall(r'InitialFocusQueueGate\(flow, (\d+), ([^\n]+?)\)',queue.replace('owned!.','owned.'))
        self.assertEqual(operands,[(str(i),v) for i,v in enumerate(
            ['!attached','loading','owned is null','!owned.InitialFocusPending','IsDisposed','Disposing','!IsHandleCreated'],1)])
        self.assertEqual(queue.count('BeginInvoke('),1)
        guard=queue[:queue.index('private sealed class InitialFocusFlow')]
        self.assertEqual(guard.count(' ||'),6)
        self.assertIn('return value;',source[source.index('private static bool InitialFocusGate('):])
        attach_guard='            if (!ReferenceEquals(editorFocus, initialFocusOwner) || !attached || IsDisposed || Disposing || !IsHandleCreated) return;\n'
        ready='            NativeWindowProperties.SetNativeMenuReady(Handle, true);'
        reviewed=attach_guard+'            // Activation may have finished before the retained focus owner existed.\n            QueueInitialEditorFocus();\n'+ready
        attach=source.split('private async Task AttachAsync()',1)[1].split('\n    private ',1)[0]
        self.assertEqual(attach.count(reviewed),1)
        self.assertEqual(source.count(reviewed),1)
        canonical=source.replace(reviewed,attach_guard+ready,1)
        for name,count in [('IsHandleCreated',21),('InitialFocusPending',9),('ActiveForm',3),('Visible',2),
                           ('Modal',1),('IsDisposed',22),('Disposing',18),('BeginInvoke',4),
                           ('QueueInitialEditorFocus',3),('TryInitialEditorFocus',2)]:
            self.assertEqual(len(re.findall(r'\b'+name+r'\b',canonical)),count,name)
        self.assertEqual(source.count('worker?.DiagnosticTraceId'),7)
        for forbidden in ('SetForegroundWindow(', 'AttachThreadInput(', 'SetFocus(', 'SetEditorFocus('):
            self.assertNotIn(forbidden,source)
        for name,digest in [('OwnedEditorFocus.cs','92c782419aa76412327b728df05496ac913aeb2eb2b0d7a7d3a82a6083bd3004'),
                            ('SaveDiagnosticsTrace.cs','a6260cfe63ca89762dff49237f4d07b1030a92022aff8ce5cc3cf8ce16232af2')]:
            self.assertEqual(hashlib.sha256((E2E.parent/'shell/Core'/name).read_bytes()).hexdigest(),digest)

    def test_pascal_case_snapshots_and_lower_case_envelope_are_numeric_only(self):
        self.write([self.event(),self.event('initial.queued',2),self.event('initial.activation',3)])
        value=self.capture()
        self.assertTrue(value['known']);self.assertEqual(value['errorCode'],0)
        self.assertEqual([row['stageCode'] for row in value['rows']],[1,2,3])
        self.assertEqual(value['rows'][0]['reasonCode'],4)
        self.assertFalse(value['rows'][0]['contextInherited'])
        self.assertTrue(value['rows'][1]['contextInherited'])
        self.assertEqual(value['rows'][0]['before']['Shell'],dict(Pid=77,CreationTime=100,Alive=True))
        def numeric(item):
            if type(item) is dict: return all(numeric(child) for child in item.values())
            if type(item) is list: return all(numeric(child) for child in item)
            return type(item) in (int,bool)
        self.assertTrue(numeric(value),'Trace output must contain only fixed keys and numbers/booleans')
        exported=json.dumps(value)
        for forbidden in ('initialPending','suite.editorFocus','synthetic class',str(self.folder),'a'*32):
            self.assertNotIn(forbidden,exported)

    def test_before_missing_queue_does_not_establish_a_new_context(self):
        self.write([self.event('initial.queued')]);self.assert_unknown(self.capture())

    def test_activation_observed_before_initial_waits_for_original_snapshot_context(self):
        self.write([self.activation_observed(),self.event(sequence=2)])
        value=self.capture();self.assertTrue(value['known'])
        row=value['rows'][0]
        self.assertEqual(row['stageCode'],4);self.assertEqual(row['sourceCode'],1)
        self.assertTrue(row['contextDeferred']);self.assertTrue(row['contextInherited'])
        self.assertFalse(row['resultPresent']);self.assertFalse(row['attempted']);self.assertFalse(row['verified'])
        self.assertTrue(value['eventCompletenessUnknown']);self.assertFalse(value['acceptanceEligible'])

    def test_activation_observed_alone_never_synthesizes_an_initial_context(self):
        self.write([self.activation_observed()]);self.assert_unknown(self.capture())
        self.write([self.activation_observed(),self.event('initial.activation',2)])
        self.assert_unknown(self.capture())

    def test_activation_observed_supports_fixed_ingress_and_queue_reject_enums_only(self):
        for source in (1,2,3,4,5):
            self.write([self.event(),self.activation_observed(2,source=source,mask=2)])
            value=self.capture();self.assertTrue(value['known'])
            self.assertEqual(value['rows'][1]['rejectBitmask'],2)
        for source,mask in ((0,0),(6,0),(1,512),(1,-1),(True,0),(1,True)):
            self.write([self.event(),self.activation_observed(2,source=source,mask=mask)])
            self.assert_unknown(self.capture())

    def test_activation_owner_changed_and_wrong_receiver_remain_numeric_diagnostics(self):
        self.write([self.event(),self.activation_observed(2,source=2,mask=128|8|256,
            receiver=99,owner_same=False,pending=False)])
        value=self.capture();self.assertTrue(value['known'])
        row=value['rows'][1]
        self.assertEqual(row['receivedHwnd'],99);self.assertFalse(row['ownerSame'])
        self.assertFalse(row['pending']);self.assertFalse(row['verified'])

    def test_activation_observed_binding_and_boolean_mask_disagreement_are_unknown(self):
        changes=(lambda row:row['details'].update(originalFormHwnd=99),
            lambda row:row['details'].update(originalPanelHwnd=99),
            lambda row:row['details'].update(pendingBefore=False),
            lambda row:row['details'].update(ownerSame=False),
            lambda row:row['details'].update(pending=False),
            lambda row:row['details'].update(receivedHwnd=99),
            lambda row:row['details'].update(rejectBitmask=64),
            lambda row:row['details'].update(text='synthetic forbidden field'))
        for change in changes:
            row=self.activation_observed(2);change(row)
            self.write([self.event(),row]);self.assert_unknown(self.capture())

    def test_activation_observed_joins_managed_to_initial_and_native_to_snapshot_separately(self):
        first=self.event(sequence=2);first['managedThreadId']=101
        observed=self.activation_observed();observed['managedThreadId']=101
        self.write([observed,first]);value=self.capture();self.assertTrue(value['known'])
        self.assertEqual(value['scope']['shellThreadId'],9)
        self.assertEqual(value['rows'][0]['managedThreadId'],101)
        observed['managedThreadId']=9
        self.write([observed,first]);self.assert_unknown(self.capture())

    def test_activation_observed_worker_trace_and_sequence_still_join_original_scope(self):
        for key,value in (('processId',78),('workerProcessId',100),('traceId','b'*32),('sequence',1)):
            row=self.activation_observed(2);row[key]=value
            self.write([self.event(),row]);self.assert_unknown(self.capture())

    def test_activation_observed_exports_only_closed_numbers_and_keeps_gap_unknown(self):
        self.write([self.activation_observed(2),self.event(sequence=4)])
        value=self.capture();self.assertTrue(value['known'])
        self.assertTrue(value['gapObserved']);self.assertEqual(value['gapCount'],2)
        self.assertTrue(value['eventCompletenessUnknown'])
        exported=json.dumps(value)
        for text in ('initial.activationObserved','suite.editorFocus',str(self.folder),'a'*32):
            self.assertNotIn(text,exported)

    def test_foreign_or_recycled_snapshot_generations_are_not_admitted(self):
        for component,key in (('Shell','Pid'),('Shell','CreationTime'),('Engine','Pid'),('Engine','CreationTime'),
                              ('Form','Hwnd'),('Panel','Parent'),('Child','ThreadId')):
            with self.subTest(component=component,key=key):
                row=self.event();row['details']['result']['Before'][component][key]+=1
                self.write([row]);self.assert_unknown(self.capture())

    def test_after_snapshot_is_joined_to_the_same_original_binding(self):
        row=self.event(reason='editorFocused');row['details']['result'].update(Verified=True,Attempted=True,After=self.snapshot())
        self.write([row]);self.assertTrue(self.capture()['known'])
        row['details']['result']['After']['Engine']['CreationTime']+=1
        self.write([row]);self.assert_unknown(self.capture())

    def test_queue_worker_trace_and_physical_sequence_cannot_change(self):
        for key,change in (('workerProcessId',100),('traceId','b'*32),('processId',78),('sequence',1),('sequence',0)):
            with self.subTest(key=key,change=change):
                queue=self.event('initial.queued',2);queue[key]=change
                self.write([self.event(),queue]);self.assert_unknown(self.capture())

    def test_failed_csharp_writes_may_leave_gaps_in_increasing_sequences(self):
        self.write([self.event(sequence=2),self.event('initial.queued',5)])
        value=self.capture();self.assertTrue(value['known'])
        self.assertEqual([row['sequence'] for row in value['rows']],[2,5])
        self.assertTrue(value.get('gapObserved',False),'Dropped C# writes must stay explicit')
        self.assertEqual(value['gapCount'],3)
        self.assertTrue(value['eventCompletenessUnknown'])
        self.assertFalse(value['acceptanceEligible'])

    def test_snapshot_visibility_and_readiness_changes_do_not_change_its_identity(self):
        first=self.event();later=self.event('initial.activation',2)
        later['details']['result']['Before']['Panel']['Enabled']=False
        later['details']['result']['Before']['Form']['Visible']=False
        self.write([first,later]);value=self.capture();self.assertTrue(value['known'])
        self.assertFalse(value['rows'][1]['before']['Panel']['Enabled'])

    def test_append_during_parsing_returns_unknown_instead_of_a_partial_success(self):
        self.write([self.event()]);decode=self.smoke.json.loads
        def append(raw,**kwargs):
            result=decode(raw,**kwargs)
            with self.path.open('ab') as stream: stream.write(b'synthetic concurrent append\n')
            return result
        with patch.object(self.smoke.json,'loads',side_effect=append):
            self.assert_unknown(self.capture())

    def test_other_case_or_original_popen_handle_is_unknown(self):
        self.write([self.event()])
        self.session.process.opengeul_evidence_case='native-menu-calc';self.assert_unknown(self.capture())
        self.session.process.opengeul_evidence_case='native-menu-writer'
        self.session.process._handle=778;self.assert_unknown(self.capture())

    def test_unknown_stage_reason_extra_field_and_noninteger_number_are_not_exported(self):
        changes=(lambda row:row.update(stage='synthetic unknown stage'),
            lambda row:row['details']['result'].update(Reason='synthetic unknown reason'),
            lambda row:row.update(body='synthetic forbidden body'),
            lambda row:row.update(sequence=True),
            lambda row:row['details']['result']['Before'].update(GuiFlags=1.5))
        for change in changes:
            row=self.event();change(row);self.write([row]);self.assert_unknown(self.capture())

    def test_partial_duplicate_json_and_nonfinite_numbers_are_unknown(self):
        valid=json.dumps(self.event(),separators=(',',':')).encode()
        for raw in (valid[:-1]+b'\n',valid,valid.replace(b'"sequence":1',b'"sequence":1,"sequence":1')+b'\n',
                    valid.replace(b'"GuiFlags":0',b'"GuiFlags":NaN')+b'\n'):
            self.path.write_bytes(raw);self.assert_unknown(self.capture())

    def test_only_the_exact_serializer_prefix_is_parsed(self):
        row=self.event();valid=json.dumps(row,separators=(',',':')).encode()+b'\n'
        self.path.write_bytes(b'synthetic unstructured line\n '+valid)
        self.assert_unknown(self.capture())
        self.path.write_bytes(b'synthetic unstructured line\n'+valid)
        self.assertTrue(self.capture()['known'])

    def test_regular_file_without_hardlinks_symlinks_or_parent_alias_is_required(self):
        self.write([self.event()]);other=self.folder/'synthetic-original.log';self.path.rename(other)
        try: self.path.symlink_to(other)
        except (OSError,NotImplementedError): self.skipTest('Filesystem symlinks unavailable')
        self.assert_unknown(self.capture());self.path.unlink()
        try: os.link(other,self.path)
        except OSError: self.skipTest('Filesystem hardlinks unavailable')
        self.assert_unknown(self.capture())

    def test_size_line_row_and_budget_bounds_return_unknown(self):
        self.path.write_bytes(b'x'*(2*1024*1024+1));self.assert_unknown(self.capture())
        self.path.write_bytes(b'x'*(64*1024+1)+b'\n');self.assert_unknown(self.capture())
        self.write([self.event(sequence=i+1) for i in range(129)]);self.assert_unknown(self.capture())
        self.write([self.event()])
        with patch.object(self.smoke.time,'monotonic',side_effect=[0.,2.]):
            self.assert_unknown(self.capture())

    def test_finally_keeps_both_capture_errors_separate_from_cleanup_and_primary_failure(self):
        boundary=Session(fail='open-escape');calls=[]
        def capture(session,record,**options):
            calls.append('retired' if options.get('retired') else 'live')
            raise RuntimeError('synthetic private capture failure')
        cleanup=boundary.cleanup
        boundary.cleanup=lambda record:calls.append('cleanup') or cleanup(record)
        with patch.object(self.smoke,'capture_initial_focus_trace',capture,create=True):
            record=self.smoke.run_case(self.folder,self.folder,self.folder,'writer',session_factory=lambda *args:boundary)
        self.assertEqual(calls,['live','cleanup','retired'])
        self.assertEqual(record['errorType'],'AssertionError');self.assertEqual(record['stage'],'open-escape')
        self.assertTrue(record['cleanupConfirmed']);self.assertFalse(record['success'])
        self.assert_unknown(record['initialFocusTrace'])
        self.assert_unknown(record['initialFocusTraceAfterRetirement'])
