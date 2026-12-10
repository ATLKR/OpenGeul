"""Synthetic native replies never substitute for readiness or original focus."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e')); sys.path.insert(0, str(ROOT/'tests'))
import test_korean_ime_readiness as readiness_fixture
import test_native_tsf_protocol as wire_fixture


class AdapterContractTests(unittest.TestCase):
    def setUp(self):
        path = ROOT/'e2e/native_tsf_profile_adapter.py'
        self.assertTrue(path.is_file(), 'Native TSF parent adapter is missing')
        spec = importlib.util.spec_from_file_location('tested_tsf_adapter', path)
        self.adapter = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.adapter)
        source = readiness_fixture.KoreanImeReadinessTests
        source.setUpClass(); fixture = source(); fixture.setUp()
        self.readiness, self.binding = fixture.record, fixture.binding
        self.request, self.response = wire_fixture.request(), wire_fixture.response()
        self.request['machine'] = self.response['machine'] = 0x8664
        self.focus = {'layout': 0x04120412}
        profile = self.readiness['profile']
        for prefix, text in (('clsid', profile['providerClsid']), ('profile', profile['profileGuid'])):
            self.response.update({prefix+str(i): word for i, word in enumerate(wire_fixture.p.guid_words(text))})

    def accept(self, **changes):
        options = dict(request=self.request, worker_pid=300, worker_created=1300,
            before=self.focus, readiness=self.readiness, binding=self.binding, now_tick=6100)
        options.update(changes)
        response = options.pop('response', self.response)
        return self.adapter.require_active_reply(response, **options)

    def test_actual_guid_hkl_and_cleanup_ack_are_preserved_without_readiness_promotion(self):
        profile = self.accept()
        self.assertEqual(profile['layout'], self.response['layout'])
        self.assertEqual(profile['profileLayout'], 0)
        self.assertEqual(profile['providerClsidWords'], [self.response['clsid'+str(i)] for i in range(4)])
        self.assertEqual(profile['profileGuidWords'], [self.response['profile'+str(i)] for i in range(4)])
        self.assertIs(profile['sourceQualified'], False)
        self.assertEqual(self.readiness['profileScope'], 'current-user configured; target HWND/thread unverified')
        self.assertFalse(self.readiness['productInputVerified'])

    def test_same_language_but_another_full_hkl_is_not_the_original_input_thread(self):
        with self.assertRaises(self.adapter.TsfProfileError): self.accept(before={'layout':0x12340412})

    def test_missing_partial_stale_foreign_or_failed_native_and_cleanup_results_reject(self):
        for key, value in (('nativeAck',0),('rootCreated',1),('focusThreadCreated',1201),
                ('nonce1',2),('workerCreated',1),('workerPid',1),('callbackTid',1),('activeHresult',-1),
                ('preChecked',0),('postChecked',0),('hookRemoved',0),('cleanupAck',0),('clsid0',1),('profile0',1)):
            with self.subTest(key=key):
                row = copy.deepcopy(self.response); row[key] = value
                with self.assertRaises(ValueError): self.accept(response=row)

    def test_expired_ack_and_another_actual_worker_generation_reject(self):
        for options in ({'now_tick':35000}, {'worker_created':1301}, {'worker_pid':301}):
            with self.subTest(fields=tuple(options)), self.assertRaises(ValueError): self.accept(**options)

    def test_readiness_must_keep_the_exact_hwp_source_architecture_and_registered_component(self):
        for change in ('source','signature','registry','scope','provider','machine'):
            row = copy.deepcopy(self.readiness)
            if change == 'source': row['source']['job'] = 'office-suite'
            elif change == 'signature': row['profile']['component']['signatureStatus'] = 'NotSigned'
            elif change == 'registry': row['profile']['registryView'] = 'Registry32'
            elif change == 'scope': row['productInputVerified'] = True
            elif change == 'provider': row['profile']['providerClsid'] = '{00000000-0000-0000-0000-000000000000}'
            else: row['profile']['component']['machine'] = 0xaa64
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.adapter.require_registered_readiness(row, self.binding)

    def failure_record(self):
        row=self.adapter.failure_observation_empty()
        row.update(stageCode=7,failureCode=7,request=dict(self.request),workerPid=300,
            workerCreated=1300,workerExitCodeKnown=1,workerExitCode=1,workerExitBeforeCleanup=1,
            responseAttempted=1,response=dict(self.response),responseObservedTick=6100,
            parentCleanupAttempted=1,parentCleanupCompleted=1)
        return row

    def test_failure_formatter_rechecks_all_request_echoes_worker_generation_and_cached_time(self):
        baseline=self.failure_record()
        mutations=[('response',key,baseline['response'][key]+1) for key in wire_fixture.p.REQUEST_FIELDS]
        mutations += [('response','workerPid',301),('response','workerCreated',1301),
            ('response','workerTid',self.request['focusTid']),('response','finishedTick',0),
            (None,'responseObservedTick',35000)]
        for target,key,value in mutations:
            row=copy.deepcopy(baseline)
            (row[target] if target else row)[key]=value
            with self.subTest(field=key),self.assertRaises((ValueError,self.adapter.TsfProfileError)):
                self.adapter.profile_failure_packet(row,phase=2)

    def test_failure_formatter_is_closed_typed_and_never_qualifies_a_native_success(self):
        row=self.failure_record()
        packet=json.loads(self.adapter.profile_failure_packet(row,phase=2))
        self.assertEqual(set(packet['nativeResponse']),set(wire_fixture.p.RESPONSE_FIELDS))
        self.assertEqual((packet['sourceQualified'],packet['acceptanceEligible']),(0,0))
        for mutation in ({'schemaVersion':True},{'workerExitCodeKnown':True},{'workerExitCode':2**32},
                {'responseAttempted':0},{'parentCleanupFailureCode':2},{'private':'SYNTHETIC_PRIVATE'}):
            bad={**row,**mutation}
            with self.subTest(fields=tuple(mutation)),self.assertRaises(self.adapter.TsfProfileError):
                self.adapter.profile_failure_packet(bad,phase=2)
        for phase in (True,0,3):
            with self.subTest(phase=phase),self.assertRaises(self.adapter.TsfProfileError):
                self.adapter.profile_failure_packet(row,phase=phase)

    def test_maximum_numeric_response_either_fits_or_is_replaced_by_an_unknown_prefix(self):
        row=self.failure_record();request=row['request']
        request.update(rootCreated=2**64-3,focusCreated=2**64-2,focusThreadCreated=2**64-1,
            rootHwnd=2**64-1,focusHwnd=2**64-1,nonce0=2**64-1,nonce1=2**64-1,
            startedTick=2**64-30002,deadlineTick=2**64-2)
        row['response'].update(request);row['response'].update(finishedTick=2**64-4,
            workerCreated=2**64-1,layout=2**64-1,profileLayout=2**64-1)
        row.update(workerCreated=2**64-1,responseObservedTick=2**64-3)
        raw=self.adapter.profile_failure_packet(row,phase=2);packet=json.loads(raw)
        self.assertLessEqual(len(raw),4096)
        self.assertEqual(bool(packet['knownMask']&4),bool(packet['nativeResponse']))
        self.assertEqual((packet['sourceQualified'],packet['acceptanceEligible']),(0,0))


class RuntimeBoundaryTests(unittest.TestCase):
    def setUp(self):
        AdapterContractTests.setUp(self)
        self.events = []; self.clock = 1.; self.spawned = []; self.native = None
        self.focus = dict(root=2**40+1, rootPid=100, focus=2**40+2,
            focusPid=200, focusTid=201, layout=0x04120412)
        binding = {key:value for key, value in self.binding.items() if key != 'architecture'}
        self.keyboard = SimpleNamespace(source_root=ROOT, binding=binding,
            runtime={'nativeArchitecture':{'architecture':'x64'}}, root_record={'tid':101},
            processes={100:{'creation':1000},200:{'creation':1100}})
        self.ready_count = 0; self.changed_focus = False; self.wait_fault = False; self.kill_fault = False
        self.expire_after_wait = False; self.response_mutation = {}; self.recheck_fault = False
        self.exitcode = 0
        self.nonce_counter = 0
        self.raw_response = None; self.close_thread_fault = False
        def ready(**options):
            self.events.append('ready'); self.ready_count += 1
            self.assertEqual(options, {'language':0x0412})
            return {**self.focus, 'focusTid':202} if self.changed_focus and self.ready_count > 1 else dict(self.focus)
        self.keyboard.ready = ready
        self.subject = self.adapter.NativeTsfProfileAdapter(self.keyboard,
            receipt_path='.work/native-tsf-profile/x64/build-receipt.json',
            native_python='/synthetic/python.exe', readiness_path='evidence/korean-ime-readiness/readiness.json')
        self.prepared = dict(nativePython='/synthetic/python.exe', worker='/synthetic/worker.py', dll='/synthetic/profile.dll',
            receipt={'library':{'sha256':'1'*64}})
        self.actual_budget = self.adapter.Budget

    def contexts(self):
        from contextlib import ExitStack
        stack = ExitStack(); world = self
        class Runtime:
            def __init__(self, budget):
                self.budget = budget; self.now = 5000
                self.kernel = SimpleNamespace(GetTickCount64=lambda: self.now)
                world.native = self
            def tick(self): self.budget.check(); return self.now
            def hold_thread(self, tid, pid):
                self.budget.check(); world.events.append('hold-thread')
                world.assertEqual((tid,pid),(201,200)); return 77,1200
            def check_thread(self, *args):
                self.budget.check(); world.events.append('check-thread')
                world.assertEqual(args,(77,201,200,1200))
                if world.recheck_fault: raise RuntimeError('SYNTHETIC_THREAD_CHANGED')
            def worker_created(self, child):
                self.budget.check(); world.events.append('worker-generation'); return 1300
            def close_thread(self, handle):
                world.events.append('close-thread'); world.assertEqual(handle,77)
                if world.close_thread_fault:raise RuntimeError('SYNTHETIC_CLOSE_FAILED')
        class Child:
            def __init__(self, argv, **options):
                world.events.append('spawn'); self.pid=300; self.returncode=None; self.waited=0
                self._handle=SimpleNamespace(Close=lambda:world.events.append('close-worker-handle'))
                world.spawned.append(self)
                world.assertEqual(argv,[world.prepared['nativePython'],'-I','-B','-X','utf8',
                    world.prepared['worker'],world.prepared['dll']])
                world.assertEqual(options['stderr'],world.adapter.subprocess.DEVNULL)
                world.assertIs(options['close_fds'],True)
                world.assertEqual(set(options['env']),set())
                request=wire_fixture.p.decode_request(options['stdin'].read(),now_tick=5000)
                response=wire_fixture.response();response.update(request)
                for prefix,text in (('clsid',world.readiness['profile']['providerClsid']),
                                    ('profile',world.readiness['profile']['profileGuid'])):
                    response.update({prefix+str(i):word for i,word in enumerate(wire_fixture.p.guid_words(text))})
                response.update(world.response_mutation)
                raw=wire_fixture.p.encode_response(response) if world.raw_response is None else world.raw_response
                options['stdout'].write(raw);options['stdout'].flush()
            def wait(self, *, timeout):
                self.waited+=1;world.events.append('wait')
                world.assertGreater(timeout,0);world.assertLessEqual(timeout,30)
                if world.wait_fault and self.waited==1:
                    raise world.adapter.subprocess.TimeoutExpired('synthetic',timeout)
                self.returncode=world.exitcode;world.native.now=6100
                if world.expire_after_wait:world.clock=31.
                return 0
            def kill(self):
                world.events.append('kill-own-worker')
                if world.kill_fault:raise RuntimeError('SYNTHETIC_KILL_FAILED')
        stack.enter_context(patch.object(self.adapter,'Budget',lambda:self.actual_budget(clock=lambda:self.clock)))
        stack.enter_context(patch.object(self.adapter,'WindowsRuntime',Runtime))
        stack.enter_context(patch.object(self.adapter.subprocess,'Popen',Child))
        stack.enter_context(patch.object(self.adapter,'worker_environment',return_value={}))
        def nonce(bits):
            self.assertEqual(bits,128); self.nonce_counter += 1
            return (1 << 100)+self.nonce_counter
        stack.enter_context(patch.object(self.adapter.secrets,'randbits',nonce))
        stack.enter_context(patch.object(self.subject,'prepared',side_effect=lambda check:(check(),self.prepared)[1]))
        stack.enter_context(patch.object(self.subject,'registered',side_effect=lambda check:(check(),self.readiness)[1]))
        stack.enter_context(patch.object(self.subject,'component',side_effect=lambda row,check:check()))
        actual_remove=self.adapter.shutil.rmtree
        def remove(directory):
            self.events.append('remove-private-files')
            self.assertTrue(all(child.returncode is not None for child in self.spawned))
            return actual_remove(directory)
        stack.enter_context(patch.object(self.adapter.shutil,'rmtree',remove))
        return stack

    def test_transport_runs_actual_adapter_body_and_keeps_volatile_ack_out_of_profile_identity(self):
        with self.contexts():
            first=self.subject.active_profile();second=self.subject.active_profile()
        self.assertEqual(first['profile'],second['profile'])
        self.assertNotEqual(first['nativeObservation']['nonce0'],second['nativeObservation']['nonce0'])
        self.assertNotIn('nativeObservation',first['profile'])
        self.assertEqual(self.ready_count,4);self.assertIsNone(self.subject.pending_worker)
        self.assertIsNone(self.subject.pending_thread);self.assertIsNone(self.subject.pending_directory)
        self.assertEqual(self.events.count('close-thread'),2);self.assertEqual(self.events.count('close-worker-handle'),2)

    def test_worker_timeout_retires_original_worker_before_removing_private_files(self):
        self.wait_fault=True
        with self.contexts(),self.assertRaises(self.adapter.subprocess.TimeoutExpired):self.subject.active_profile()
        self.assertLess(self.events.index('kill-own-worker'),self.events.index('remove-private-files'))
        self.assertIn('close-thread',self.events);self.assertIn('close-worker-handle',self.events)
        self.assertEqual(self.ready_count,1)

    def test_worker_exit_without_native_cleanup_proof_cannot_authorize_a_later_query(self):
        self.exitcode=1
        with self.contexts():
            with self.assertRaises(RuntimeError):self.subject.active_profile()
            count=len(self.spawned);ready_count=self.ready_count
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.active_profile()
        self.assertEqual(len(self.spawned),count)
        self.assertEqual(self.ready_count,ready_count)
        self.assertIsNone(self.subject.pending_worker);self.assertIsNone(self.subject.pending_thread)

    def test_another_adapter_cannot_requery_the_same_unproved_root_generation(self):
        self.exitcode=1
        with self.contexts(),self.assertRaises(RuntimeError):self.subject.active_profile()
        self.subject=self.adapter.NativeTsfProfileAdapter(self.keyboard,
            receipt_path='.work/native-tsf-profile/x64/build-receipt.json',
            native_python='/synthetic/python.exe',readiness_path='evidence/korean-ime-readiness/readiness.json')
        count=len(self.spawned)
        with self.contexts(),self.assertRaises(self.adapter.TsfProfileError):self.subject.active_profile()
        self.assertEqual(len(self.spawned),count)

    def test_failed_retirement_keeps_original_worker_and_directory_without_skipping_thread_close(self):
        self.wait_fault=self.kill_fault=True
        with self.contexts(),self.assertRaises(self.adapter.subprocess.TimeoutExpired):self.subject.active_profile()
        self.assertIs(self.subject.pending_worker,self.spawned[0]);self.assertIn('close-thread',self.events)
        self.assertNotIn('remove-private-files',self.events)
        self.assertIsNotNone(self.subject.pending_directory)
        directory=self.subject.pending_directory
        # Test-only retirement of the synthetic object; never a real process.
        self.spawned[0].returncode=0
        import shutil
        shutil.rmtree(directory)
        with self.assertRaises(self.adapter.TsfProfileError):self.subject.active_profile()

    def test_expiry_prevents_any_further_response_or_target_focus_queries(self):
        self.expire_after_wait=True
        with self.contexts(),self.assertRaises(self.adapter.TsfProfileError):self.subject.active_profile()
        self.assertEqual(self.ready_count,1);self.assertNotIn('check-thread',self.events)
        self.assertIn('close-thread',self.events)

    def test_changed_focus_thread_or_native_identity_never_accepts_the_ack(self):
        for kind in ('focus','thread','ack'):
            self.setUp()
            self.changed_focus=kind=='focus';self.recheck_fault=kind=='thread'
            if kind=='ack':self.response_mutation={'nativeAck':0}
            with self.subTest(kind=kind),self.contexts(),self.assertRaises((ValueError,RuntimeError)):
                self.subject.active_profile()
            self.assertIn('close-thread',self.events);self.assertIn('remove-private-files',self.events)

    def test_relative_workflow_paths_are_source_bound_before_any_worker_can_start(self):
        self.assertEqual(self.subject.receipt_path,ROOT/'.work/native-tsf-profile/x64/build-receipt.json')
        self.assertEqual(self.subject.readiness_path,ROOT/'evidence/korean-ime-readiness/readiness.json')
        with self.assertRaises(self.adapter.build.BuildError):
            self.adapter.NativeTsfProfileAdapter(self.keyboard,receipt_path='../foreign.json',
                native_python='/synthetic/python.exe',readiness_path='evidence/readiness.json')

    def test_worker_environment_cannot_copy_iterate_or_request_secrets(self):
        class Synthetic:
            def get(self,name):
                if name not in self.adapter.WORKER_ENV_NAMES:raise AssertionError('Unexpected environment name')
                return 'synthetic'
            def __iter__(self):raise AssertionError('No environment iteration')
            def copy(self):raise AssertionError('No environment copy')
        environment=Synthetic();environment.adapter=self.adapter
        with patch.object(self.adapter.os,'environ',environment):
            result=self.adapter.worker_environment()
        self.assertEqual(set(result),set(self.adapter.WORKER_ENV_NAMES))

    def test_native_thread_and_worker_handle_abi_preserves_generation_and_high_handles(self):
        import ctypes as C
        self.assertEqual(C.sizeof(self.adapter._FileTime),8)
        self.assertEqual(self.adapter._FileTime.high.offset,4)
        thread=2**40+77;worker=2**40+88;seen=[];creation=2**40+1200
        H,U,B,F=C.c_void_p,C.c_uint32,C.c_int32,C.POINTER(self.adapter._FileTime)
        def times(handle,created,*unused):
            seen.append(('time',handle));created.contents.low=creation & 0xffffffff
            created.contents.high=creation >> 32;return 1
        def opened(rights,inherit,tid):
            seen.append(('open',rights,inherit,tid));return thread
        functions={
            'GetTickCount64':C.CFUNCTYPE(C.c_uint64)(lambda:2**40+5000),
            'OpenThread':C.CFUNCTYPE(H,U,B,U)(opened),
            'GetThreadId':C.CFUNCTYPE(U,H)(lambda handle:201),
            'GetProcessIdOfThread':C.CFUNCTYPE(U,H)(lambda handle:200),
            'GetProcessId':C.CFUNCTYPE(U,H)(lambda handle:300),
            'GetThreadTimes':C.CFUNCTYPE(B,H,F,F,F,F)(times),
            'GetProcessTimes':C.CFUNCTYPE(B,H,F,F,F,F)(times),
            'WaitForSingleObject':C.CFUNCTYPE(U,H,U)(lambda handle,timeout:258),
            'CloseHandle':C.CFUNCTYPE(B,H)(lambda handle:seen.append(('close',handle)) or 1),
        }
        with patch.object(self.adapter.os,'name','nt'), \
                patch.object(self.adapter.C,'WinDLL',lambda *a,**k:SimpleNamespace(**functions),create=True):
            native=self.adapter.WindowsRuntime(SimpleNamespace(check=lambda:None))
            held,birth=native.hold_thread(201,200)
            self.assertEqual((held,birth),(thread,creation))
            self.assertEqual(native.worker_created(SimpleNamespace(pid=300,_handle=worker)),creation)
            native.close_thread(thread)
        self.assertIn(('open',0x100800,0,201),seen)
        self.assertIn(('time',thread),seen);self.assertIn(('time',worker),seen)
        self.assertIn(('close',thread),seen)

    def test_thread_acquisition_expiring_after_native_return_still_closes_that_exact_handle(self):
        seen=[];expired=[False];handle=2**40+77
        class Function:
            def __init__(self,callback):self.callback=callback
            def __call__(self,*arguments):return self.callback(*arguments)
        def opened(*unused):expired[0]=True;return handle
        def check():
            if expired[0]:raise self.adapter.TsfProfileError(12)
        names=('GetTickCount64','OpenThread','GetThreadId','GetProcessIdOfThread','GetProcessId',
            'GetThreadTimes','GetProcessTimes','WaitForSingleObject','CloseHandle')
        functions={name:Function(lambda *a:1) for name in names}
        functions['OpenThread']=Function(opened)
        functions['CloseHandle']=Function(lambda value:seen.append(value) or 1)
        with patch.object(self.adapter.os,'name','nt'), \
                patch.object(self.adapter.C,'WinDLL',lambda *a,**k:SimpleNamespace(**functions),create=True):
            native=self.adapter.WindowsRuntime(SimpleNamespace(check=check))
            with self.assertRaises(self.adapter.TsfProfileError):native.hold_thread(201,200)
        self.assertEqual(seen,[handle])

    def observe_failure(self):
        token=object();self.subject._failure_observation=(token,None)
        with self.contexts(),self.assertRaises(BaseException) as caught:self.subject.active_profile()
        pending=self.subject._failure_observation
        self.assertIs(pending[0],token);self.assertIsNotNone(pending[1])
        raw=self.adapter.profile_failure_packet(pending[1],phase=2)
        self.assertLessEqual(len(raw),4096)
        packet=json.loads(raw)
        self.assertEqual(packet['phaseCode'],2)
        self.assertEqual((packet['sourceQualified'],packet['acceptanceEligible']),(0,0))
        return packet,caught.exception

    def test_nonzero_exit_keeps_bound_native_failure_response_but_still_fails(self):
        self.exitcode=1;self.response_mutation={'status':5,'nativeAck':0,'nativeStatus':-1,
            'win32ApiCode':1,'win32ErrorKnown':1,'win32Error':5}
        packet,error=self.observe_failure()
        self.assertIsInstance(error,self.adapter.TsfProfileError);self.assertEqual(error.code,7)
        self.assertEqual(packet['knownMask'],15)
        self.assertEqual(packet['workerExitCode'],1)
        self.assertEqual(packet['nativeResponse']['status'],5)
        self.assertEqual(packet['nativeResponse']['workerPid'],300)
        self.assertEqual(tuple(packet['nativeResponse'][key] for key in
            ('win32ApiCode','win32ErrorKnown','win32Error')),(1,1,5))
        self.assertEqual(packet['parentCleanupCompleted'],1)

    def test_malformed_missing_and_foreign_responses_leave_only_the_closed_prefix(self):
        for kind in ('malformed','missing','foreign'):
            self.setUp();self.exitcode=1
            if kind=='malformed':self.raw_response=b'SYNTHETIC_PRIVATE_DETAIL'
            elif kind=='missing':self.raw_response=b''
            else:self.response_mutation={'nonce0':123}
            with self.subTest(kind=kind):
                packet,error=self.observe_failure()
                self.assertEqual(error.code,7);self.assertEqual(packet['knownMask'],11)
                self.assertEqual(packet['nativeResponse'],{})
                self.assertEqual(packet['responseReasonCode'],2 if kind=='foreign' else 1)
                self.assertNotIn('PRIVATE',json.dumps(packet))

    def test_expiry_retains_cached_exit_without_reading_the_response_or_target_again(self):
        self.exitcode=1;self.expire_after_wait=True
        packet,error=self.observe_failure()
        self.assertEqual(error.code,12)
        self.assertEqual(packet['responseAttempted'],0);self.assertEqual(packet['nativeResponse'],{})
        self.assertEqual(packet['workerExitCode'],1)
        self.assertEqual(self.ready_count,1);self.assertNotIn('check-thread',self.events)

    def test_parent_cleanup_failure_is_observed_without_changing_native_success_to_case_success(self):
        self.close_thread_fault=True
        packet,error=self.observe_failure()
        self.assertIsInstance(error,RuntimeError)
        self.assertEqual(packet['stageCode'],11)
        self.assertEqual(packet['parentCleanupCompleted'],0)
        self.assertEqual(packet['parentCleanupFailureCode'],2)
        self.assertEqual(packet['nativeResponse']['nativeAck'],1)
        self.assertTrue(self.subject.unusable)

    def test_a_rejected_repeat_gets_a_fresh_unknown_prefix_not_the_previous_reply(self):
        self.exitcode=1
        first,_=self.observe_failure()
        self.assertEqual(first['knownMask'],15)
        second,_=self.observe_failure()
        self.assertEqual(second['knownMask'],0);self.assertEqual(second['nativeResponse'],{})


if __name__ == '__main__': unittest.main()
