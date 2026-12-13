"""Synthetic live-prefix ports; no Windows processes or printing are started."""
import copy
import importlib
import json
import os
import subprocess
import tempfile
from types import SimpleNamespace as NS
from unittest import mock
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
api=importlib.import_module('paired_print_live_prefix')


class FakePort:
    def __init__(self,check,now):
        self.check=check;self.now=now;self.calls=[];self.closed=[]
        self.rows={1:200,2:1,9:2};self.values={101:(1,101,258,0,0x8664,1),
            102:(2,102,258,0,0x8664,1),109:(9,109,258,0,0x8664,1)}
        self.expire_open=False;self.expire_snapshot=False;self.deny=False;self.cleanup=True
    def identity(self,handle):self.calls.append(('identity',handle));return self.values[handle]
    def open(self,pid):
        self.calls.append(('open',pid))
        if self.deny:raise api.ApiFailure(1,5)
        if self.expire_open:self.now[0]=3.1
        return 109
    def snapshot(self,wanted):
        self.calls.append(('snapshot',tuple(wanted)))
        if self.expire_snapshot:self.now[0]=3.1
        return {pid:self.rows[pid] for pid in wanted if pid in self.rows},3
    def close(self,handle):self.closed.append(handle);return self.cleanup


class LivePrefixTests(unittest.TestCase):
    def setUp(self):
        self.now=[1.];self.port=FakePort(lambda:None,self.now)
        self.held={'rootPid':1,'rootBirth':101,'rootHandle':101,'parentPid':2,'parentBirth':102,
                   'parentHandle':102,'targetPid':9,'session':1,'machine':0x8664}
    def observe(self):
        return api.observe(self.held,started=1.,deadline=3.,clock=lambda:self.now[0],
                           factory=lambda check:self.port)
    def test_new_generation_and_fresh_parent_snapshots_do_not_adopt_the_pid(self):
        row=self.observe()
        self.assertEqual(row['complete'],1)
        self.assertEqual((row['targetBirth'],row['snapshotsComplete'],row['parentMatches']),(109,2,2))
        self.assertEqual(self.port.closed,[109])
        self.assertEqual([x for x in self.port.calls if x[0]=='open'],[('open',9)])
        self.assertEqual((row['generationQualified'],row['lateAdoption'],row['acceptanceEligible'],
                          row['originalCensusGenerationProved'],row['loadedCodeIntegrityProved']),(0,0,0,0,0))
        self.assertEqual((row['imagePathMatchesKnown'],row['imageFileMatchesKnown']),(-1,-1))
        self.assertEqual((row['wallClockHardBounded'],row['nonAtomic']),(0,1))
    def test_exit_capture_uses_original_two_second_deadline_across_binary_boundary(self):
        for start in (254.001,254.004):
            with self.subTest(start=start):
                self.setUp();self.now[0]=start
                self.assertNotEqual((start+2)-start,2)
                lease,error,_=self.context(exit_phase=True)
                api.observe_live_failure(lease,error,2)
                row=error.pairedLivePrefix['observation']
                self.assertEqual((error.code,row['complete'],row['budgetMs']),(15,1,2000))
                self.assertEqual((row['originalCensusGenerationProved'],row['lateAdoption'],row['acceptanceEligible']),(0,0,0))
                self.assertEqual(self.port.closed,[109])
    def test_noncanonical_deadlines_cannot_start_queries(self):
        import math
        for start,deadline in ((2.**-52,math.nextafter(2.,math.inf)),
                               (1.,math.nextafter(3.,0.)),(1.,math.nextafter(3.,math.inf)),
                               (float(2**54+4),float(2**54+8))):
            with self.subTest(start=start,deadline=deadline):
                self.setUp()
                row=api.observe(self.held,started=start,deadline=deadline,clock=lambda:start,
                                factory=lambda check:self.port)
                self.assertEqual((row['failureCode'],row['complete'],self.port.calls),(1,0,[]))
    def test_expired_entry_has_no_api_calls(self):
        self.now[0]=3.
        row=self.observe()
        self.assertEqual((row['expired'],row['complete']),(1,0))
        self.assertEqual(self.port.calls,[])
    def test_handle_acquired_just_before_expiry_is_closed_and_result_not_published(self):
        self.port.expire_open=True
        row=self.observe()
        self.assertEqual((row['expired'],row['targetBirth'],row['complete']),(1,0,0))
        self.assertEqual(self.port.closed,[109])
        self.assertEqual([x[0] for x in self.port.calls],['identity','identity','open'])
    def test_late_snapshot_result_is_unknown_and_no_more_query_is_started(self):
        self.port.expire_snapshot=True
        row=self.observe()
        self.assertEqual((row['expired'],row['snapshotsComplete'],row['complete']),(1,0,0))
        self.assertEqual(sum(x[0]=='snapshot' for x in self.port.calls),1)
        self.assertEqual(self.port.closed,[109])
    def test_reuse_exited_parent_wrong_arch_session_or_ppid_remain_unknown(self):
        for case in range(6):
            self.setUp()
            if case==0:self.port.values[101]=(1,999,258,0,0x8664,1)
            elif case==1:self.port.values[102]=(2,102,0,0,0x8664,1)
            elif case==2:self.port.values[109]=(9,99,258,0,0x8664,1)
            elif case==3:self.port.values[109]=(9,109,258,0,0xaa64,1)
            elif case==4:self.port.values[109]=(9,109,258,0,0x8664,2)
            else:self.port.rows[9]=77
            with self.subTest(case=case):self.assertEqual(self.observe()['complete'],0)
    def test_denied_and_failed_cleanup_cannot_be_complete(self):
        self.port.deny=True
        row=self.observe();self.assertEqual(row['failureCode'],3);self.assertEqual(self.port.closed,[])
        self.setUp();self.port.cleanup=False
        row=self.observe();self.assertEqual((row['complete'],row['cleanupSucceeded']),(0,0))

    def context(self,*,exit_phase=False):
        from paired_print_contract import Rejected
        census=dict(schemaVersion=1,diagnosticOnly=True,acceptanceEligible=False,rootPid=1,
            originalRootCreationFileTime=101,sealed=exit_phase,requireLiveRoot=True,snapshotCount=3,
            knownCount=2,guardUnexpectedCount=1,rootSnapshotReachableCount=1,
            rows=[dict(pid=9,parentPid=2,executableRoleCode=0)])
        error=Rejected(15);error.pairedCensusObservation=census
        error.pairedFailureBinding=('a'*40,17,1);error.pairedRole=1;error.pairedFailureCase=1
        handles={1:dict(handle=101,creation=101),2:dict(handle=102,creation=102)}
        bound=dict(nativeMachine=0x8664,processMachine=0)
        original={pid:(100+pid,False,dict(creation=100+pid,session=1),bound)for pid in (1,2)}
        lease=NS(handles=handles,root_pid=1,probe=NS(handles=original))
        renderer=dict(roleCode=1,harnessSourceCommit='a'*40,harnessRunId=17,harnessRunAttempt=1)
        observer=api.LiveObserver(renderer,1,clock=lambda:self.now[0],factory=lambda check:self.port)
        lease._live_observer=observer
        return lease,error,observer
    def test_one_shot_is_caller_owned_and_old_census_generation_stays_unknown(self):
        lease,error,observer=self.context()
        api.observe_live_failure(lease,error,1)
        count=len(self.port.calls)
        api.observe_live_failure(lease,error,1)
        self.assertEqual(len(self.port.calls),count)
        self.assertTrue(observer.used)
        self.assertEqual(error.pairedLivePrefix['observation']['complete'],1)
        self.assertEqual(error.pairedLivePrefix['observation']['originalCensusGenerationProved'],0)
    def test_ineligible_or_retirement_census_starts_no_query(self):
        for case in range(4):
            self.setUp();lease,error,observer=self.context()
            if case==0:error.pairedCensusObservation['requireLiveRoot']=False
            elif case==1:error.pairedCensusObservation['guardUnexpectedCount']=2
            elif case==2:error.pairedCensusObservation['rows'][0]['parentPid']=777
            else:error.pairedCensusObservation['originalRootCreationFileTime']=999
            api.observe_live_failure(lease,error,1)
            self.assertEqual(self.port.calls,[])
            self.assertFalse(hasattr(error,'pairedLivePrefix'))
    def packet(self):
        lease,error,_=self.context();api.observe_live_failure(lease,error,1)
        from paired_print_failure_sidecar import build_sidecar,encode_sidecar
        from paired_print_run import project_failure
        return error,api.encode(error.pairedLivePrefix),encode_sidecar(build_sidecar(error,project_failure(error)))
    def test_closed_file_binds_original_failure_and_refuses_partial_denied_or_mixed_scope(self):
        error,raw,original=self.packet()
        value=api.validate(raw,original,'a'*40,17,1)
        self.assertLessEqual(len(raw),4096)
        with tempfile.TemporaryDirectory()as directory:
            path=Path(directory)/'live.json';api.write_failure(error,path=path)
            self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(FileExistsError):api.write_failure(error,path=path)
        for case in range(8):
            changed=copy.deepcopy(value)
            if case==0:changed['sourceWords'][0]+=1
            elif case==1:changed['roleCode']=2
            elif case==2:changed['caseCode']=6
            elif case==3:changed['observation']['rootBirth']+=1
            elif case==4:changed['observation']['parentPid']=1
            elif case==5:changed['observation'].update(complete=0,failureCode=3,apiCode=1,win32Error=5)
            elif case==6:changed['observation']['loadedCodeIntegrityProved']=1
            else:changed['private']='unrelated'
            with self.subTest(case=case),self.assertRaises(ValueError):
                api.validate(json.dumps(changed,sort_keys=True,separators=(',',':')).encode(),original,'a'*40,17,1)
        for changed in (raw+b' ',raw.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1')):
            with self.assertRaises(ValueError):api.validate(changed,original,'a'*40,17,1)
    def test_cached_live_transfer_keeps_original_error_and_schema(self):
        error,raw,original=self.packet()
        primary=ValueError('SYNTHETIC-PRIVATE')
        api.copy_failure(error,primary)
        self.assertEqual(api.encode(primary.pairedLivePrefix),raw)
        self.assertNotIn(b'SYNTHETIC',raw)
        self.assertNotIn(b'handle',raw.lower())
        from paired_print_failure_sidecar import validate_sidecar
        self.assertEqual(validate_sidecar(original,'a'*40,17,1)['failure']['errorCode'],15)

    def test_complete_prefix_rejects_api_stage_and_generation_contradictions(self):
        _,raw,original=self.packet();value=json.loads(raw)
        changes=[{'apiCode':1},{'win32Error':5},{'apiCode':10},{'stageCode':0},{'stageCode':8},
                 {'parentBirth':100},{'targetBirth':101},
                 {'parentPid':1,'parentBirth':102}]
        from paired_print_failure_sidecar import encode_sidecar
        for case,change in enumerate(changes):
            changed=copy.deepcopy(value);changed['observation'].update(change)
            prior=json.loads(original)
            if 'parentPid'in change:prior['failure']['censusObservation']['rows'][0]['parentPid']=change['parentPid']
            prior=encode_sidecar(prior)
            candidate=json.dumps(changed,sort_keys=True,separators=(',',':')).encode('ascii')
            with self.subTest(case=case,entry=1),self.assertRaises(ValueError):api.encode(changed)
            with self.subTest(case=case,entry=2),self.assertRaises(ValueError):
                api.validate(candidate,prior,'a'*40,17,1)

    def test_exit_prefix_with_another_original_primary_is_local_only(self):
        lease,error,_=self.context(exit_phase=True);api.observe_live_failure(lease,error,2)
        primary=ValueError('SYNTHETIC-PRIVATE');api.copy_failure(error,primary)
        for key in ('pairedCensusObservation','pairedFailureBinding','pairedRole','pairedFailureCase'):
            setattr(primary,key,getattr(error,key))
        from paired_print_failure_sidecar import build_sidecar,encode_sidecar,validate_sidecar
        from paired_print_run import project_failure
        original=encode_sidecar(build_sidecar(primary,project_failure(primary)))
        self.assertEqual(validate_sidecar(original,'a'*40,17,1)['failure']['errorCode'],0)
        self.assertEqual(primary.pairedLivePrefix['phaseCode'],2)
        with tempfile.TemporaryDirectory()as directory:
            path=Path(directory)/'local.json';api.write_failure(primary,path=path)
            self.assertEqual(path.read_bytes(),api.encode(primary.pairedLivePrefix))
        with self.assertRaises(ValueError):api.validate(api.encode(primary.pairedLivePrefix),original,'a'*40,17,1)



    def test_actual_validator_entrypoint_admits_only_matching_fixed_numeric_files(self):
        error,raw,original=self.packet()
        with tempfile.TemporaryDirectory()as directory:
            folder=Path(directory)
            (folder/'paired-print-live-prefix.numeric.json').write_bytes(raw)
            (folder/'paired-print-failure.numeric.json').write_bytes(original)
            env={'PATH':str(Path(sys.executable).parent)+os.pathsep+os.defpath,
                 'PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1','TEMP':str(folder),'TMP':str(folder)}
            for key in ('SystemRoot','WINDIR'):
                value=os.environ.get(key)
                if value is not None:env[key]=value
            for source,code in (('a'*40,0),('b'*40,1)):
                with tempfile.TemporaryFile()as output:
                    result=subprocess.run([sys.executable,'-B',str(ROOT/'paired_print_live_prefix.py'),
                        '--expected-source',source,'--expected-run','17','--expected-attempt','1'],cwd=folder,
                        env=env,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.DEVNULL,timeout=10)
                    self.assertLessEqual(output.tell(),512);output.seek(0);body=output.read(513)
                self.assertEqual(result.returncode,code)
                self.assertEqual(json.loads(body),dict(admitted=code==0,qualification=False,errorCode=code))
    def test_cleanup_delay_does_not_publish_a_two_second_complete_claim(self):
        original=self.port.close
        def delayed(handle):self.now[0]=3.1;return original(handle)
        self.port.close=delayed
        row=self.observe()
        self.assertEqual((row['complete'],row['expired'],row['cleanupSucceeded']),(0,1,1))
        self.assertEqual(self.port.closed,[109])
    def test_late_failed_api_result_is_not_published_as_a_timely_error(self):
        def late(pid):
            self.port.calls.append(('open',pid));self.now[0]=3.1
            raise api.ApiFailure(1,5)
        self.port.open=late
        row=self.observe()
        self.assertEqual((row['complete'],row['expired'],row['apiCode'],row['win32Error']),(0,1,0,0))
        self.assertEqual(self.port.closed,[])
        self.assertEqual([x[0]for x in self.port.calls],['identity','identity','open'])
    def test_generation_change_after_fresh_snapshots_is_not_success(self):
        original=self.port.snapshot
        def changed(wanted):
            value=original(wanted)
            if sum(x[0]=='snapshot'for x in self.port.calls)==2:self.port.values[102]=(2,999,258,0,0x8664,1)
            return value
        self.port.snapshot=changed
        row=self.observe()
        self.assertEqual((row['complete'],row['failureCode'],row['snapshotsComplete']),(0,4,2))
        self.assertEqual(self.port.closed,[109])


class LeaseLiveHookTests(unittest.TestCase):
    def fixture(self):
        import test_paired_retained_cohort as base
        case=base.RetainedCohortTests('test_root_popen_handle_is_not_reopened_or_closed');case.setUp()
        case.runtime['nativeArchitecture'].update(processMachine=0,nativeMachine=0x8664)
        for row in case.runtime['webview2Native']['processes']:row.update(processMachine=0,nativeMachine=0x8664)
        now=[1.];port=FakePort(lambda:None,now)
        port.values[99]=port.values.pop(101);port.values[1002]=port.values.pop(102)
        renderer=dict(roleCode=1,harnessSourceCommit='a'*40,harnessRunId=17,harnessRunAttempt=1)
        observer=api.LiveObserver(renderer,1,clock=lambda:now[0],factory=lambda check:port)
        return case,observer,port
    def test_constructor_observes_before_cleanup_without_adoption_or_original_handle_close(self):
        case,observer,port=self.fixture()
        case.focus.rows.append(dict(processId=9,parentProcessId=2,executableName='SYNTHETIC-PRIVATE'))
        with self.assertRaises(case.lease.__globals__['api'].Rejected) as caught:
            case.lease(live_observer=observer)
        self.assertEqual(caught.exception.code,15)
        self.assertEqual(caught.exception.pairedLivePrefix['phaseCode'],1)
        self.assertEqual(caught.exception.pairedLivePrefix['observation']['complete'],1)
        self.assertEqual(port.closed,[109])
        self.assertNotIn(99,case.focus.kernel.closed)
        self.assertNotIn(9,[pid for _,_,pid in case.focus.kernel.opened])
    def test_exit_observes_once_and_retirement_starts_no_live_query(self):
        case,observer,port=self.fixture();lease=case.lease(live_observer=observer,clock=lambda:1.)
        self.addCleanup(lease.close)
        self.assertFalse(observer.used)
        case.focus.rows.append(dict(processId=9,parentProcessId=2,executableName='SYNTHETIC-PRIVATE'))
        self.assertFalse(lease.__exit__(None,None,None))
        error=lease.checkpoint_error;self.assertEqual(error.pairedLivePrefix['phaseCode'],2)
        count=len(port.calls);case.stopped()
        with self.assertRaises(type(error))as caught:lease.wait_retired()
        self.assertIs(caught.exception,error)
        self.assertEqual(len(port.calls),count)
        self.assertNotIn(9,lease.handles)
    def test_direct_retirement_census_never_calls_the_optional_live_hook(self):
        case,observer,port=self.fixture();lease=case.lease(live_observer=observer)
        self.addCleanup(lease.close)
        case.focus.rows.append(dict(processId=9,parentProcessId=2,executableName='SYNTHETIC-PRIVATE'))
        with self.assertRaises(ValueError):lease._census(require_live_root=False)
        self.assertFalse(observer.used);self.assertEqual(port.calls,[])


class NativePortTests(unittest.TestCase):
    class Function:
        def __init__(self,call):self.call=call
        def __call__(self,*args):return self.call(*args)
    def kernel(self,now,*,expire=False,incomplete=False):
        calls=[];closed=[];error=[0];index=[0];rows=[(1,200),(2,1),(9,2)]
        def take(rights,pid):
            calls.append(('snapshot',rights,pid))
            if expire:now[0]=3.1
            return 701
        def write(pointer):
            pointer._obj.pid,pointer._obj.parent=rows[index[0]]
            return 1
        def first(handle,pointer):calls.append(('first',handle));return write(pointer)
        def next_row(handle,pointer):
            calls.append(('next',handle));index[0]+=1
            if index[0]==len(rows):error[0]=5 if incomplete else 18;return 0
            return write(pointer)
        def times(handle,made,*rest):made._obj.low=109;made._obj.high=0;return 1
        def architecture(handle,process,native):process._obj.value=0;native._obj.value=0x8664;return 1
        def session(pid,value):value._obj.value=1;return 1
        functions=dict(OpenProcess=lambda rights,inherit,pid:calls.append(('open',rights,inherit,pid))or 109,
            GetProcessId=lambda handle:9,GetProcessTimes=times,WaitForSingleObject=lambda *args:258,
            IsWow64Process2=architecture,ProcessIdToSessionId=session,CreateToolhelp32Snapshot=take,
            Process32FirstW=first,Process32NextW=next_row,CloseHandle=lambda handle:closed.append(handle)or 1)
        return NS(**{k:self.Function(v)for k,v in functions.items()}),calls,closed,error
    def test_typed_port_has_exact_limited_rights_and_no_name_or_image_query(self):
        now=[1.];kernel,calls,closed,error=self.kernel(now)
        with mock.patch.object(api.C,'WinDLL',return_value=kernel,create=True),mock.patch.object(api.C,'get_last_error',lambda:error[0],create=True):
            native=api.NativeApi(lambda:None)
            self.assertEqual(native.open(9),109)
            self.assertEqual(native.identity(109),(9,109,258,0,0x8664,1))
            self.assertEqual(native.snapshot({1,2,9}),({1:200,2:1,9:2},3))
        self.assertEqual(calls[0],('open',0x101000,False,9))
        self.assertEqual(closed,[701])
        self.assertEqual(len(kernel.GetProcessTimes.argtypes),5)
        self.assertEqual(api.C.sizeof(api._Entry),568)
        source=(ROOT/'paired_print_live_prefix.py').read_text()
        for prohibited in ('QueryFullProcessImageName','TerminateProcess','SetForegroundWindow','environ','subprocess','window_text'):
            self.assertNotIn(prohibited,source)
    def test_snapshot_acquisition_expiry_closes_own_handle_before_any_enumeration(self):
        now=[1.];kernel,calls,closed,error=self.kernel(now,expire=True)
        def check():
            if now[0]>=3.:raise api._Stop(2)
        with mock.patch.object(api.C,'WinDLL',return_value=kernel,create=True):
            native=api.NativeApi(check)
            with self.assertRaises(api._Stop):native.snapshot({1,2,9})
        self.assertEqual(calls,[('snapshot',2,0)])
        self.assertEqual(closed,[701])
    def test_snapshot_requires_complete_error_no_more_files_and_closes_on_error(self):
        now=[1.];kernel,calls,closed,error=self.kernel(now,incomplete=True)
        with mock.patch.object(api.C,'WinDLL',return_value=kernel,create=True),mock.patch.object(api.C,'get_last_error',lambda:error[0],create=True):
            native=api.NativeApi(lambda:None)
            with self.assertRaises(api.ApiFailure)as caught:native.snapshot({1,2,9})
        self.assertEqual((caught.exception.api,caught.exception.error),(9,5))
        self.assertEqual(closed,[701])


if __name__=='__main__':unittest.main()
