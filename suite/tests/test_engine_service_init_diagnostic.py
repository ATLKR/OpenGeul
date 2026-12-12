"""Service boundary observations never qualify product or factory behavior."""
import importlib
import hashlib
import io
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
import tempfile
import ctypes
import os
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'e2e'))


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.m=importlib.import_module('engine_service_init_diagnostic')

    def case(self,code=6,**changes):
        row=self.m.empty_case(code)
        row.update(immediateJobKnown=1,immediateJobMatched=1,operationCode=10,intentMask=31,attemptKnownMask=31,attemptedMask=31,returnedMask=31,
            generationBeforeMask=7,generationAfterMask=7,interfaceKnown=1,
            interfacePresent=1,engineErrorsKnown=1,engineRetired=1,engineGraceful=1)
        row.update(changes)
        return row

    def run_cases(self,rows=None,retire=None,verify=None,finalize=None,run_id=48912246768):
        events=[];now=[100.]
        binding=dict(sourceWords=[1]*5,runtimeWords=[2]*8,run=run_id)
        def launch(code,action,recovery):
            events.append(('launch',code,action,recovery))
            return NS()
        def retirement(actor,action,recovery):
            events.append(('retire',action,recovery))
            return retire or dict(deathProved=True,forced=False,timedOut=False,
                exitCode=0,handlesReleased=True,errors=[])
        def read(code):return self.case(code,**(rows or {}).get(code,{}))
        def check():
            events.append(('verify',))
            if verify:verify(events)
        def finish():
            events.append(('finalize',))
            if finalize:finalize()
        result=self.m.collect(binding,launch=launch,retire=retirement,
            read_case=read,verify=check,finalize=finish,clock=lambda:now[0])
        return result,events

    def test_public_report_accepts_real_ci_run_id_and_full_uint64_domain(self):
        for run_id in (48912246768,2**64-1):
            report,_=self.run_cases(run_id=run_id)
            self.assertIs(report,self.m.validate_report(report))
        unknown=self.m.base_report()
        self.assertIs(unknown,self.m.validate_report(unknown))

    def test_public_run_id_rejects_bool_overflow_and_inconsistent_zero(self):
        for run_id in (-1,2**64,True,False,1.5,'48912246768',0):
            report,_=self.run_cases(run_id=run_id)
            with self.subTest(kind=type(run_id).__name__),self.assertRaises(self.m.Rejected):
                self.m.validate_report(report)

    def test_run_id_domain_does_not_expand_time_or_code_limits(self):
        for field in ('caseLimitSeconds','cleanupReserveSeconds','stopCode'):
            report,_=self.run_cases()
            report[field]=601
            with self.subTest(field=field),self.assertRaises(self.m.Rejected):
                self.m.validate_report(report)

    def test_fixed_order_single_deadline_and_no_qualification(self):
        result,events=self.run_cases()
        launches=[e for e in events if e[0]=='launch']
        self.assertEqual([6,1,4,5],[e[1]for e in launches])
        self.assertTrue(all(e[2:]==(127.,130.)for e in launches))
        self.assertEqual(4,len(result['cases']))
        self.assertEqual(1,result['observationCompleted'])
        self.assertEqual((0,0,0),(result['acceptanceEligible'],result['sourceQualified'],result['guiVerified']))
        self.assertNotIn('argv',json.dumps(result))

    def test_whole_runtime_drift_at_final_check_keeps_all_observations_unqualified(self):
        def drift():raise self.m.Rejected(16)
        result,events=self.run_cases(finalize=drift)
        self.assertEqual(4,len(result['cases']))
        self.assertEqual((0,0,16),(result['observationCompleted'],result['fullRuntimeAfterMatched'],result['stopCode']))
        self.assertEqual(1,sum(event[0]=='finalize'for event in events))
        self.assertEqual(0,result['bindingStable'])

    def test_base_positive_or_qi_absence_prevents_later_launches(self):
        for change in ({'primaryErrorCode':1},{'interfacePresent':0,'primaryErrorCode':11},
                       {'engineGraceful':0},{'returnedMask':27}):
            result,events=self.run_cases(rows={6:change})
            self.assertEqual([6],[e[1]for e in events if e[0]=='launch'])
            self.assertEqual(0,result['observationCompleted'])

    def test_known_rpc_failure_continues_only_after_proved_retirement(self):
        result,events=self.run_cases(rows={1:{'primaryErrorCode':1,'returnedMask':24,
            'attemptedMask':25,'intentMask':25,'attemptKnownMask':25,'generationBeforeMask':1,'generationAfterMask':0,'interfaceKnown':0,'interfacePresent':0,
            'engineGraceful':0,'componentErrorCode':1}})
        self.assertEqual(4,len([e for e in events if e[0]=='launch']))
        self.assertEqual(1,result['observationCompleted'])
        self.assertEqual(1,result['cases'][1]['primaryErrorCode'])
        self.assertEqual(0,result['acceptanceEligible'])

    def test_timeout_forced_or_unknown_retirement_stops_even_with_result(self):
        for change in ({'timedOut':True},{'forced':True},{'deathProved':False},
                       {'handlesReleased':False},{'errors':['synthetic']},{'exitCode':1}):
            retirement=dict(deathProved=True,forced=False,timedOut=False,exitCode=0,handlesReleased=True,errors=[])
            retirement.update(change)
            result,events=self.run_cases(retire=retirement)
            self.assertEqual([6],[e[1]for e in events if e[0]=='launch'])
            self.assertEqual(0,result['observationCompleted'])
            self.assertNotIn('synthetic',json.dumps(result))

    def test_timeout_retains_only_the_last_numeric_intent_prefix(self):
        retirement=dict(deathProved=True,forced=True,timedOut=True,exitCode=1,handlesReleased=True,errors=[])
        partial=dict(operationCode=5,intentMask=1,attemptKnownMask=0,attemptedMask=0,returnedMask=0,
            generationBeforeMask=1,generationAfterMask=0,interfaceKnown=0,interfacePresent=0,
            engineRetired=0,engineGraceful=0,engineErrorsKnown=0)
        result,events=self.run_cases(rows={6:partial},retire=retirement)
        self.assertEqual(1,len(result['cases']))
        self.assertEqual(5,result['cases'][0]['operationCode'])
        self.assertEqual(0,result['actors'][0]['caseRecordFinal'])
        self.assertEqual(1,result['actors'][0]['terminationRequested'])
        self.assertEqual(2,result['actors'][0]['timedOutCode'])
        self.assertEqual(0,result['observationCompleted'])
        self.assertEqual([6],[event[1]for event in events if event[0]=='launch'])

    def test_source_drift_after_retirement_prevents_next_case(self):
        def verify(events):
            if sum(e[0]=='verify'for e in events)==2:raise self.m.Rejected(15)
        result,events=self.run_cases(verify=verify)
        self.assertEqual([6],[e[1]for e in events if e[0]=='launch'])
        self.assertEqual(15,result['stopCode'])
        self.assertEqual(0,result['bindingStable'])

    def test_generation_drift_unknown_error_and_partial_result_stop(self):
        for change in ({'primaryErrorCode':14},{'primaryErrorCode':99},
                       {'engineRetired':0},{'operationCode':7}):
            result,events=self.run_cases(rows={1:change})
            self.assertEqual([6,1],[e[1]for e in events if e[0]=='launch'])
            self.assertEqual(0,result['observationCompleted'])

    def test_closed_schema_rejects_strings_bool_and_extra_values(self):
        for change in ({'primaryErrorCode':'DisposedException'},{'interfaceKnown':True},
                       {'raw':'synthetic'},{'returnedMask':32},{'moduleCode':2},{'primaryErrorCode':98}):
            row=self.case();row.update(change)
            with self.assertRaises(self.m.Rejected):self.m.validate_case(row,6)

    def test_environment_reads_only_explicit_names_and_does_not_copy(self):
        class OnlyGet:
            def __init__(self):self.names=[]
            def get(self,name):
                self.names.append(name)
                return {'PATH':'synthetic-path','SystemRoot':'synthetic-root'}.get(name)
            def copy(self):raise AssertionError('Environment copy')
            def __iter__(self):raise AssertionError('Environment iteration')
        observed=OnlyGet();actual=self.m.child_environment(observed)
        self.assertEqual(set(self.m.ENV_NAMES),set(observed.names))
        self.assertEqual({'PATH':'synthetic-path','SystemRoot':'synthetic-root',
            'PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1'},actual)
        self.assertNotIn('GH_TOKEN',actual)

    def test_slow_setup_journal_cannot_start_engine_or_lease_after_deadline(self):
        for stage in (2,3):
            calls=[];expired=[False]
            engine=NS(start=lambda:calls.append('start'),acquire_fixture_lifetime=lambda:calls.append('lease'),
                cleanup=lambda:calls.append('cleanup'),cleanup_evidence={'errors':[]})
            def check():
                if expired[0]:raise self.m.Rejected(13)
            def emit(row):
                if row['operationCode']==stage:expired[0]=True
            with patch.object(self.m,'retired_engine',return_value=1):
                row=self.m.observe(engine,6,emit,check=check,containment=lambda:True)
            with self.subTest(stage=stage):
                self.assertEqual(['cleanup']if stage==2 else['start','cleanup'],calls)
                self.assertEqual(13,row['primaryErrorCode'])

    def test_slow_intent_journal_cannot_start_a_late_rpc(self):
        calls=[];expired=[False]
        image='C:\\owned\\Office\\program\\soffice.bin'
        engine=NS(start=lambda:None,acquire_fixture_lifetime=lambda:None,
            cleanup=lambda:None,fixture_lifetime=NS(require_active=lambda:None),
            cleanup_evidence={'expectedEngineImage':image,'errors':[]},
            _capture_members=lambda phase:[dict(image=image,alive=True,pid=1,creationTime=2,handleValue=3)],
            service=lambda name:calls.append('service'),uno=NS())
        def check():
            if expired[0]:raise self.m.Rejected(13)
        def emit(row):
            if row['operationCode']==5:expired[0]=True
        native=NS(UI_MODULE_SERVICES={'private:factory/sdatabase':'synthetic-service'})
        with patch.dict(sys.modules,{'native':native}),patch.object(self.m,'retired_engine',return_value=1):
            row=self.m.observe(engine,6,emit,check=check,containment=lambda:True)
        self.assertEqual([],calls)
        self.assertEqual(13,row['primaryErrorCode'])
        self.assertEqual(0,row['attemptedMask']&1)
        self.assertEqual(1,row['attemptKnownMask']&1)

    def observe_case(self,*,absent=False,init_error=None,dispose_error=None,drift=False,engine_errors=None):
        calls=[];rows=[];created=[False]
        image='C:\\owned\\Office\\program\\soffice.bin'
        class Document:
            def queryInterface(inner,kind):
                calls.append('loadable-qi'if kind.endswith('XLoadable')else'component-qi')
                return None if absent and kind.endswith('XLoadable')else inner
            def initNew(inner):
                calls.append('init')
                if init_error is not None:raise init_error
            def dispose(inner):
                calls.append('dispose')
                if dispose_error is not None:raise dispose_error
        document=Document()
        def create(name):created[0]=True;calls.append('create');return document
        def members(phase):
            return [dict(image=image,alive=True,pid=1,creationTime=3 if drift and created[0]else 2,handleValue=3)]
        engine=NS(start=lambda:calls.append('start'),acquire_fixture_lifetime=lambda:calls.append('lease'),
            cleanup=lambda:calls.append('engine-cleanup'),fixture_lifetime=NS(require_active=lambda:None),
            cleanup_evidence={'expectedEngineImage':image,'gracefulQualified':not engine_errors,'errors':engine_errors or[]},
            _capture_members=members,service=create,uno=NS(getTypeByName=lambda name:name),
            close_document=lambda doc:calls.append('close'))
        native=NS(UI_MODULE_SERVICES={'private:factory/sdatabase':'synthetic-service'})
        with patch.dict(sys.modules,{'native':native}),patch.object(self.m,'retired_engine',return_value=1):
            row=self.m.observe(engine,6,rows.append,containment=lambda:True)
        return row,calls,rows

    def test_observer_calls_each_boundary_once_on_the_same_new_component(self):
        row,calls,rows=self.observe_case()
        self.assertEqual(['start','lease','create','loadable-qi','init','close','engine-cleanup'],calls)
        self.assertEqual(0,row['primaryErrorCode'])
        self.assertEqual((31,31,31),(row['intentMask'],row['attemptKnownMask'],row['returnedMask']))
        self.assertEqual((7,7),(row['generationBeforeMask'],row['generationAfterMask']))
        self.assertLessEqual(len(rows),20)
        self.assertTrue(all(self.m.validate_case(item,6)is item for item in rows))
        self.assertNotIn('synthetic-service',json.dumps(rows))

    def test_qi_absence_never_calls_init_and_disposes_the_uninitialized_component(self):
        row,calls,_=self.observe_case(absent=True)
        self.assertNotIn('init',calls)
        self.assertEqual(1,calls.count('dispose'))
        self.assertEqual((1,0),(row['interfaceKnown'],row['interfacePresent']))
        self.assertEqual(11,row['primaryErrorCode'])

    def test_rpc_exception_is_not_replaced_by_component_cleanup_failure(self):
        class DisposedException(Exception):pass
        class IOException(Exception):pass
        row,calls,_=self.observe_case(init_error=DisposedException(),dispose_error=IOException())
        self.assertEqual((1,2),(row['primaryErrorCode'],row['componentErrorCode']))
        self.assertEqual(1,row['engineRetired'])
        self.assertEqual(1,calls.count('init'))
        self.assertEqual(1,calls.count('dispose'))

    def test_generation_drift_retains_the_returned_component_for_owned_disposal(self):
        row,calls,_=self.observe_case(drift=True)
        self.assertEqual(14,row['primaryErrorCode'])
        self.assertNotIn('loadable-qi',calls)
        self.assertEqual(1,calls.count('dispose'))
        self.assertEqual(0,row['generationAfterMask'])

    def test_immediate_job_uses_existing_query_for_kill_on_close_and_self_only(self):
        actor=importlib.import_module('calc_failure_actor')
        for flags,pids,success,used in ((0x2000,[123],True,True),(0,[123],True,True),
            (0x2000,[123,456],True,True),(0x2000,[123],False,True),(0x2000,[123],True,False)):
            calls=[]
            def query(job,kind,out,size,length):
                calls.append((job,kind));out._obj.basic.flags=flags
                length._obj.value=size if used else 0
                return success
            api=NS(query_job=query,job_pids=lambda job:pids)
            with patch.object(actor,'native_module',return_value=NS(ProcessDiagnosticsApi=lambda:api)), \
                 patch.object(self.m.os,'getpid',return_value=123):
                if not success or not used:
                    with self.assertRaises(self.m.Rejected):self.m.immediate_job()
                else:self.assertEqual(flags==0x2000 and pids==[123],self.m.immediate_job())
            self.assertEqual([(0,9)],calls)

    def test_child_job_mismatch_or_unknown_never_starts_engine(self):
        for returns,raises,known in ((False,None,1),(None,OSError(),0)):
            calls=[];rows=[]
            engine=NS(start=lambda:calls.append('start'),cleanup=lambda:None,cleanup_evidence={'errors':[]})
            def containment():
                if raises is not None:raise raises
                return returns
            with patch.object(self.m,'retired_engine',return_value=1):
                row=self.m.observe(engine,6,rows.append,containment=containment)
            self.assertEqual([],calls)
            self.assertEqual(known,row['immediateJobKnown'])
            self.assertEqual(0,row['immediateJobMatched'])
            self.assertNotEqual(0,row['primaryErrorCode'])

    def test_admission_failure_keeps_a_closed_nonqualifying_public_receipt(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);(root/'.work').mkdir()
            with patch.object(self.m,'ROOT',root),patch.object(self.m.sys,'platform','win32'), \
                 patch.object(self.m,'admission',side_effect=self.m.Rejected(16)):
                result=self.m.controller('1'*40,123)
            original=json.loads((root/'.work/suite-engine-service-init-public/receipt.numeric.json').read_text())
            self.assertEqual(result,original)
            self.assertEqual(16,original['stopCode'])
            self.assertEqual(0,original['bindingVerified'])
            self.assertEqual([],original['cases'])
            self.assertEqual(0,original['acceptanceEligible'])

    def test_complete_bu_phase_allows_false_safe_to_continue_but_never_incomplete_owners(self):
        class ReachedQualification(Exception):pass
        keys=('applicable','setupCompleted','bControllerReturned','uControllerReturned',
            'bSummaryValidated','uSummaryValidated','bQuiescent','uQuiescent','ownedQuiescenceVerified')
        report={key:True for key in keys};report.update(diagnosticIncomplete=False,safeToContinue=False)
        fake=NS(context=lambda source,run:None,layout=lambda run:{},
            state_for=lambda paths,source,run:{'report':report},adapter=lambda paths,arm:Path('/owned/U'),
            read_json=lambda path:(_ for _ in()).throw(ReachedQualification()))
        with patch.object(self.m,'branding_module',return_value=fake),patch.object(self.m,'checkout'):
            with self.assertRaises(ReachedQualification):self.m.admission('1'*40,123)
            for key in keys+('diagnosticIncomplete',):
                old=report[key];report[key]=not old
                with self.subTest(code=keys.index(key)if key in keys else 9),self.assertRaises(self.m.Rejected):
                    self.m.admission('1'*40,123)
                report[key]=old

    def test_actual_checkout_requires_matching_source_blob_not_only_head_and_status(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);raw=b'synthetic = 1\n';(root/'fixture.py').write_bytes(raw)
            digest=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
            for observed in (digest,'0'*40):
                responses=[NS(returncode=0,stdout=b'1'*40+b'\n'),NS(returncode=0,stdout=b''),
                    NS(returncode=0,stdout=('100644 blob '+observed+'\tfixture.py\0').encode())]
                with patch.object(self.m,'ROOT',root),patch.object(self.m,'SOURCES',('fixture.py',)), \
                     patch.object(self.m.subprocess,'run',side_effect=responses):
                    if observed==digest:self.m.checkout('1'*40)
                    else:
                        with self.assertRaises(self.m.Rejected):self.m.checkout('1'*40)

    def test_owner_uses_fixture_canonical_image_and_keeps_generation_strict(self):
        expected='c:\\owned\\office\\program\\soffice.bin'
        observed='C:\\OWNED\\OFFICE\\PROGRAM\\SOFFICE.BIN'
        member=dict(image=observed,alive=True,pid=1,creationTime=2,handleValue=3)
        engine=NS(fixture_lifetime=NS(require_active=lambda:None),
            cleanup_evidence={'expectedEngineImage':expected},_capture_members=lambda phase:[member])
        with patch.object(self.m.os.path,'normcase',side_effect=lambda value:value.casefold()):
            self.assertEqual((1,2,3),self.m.owner(engine))
            member['image']='C:\\OTHER\\Office\\program\\soffice.bin'
            with self.assertRaises((AssertionError,self.m.Rejected)):self.m.owner(engine)
            member['image']=observed
            for key in ('pid','creationTime','handleValue'):
                original=member[key];member[key]=original+10
                with self.subTest(field=key),self.assertRaises(self.m.Rejected):
                    self.m.owner(engine,(1,2,3))
                member[key]=original

    def test_engine_retirement_requires_original_zero_exit_members_and_released_handles(self):
        image='C:\\owned\\Office\\program\\soffice.bin'
        def example():
            original=dict(pid=1,creationTime=2,handleValue=3,image=image,alive=True,waitResult=258,
                getExitCodeProcessResult=True,exitCode=259,exitCodeHex='0x00000103')
            final=dict(original,alive=False,waitResult=0,exitCode=0,exitCodeHex='0x00000000')
            proof=dict(schemaVersion=1,kind='owned-engine-job-cleanup',jobHandleValue=4,
                expectedEngineImage=image,forcedTermination=False,jobEmptyVerified=True,finalJobPids=[],
                launcherExitCode=0,initialMembers=[original],finalMembers=[final],gracefulQualified=False)
            return NS(suite=Path('C:/owned'),cleanup_evidence=proof,profile=None,
                process=NS(handle=None,job=None),_job_witness=NS(members={},failed_members={}))
        self.assertEqual(1,self.m.retired_engine(example()))
        for index,mutation in enumerate((lambda e:e.cleanup_evidence.update(forcedTermination=True),
            lambda e:e.cleanup_evidence.update(launcherExitCode=False),lambda e:setattr(e.process,'handle',7),
            lambda e:setattr(e._job_witness,'failed_members',{9:None}),
            lambda e:e.cleanup_evidence['finalMembers'][0].update(alive=True,waitResult=258))):
            engine=example();mutation(engine)
            with self.subTest(code=index),self.assertRaises((ValueError,self.m.Rejected)):
                self.m.retired_engine(engine)

    def test_internal_child_rejects_wrong_nonce_or_expired_request_before_engine_binding(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);case=root/'.work/suite-engine-service-init/case-6';case.mkdir(parents=True)
            path=case/'request.json'
            for nonce,end,stored_nonce in ((2,130.,1),(1,100.,1),(1,130.,True)):
                value=dict(suite='unused',pins={},source='1'*40,run=123,moduleCode=6,
                    deadline=end,actionDeadline=end-3,nonce=stored_nonce)
                raw=json.dumps(value).encode();path.write_bytes(raw)
                with patch.object(self.m,'ROOT',root),patch.object(self.m.sys,'platform','win32'), \
                     patch.object(self.m.time,'monotonic',return_value=100.), \
                     patch.object(self.m,'checkout',side_effect=AssertionError('Engine binding reached')):
                    with self.assertRaises(self.m.Rejected):
                        self.m.child(path,hashlib.sha256(raw).hexdigest(),nonce)

    def test_unknown_cli_argument_does_not_emit_argument_or_exception_text(self):
        stream=io.StringIO()
        with redirect_stdout(stream):result=self.m.main(['--unknown','synthetic-private'])
        self.assertEqual(1,result)
        value=json.loads(stream.getvalue())
        self.assertEqual(20,value['stopCode'])
        self.assertNotIn('synthetic-private',stream.getvalue())

    def test_qualified_uno_exception_names_use_only_static_aliases(self):
        class NoText(Exception):
            def __str__(self):raise AssertionError('Exception text read')
            def __repr__(self):raise AssertionError('Exception repr read')
        for name,code in (('com.sun.star.lang.DisposedException',1),
            ('com.sun.star.io.IOException',2),('com.sun.star.frame.DoubleInitializationException',3),
            ('com.sun.star.uno.RuntimeException',4)):
            error=type(name,(NoText,),{})()
            self.assertEqual(code,self.m.exception_code(error))
        for name in ('unexpected.DisposedException','com.sun.star.other.IOException','com.sun.star.other.RuntimeException'):
            self.assertEqual(99,self.m.exception_code(type(name,(NoText,),{})()))

    def test_qualified_cleanup_type_uses_the_same_closed_alias_without_message(self):
        for name,code in (('com.sun.star.lang.DisposedException',1),('com.sun.star.io.IOException',2),
            ('com.sun.star.frame.DoubleInitializationException',3),('com.sun.star.uno.RuntimeException',4)):
            errors=[dict(stage='desktop termination',type=name,message='synthetic-private')]
            row,_,_=self.observe_case(engine_errors=errors)
            self.assertEqual((code,1,1),(row['engineErrorCode'],row['engineErrorsKnown'],row['engineErrorCount']))
            self.assertEqual(0,row['primaryErrorCode'])
            self.assertNotIn('synthetic-private',json.dumps(row))

    def test_exception_projection_uses_no_text_args_or_repr(self):
        class DisposedException(Exception):
            def __str__(self):raise AssertionError('Exception text read')
            def __repr__(self):raise AssertionError('Exception repr read')
        self.assertEqual(1,self.m.exception_code(DisposedException()))
        self.assertEqual(99,self.m.exception_code(Exception()))


@unittest.skipUnless(os.name=='nt','Real immediate Job checks require Windows')
class NativeImmediateJobTests(unittest.TestCase):
    def exercise(self,hanging):
        from calc_failure_actor import ActorProcess
        from calc_early_cleanup import await_actor
        m=importlib.import_module('engine_service_init_diagnostic')
        with tempfile.TemporaryDirectory(prefix='opengeul-service-job-')as folder:
            root=Path(folder);marker=root/'checked.json'
            code=('import json,pathlib,sys,time; sys.path.insert(0,sys.argv[1]); '
                'import engine_service_init_diagnostic as d; '
                'pathlib.Path(sys.argv[2]).write_text(json.dumps({"matched":int(d.immediate_job())})); ')
            code+='time.sleep(60)'if hanging else 'sys.exit(0)'
            started=time.monotonic()
            actor=ActorProcess([sys.executable,'-I','-B','-S','-c',code,str(Path(m.__file__).parent),str(marker)],root,
                environment=m.child_environment(os.environ))
            result=await_actor(actor,started+7,started+10)
            self.assertTrue(actor.launch.get('launchError')is None)
            self.assertTrue(marker.is_file())
            self.assertEqual({'matched':1},json.loads(marker.read_text()))
            self.assertTrue(result.get('deathProved')is True)
            self.assertTrue(result.get('handlesReleased')is True)
            self.assertTrue(result.get('errors')==[])
            self.assertEqual(hanging,result['timedOut'])
            self.assertEqual(hanging,result['forced'])
            self.assertTrue(actor.handle is None and actor.thread is None and actor.job is None)

    def test_real_immediate_job_and_explicit_environment_natural_exit(self):self.exercise(False)

    def test_real_immediate_job_and_explicit_environment_owned_timeout(self):self.exercise(True)


if __name__=='__main__':unittest.main()
