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
import subprocess
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'e2e'))

JOB_PROBE_DEFAULTS=dict(schemaVersion=1,stageCode=0,importReturned=0,actorImportReturned=0,
    apiConstructed=0,bufferBytes=0,queryKnown=0,querySucceeded=-1,usedLength=-1,
    flagsObserved=0,queryWin32Error=-1,censusEntered=0,censusKnown=0,censusSucceeded=-1,
    censusReturnLength=-1,censusAssigned=-1,censusCount=-1,censusWin32Error=-1,
    matchedKnown=0,matched=-1,errorCode=0,exitIntent=-1)


def job_probe_code(hanging):
    if type(hanging)is not bool:raise ValueError('Boolean probe mode required')
    return '''import sys
sys.stdout = None
sys.stderr = None
r = '''+repr(JOB_PROBE_DEFAULTS)+'''
def write(fields):
    if type(fields) is not dict or any(type(k) is not str or k not in r or
            type(v) is not int or not -1 <= v < 2**32 for k, v in fields.items()):
        return
    r.update(fields)
    data = '{' + ','.join('"' + k + '":' + str(v) for k, v in r.items()) + '}'
    if len(data) > 2048: raise RuntimeError()
    with open(sys.argv[2], 'w', encoding='ascii') as stream: stream.write(data)
exit_code = 1
try:
    write({'stageCode': 1})
    sys.path.insert(0, sys.argv[1])
    write({'stageCode': 2})
    import engine_service_init_diagnostic as d
    write({'stageCode': 3, 'importReturned': 1})
    matched = d.immediate_job(record=write)
    if type(matched) is not bool: raise ValueError()
    exit_code = 0 if matched else 1
    write({'stageCode': 8, 'matchedKnown': 1, 'matched': int(bool(matched)), 'exitIntent': exit_code})
    if exit_code == 0 and '''+repr(hanging)+''':
        write({'stageCode': 9})
        d.time.sleep(60)
    write({'stageCode': 10})
except BaseException as error:
    try:
        code = 99
        if 'd' in globals():
            try: code = d.exception_code(error)
            except BaseException: pass
        else:
            code = {'ImportError': 31, 'ModuleNotFoundError': 32, 'OSError': 7}.get(type(error).__name__, 99)
        write({'errorCode': code, 'exitIntent': 1})
    except BaseException: pass
    exit_code = 1
sys.exit(exit_code)
'''


def read_job_probe(path):
    try:
        with path.open('rb')as stream:raw=stream.read(2049)
        if not 0<len(raw)<=2048:return dict(JOB_PROBE_DEFAULTS),0
        def pairs(rows):
            result={}
            for key,value in rows:
                if key in result:raise ValueError()
                result[key]=value
            return result
        value=json.loads(raw,object_pairs_hook=pairs)
        if (type(value)is not dict or set(value)!=set(JOB_PROBE_DEFAULTS)
                or any(type(v)is not int or not -1<=v<2**32 for v in value.values())
                or value['schemaVersion']!=1 or not 0<=value['stageCode']<=10
                or any(value[k]not in(0,1)for k in('importReturned','actorImportReturned','apiConstructed',
                    'queryKnown','censusEntered','censusKnown','matchedKnown'))
                or any(value[k]not in(-1,0,1)for k in('querySucceeded','censusSucceeded','matched','exitIntent'))):
            return dict(JOB_PROBE_DEFAULTS),0
        return value,1
    except Exception:return dict(JOB_PROBE_DEFAULTS),0


def actor_probe_summary(actor,result):
    exit_code=result.get('exitCode')
    known=type(exit_code)is int and 0<=exit_code<2**32
    launched=type(actor.launch)is dict and 'launchError'in actor.launch
    row=dict(launchReturnedKnown=int(launched),
        launchReturned=int(actor.launch['launchError']is None)if launched else -1,
        exitCodeKnown=int(known),exitCode=exit_code if known else -1,
        errorCount=min(len(result['errors']),255)if type(result.get('errors'))is list else -1)
    for source,target in(('timedOut','timedOut'),('forced','terminationRequested'),
                         ('deathProved','deathProved'),('handlesReleased','handlesReleased')):
        value=result.get(source);typed=type(value)is bool
        row[target+'Known']=int(typed);row[target]=int(value)if typed else -1
    return row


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

    def test_immediate_job_records_query_failure_and_wrong_length_before_original_rejection(self):
        actor=importlib.import_module('calc_failure_actor')
        for success,used in ((False,0),(True,0)):
            notes=[]
            def query(job,kind,out,size,length):
                self.assertEqual((job,kind),(0,9));out._obj.basic.flags=0x2000
                length._obj.value=used
                return success
            api=NS(query_job=query,job_pids=lambda job:self.fail('Rejected CL9 must not reach census'))
            with patch.object(actor,'native_module',return_value=NS(ProcessDiagnosticsApi=lambda:api)), \
                    patch.object(self.m.ctypes,'get_last_error',return_value=5,create=True):
                with self.assertRaises(self.m.Rejected):self.m.immediate_job(record=notes.append)
            row=notes[-1]
            self.assertEqual((row['stageCode'],row['queryKnown'],row['querySucceeded'],row['usedLength']),
                             (5,1,int(success),used))
            self.assertEqual(row['flagsObserved'],0x2000)
            self.assertEqual(row['queryWin32Error'],0 if success else 5)

    def test_immediate_job_records_only_closed_census_numbers_and_preserves_primary_exception(self):
        actor=importlib.import_module('calc_failure_actor');notes=[]
        class Failure(RuntimeError):
            def __str__(self):raise AssertionError('No raw error text')
            def __repr__(self):raise AssertionError('No raw error repr')
        error=Failure()
        def query(job,kind,out,size,length):
            out._obj.basic.flags=0x2000;length._obj.value=size;return True
        def census(job,*,record):
            self.assertEqual(job,0)
            record({'calls':[dict(result=False,lastError=234,assigned=2,count=1,returnLength=16)],
                    'pids':['synthetic-private'],'error':error})
            raise error
        api=NS(query_job=query,job_pids=census)
        with patch.object(actor,'native_module',return_value=NS(ProcessDiagnosticsApi=lambda:api)):
            with self.assertRaises(Failure)as captured:self.m.immediate_job(record=notes.append)
        self.assertIs(captured.exception,error)
        row=notes[-1]
        self.assertEqual((row['stageCode'],row['censusKnown'],row['censusSucceeded'],row['censusWin32Error']),
                         (6,1,0,234))
        self.assertEqual((row['censusAssigned'],row['censusCount'],row['censusReturnLength']),(2,1,16))
        self.assertNotIn('synthetic-private',json.dumps(notes))

    def test_immediate_job_optional_recorder_failure_cannot_change_guard_or_default_call_shape(self):
        actor=importlib.import_module('calc_failure_actor');calls=[]
        def query(job,kind,out,size,length):
            out._obj.basic.flags=0x2000;length._obj.value=size;return True
        def census(job,**kwargs):
            calls.append((job,set(kwargs)));return [123]
        api=NS(query_job=query,job_pids=census)
        def broken(row):raise RuntimeError('Synthetic recorder failure')
        with patch.object(actor,'native_module',return_value=NS(ProcessDiagnosticsApi=lambda:api)), \
                patch.object(self.m.os,'getpid',return_value=123):
            self.assertTrue(self.m.immediate_job())
            self.assertTrue(self.m.immediate_job(record=broken))
        self.assertEqual(calls,[(0,set()),(0,{'record'})])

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

    def python_fixture(self,root,source=None):
        from suite.source_contracts import NEW_SOURCE,contract_for_source_pin,core_python_reader_path
        source=dict(NEW_SOURCE)if source is None else source
        relative=core_python_reader_path(source);core=relative.rsplit('/bin/',1)[0]
        version=contract_for_source_pin(source).python_version.split('.')
        names=(relative,'Office/program/fundamental.ini','Office/program/uno.py','Office/program/pyuno.pyd',
            'Office/program/python'+''.join(version[:2])+'.dll',core+'/lib/encodings/__init__.py',core+'/lib/os.py')
        for name in names:
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'synthetic')
        (root/core/'lib/site-packages').mkdir()
        tree={name:hashlib.sha256(b'synthetic').hexdigest()for name in names}
        inventory=dict(schemaVersion=1,architecture='arm64',files={name:dict(size=9,sha256=digest)for name,digest in tree.items()})
        return source,tree,inventory,root/relative

    def test_production_service_actor_directly_launches_the_admitted_core_with_explicit_bootstrap(self):
        import calc_failure_actor as actor
        seen=[]
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);suite=root/'suite'
            source,tree,inventory,executable=self.python_fixture(suite)
            program=suite/'Office/program';core=executable.parent.parent
            binding={'suite':suite,'pins':{'synthetic':'a'*64},'python':(executable,program,core)}
            def launch_actor(argv,cwd,*,environment,without_console=False):
                seen.append((argv,cwd,environment,without_console));return NS()
            def collect(binding,**callbacks):
                callbacks['launch'](6,127.,130.);return {'synthetic':1}
            class GetterOnly:
                def get(self,name):
                    if name not in self.m.ENV_NAMES:raise AssertionError('Unreviewed environment name')
                    return {'PATH':'synthetic-path','SystemRoot':'synthetic-root'}.get(name)
                def copy(self):raise AssertionError('Environment copy')
                def __iter__(self):raise AssertionError('Environment iteration')
            observed=GetterOnly();observed.m=self.m
            with patch.object(self.m,'admission',return_value=(binding,lambda:None,lambda:None)), \
                    patch.object(self.m,'collect',side_effect=collect),patch.object(self.m.time,'monotonic',return_value=100.), \
                    patch.object(self.m.os,'environ',observed), \
                    patch.object(actor,'ActorProcess',side_effect=launch_actor):
                self.m.run_owned_cases('1'*40,48937942837,root)
            self.assertEqual(1,len(seen));argv,cwd,environment,mode=seen[0]
            self.assertEqual(str(executable),argv[0]);self.assertEqual(program,cwd);self.assertIs(True,mode)
            self.assertEqual('-B',argv[1]);self.assertEqual('--child-request',argv[3])
            self.assertEqual(str(program)+';synthetic-path',environment['PATH'])
            self.assertEqual(str(core),environment['PYTHONHOME'])
            self.assertEqual(';'.join(map(str,(program,core/'lib',core/'lib/site-packages'))),environment['PYTHONPATH'])
            self.assertEqual(str(program),environment['UNO_PATH'])
            self.assertEqual('vnd.sun.star.pathname:'+str(program/'fundamental.ini'),environment['URE_BOOTSTRAP'])
            self.assertEqual(set(self.m.ENV_NAMES)&{'PATH','SystemRoot'}|
                {'PYTHONDONTWRITEBYTECODE','PYTHONUTF8','PYTHONHOME','PYTHONPATH','UNO_PATH','URE_BOOTSTRAP'},set(environment))

    def test_core_layout_is_selected_by_exact_receipt_source_and_authenticated_tree(self):
        from suite.source_contracts import LEGACY_SOURCE,NEW_SOURCE
        for source in (dict(LEGACY_SOURCE),dict(NEW_SOURCE)):
            with tempfile.TemporaryDirectory()as folder:
                root=Path(folder);source,tree,inventory,executable=self.python_fixture(root,source)
                self.assertEqual((executable,root/'Office/program',executable.parent.parent),
                    self.m.python_layout(root,source,tree,inventory))
                wrong=dict(source,coreCommit='0'*40)
                with self.assertRaises(ValueError):self.m.python_layout(root,wrong,tree,inventory)
                for name in tuple(tree):
                    missing=dict(tree);del missing[name]
                    with self.subTest(role=tuple(tree).index(name)),self.assertRaises(self.m.Rejected):
                        self.m.python_layout(root,source,missing,inventory)
                    for record in ({'size':10,'sha256':tree[name]},{'size':True,'sha256':tree[name]},
                                   {'size':9,'sha256':'0'*64}):
                        changed=dict(inventory,files=dict(inventory['files'],**{name:record}))
                        with self.assertRaises(self.m.Rejected):self.m.python_layout(root,source,tree,changed)
                extra=dict(tree);extra['Office/program/python-core-0.0.0/bin/python.exe']='a'*64
                with self.assertRaises(self.m.Rejected):self.m.python_layout(root,source,extra,inventory)
                other=dict(inventory,architecture='x64')
                with self.assertRaises(self.m.Rejected):self.m.python_layout(root,source,tree,other)

    def test_core_layout_rejects_linked_or_reparse_ancestors_and_missing_bootstrap_directories(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);source,tree,inventory,executable=self.python_fixture(root)
            site=executable.parent.parent/'lib/site-packages';site.rmdir()
            with self.assertRaises((self.m.Rejected,OSError)):self.m.python_layout(root,source,tree,inventory)
            site.mkdir();original=Path.lstat;program=root/'Office/program'
            def reparse(path):
                info=original(path)
                return NS(st_mode=info.st_mode,st_file_attributes=0x400)if path==program else info
            with patch.object(Path,'lstat',reparse),self.assertRaises(self.m.Rejected):
                self.m.python_layout(root,source,tree,inventory)
            def linked(path):
                return NS(st_mode=self.m.stat.S_IFLNK|0o777)if path==program else original(path)
            with patch.object(Path,'lstat',linked),self.assertRaises(AssertionError):
                self.m.python_layout(root,source,tree,inventory)

    def test_source_selector_is_covered_by_the_controller_and_child_source_pin_set(self):
        self.assertIn('suite/source_contracts.py',self.m.SOURCES)

    def test_isolated_stdlib_probe_import_does_not_need_suite_package_bootstrap(self):
        code='import sys;sys.path.insert(0,sys.argv[1]);import engine_service_init_diagnostic'
        result=subprocess.run([sys.executable,'-I','-B','-S','-c',code,str(Path(self.m.__file__).parent)],
            cwd=tempfile.gettempdir(),env=self.m.child_environment(os.environ)if os.name=='nt'else{'PATH':'/usr/bin:/bin'},
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertEqual(0,result.returncode)
        self.assertEqual(b'',result.stdout)

    def test_core_selection_requires_full_receipt_runtime_and_original_tree_checks_first(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);suite=root/'U';source,tree,inventory,executable=self.python_fixture(suite)
            tree=dict(tree,**{'suite-product.json':'a'*64,'worker/fixture.py':'b'*64})
            original={name[7:]:digest for name,digest in tree.items()if name.startswith('Office/')}
            branded={'worker/fixture.py':'b'*64,'suite-product.json':'a'*64}
            paths={'unbranded':root/'unbranded','branded':root/'branded'}
            trees={suite:tree,paths['unbranded']:original,paths['branded']:branded}
            keys=('applicable','setupCompleted','bControllerReturned','uControllerReturned',
                'bSummaryValidated','uSummaryValidated','bQuiescent','uQuiescent','ownedQuiescenceVerified')
            report={key:True for key in keys};report['diagnosticIncomplete']=False
            canonical=lambda value:json.dumps(value,sort_keys=True).encode()
            digest=lambda value:hashlib.sha256(value).hexdigest()
            fingerprints={name:digest(canonical(trees[path]))for name,path in
                (('U',suite),('unbranded',paths['unbranded']),('branded',paths['branded']))}
            fingerprints['entry']=digest(b'entry')
            reads=[]
            def receipt(*args,**kwargs):reads.append(1);return {'sourcePin':source}
            def runtime(*args,**kwargs):reads.append(2)
            def json_read(path,*args):return inventory if path.name=='suite-inventory.json'else {'runtime':{'synthetic':1}}
            branding=NS(context=lambda *args:None,layout=lambda *args:paths,
                state_for=lambda *args:{'report':report,'fingerprints':fingerprints},adapter=lambda *args:suite,
                read_json=json_read,tree=lambda path:trees[path],canonical=canonical,digest=digest,
                read=lambda path:b'entry'if path.name=='engine_smoke.py'else b'worker',publisher=NS(words=lambda value:[]),
                prepare=NS(validate_source_build_receipt=receipt,validate_source_build_runtime=runtime))
            branded['worker/fixture.py']=tree['worker/fixture.py']=digest(b'worker')
            for name,path in (('U',suite),('branded',paths['branded'])):
                fingerprints[name]=digest(canonical(trees[path]))
            original_layout=self.m.python_layout
            def select(*args):
                self.assertEqual([1,2],reads);reads.append(3);return original_layout(*args)
            with patch.object(self.m,'branding_module',return_value=branding),patch.object(self.m,'checkout'), \
                    patch.object(self.m,'source_pins',return_value={'synthetic':'c'*64}), \
                    patch.object(self.m,'python_layout',side_effect=select):
                binding,_,_=self.m.admission('1'*40,123)
                self.assertEqual(executable,binding['python'][0]);self.assertEqual([1,2,3],reads)
                reads.clear()
                branding.prepare.validate_source_build_runtime=lambda *a,**kw:(_ for _ in()).throw(self.m.Rejected(16))
                with self.assertRaises(self.m.Rejected):self.m.admission('1'*40,123)
                self.assertEqual([1],reads)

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
            code=job_probe_code(hanging)
            started=time.monotonic()
            actor=ActorProcess([sys.executable,'-I','-B','-S','-c',code,str(Path(m.__file__).parent),str(marker)],root,
                environment=m.child_environment(os.environ),without_console=True)
            result=await_actor(actor,started+7,started+10)
            probe,known=read_job_probe(marker)
            proof=json.dumps(dict(probeReadKnown=known,probe=probe,actor=actor_probe_summary(actor,result)),separators=(',',':'))
            self.assertLessEqual(len(proof.encode('ascii')),4096)
            self.assertTrue(actor.launch.get('launchError')is None,proof)
            self.assertTrue(known==1,proof)
            self.assertTrue(probe['matchedKnown']==1 and probe['matched']==1,proof)
            self.assertTrue(result.get('deathProved')is True,proof)
            self.assertTrue(result.get('handlesReleased')is True,proof)
            self.assertTrue(result.get('errors')==[],proof)
            self.assertEqual(hanging,result['timedOut'],proof)
            self.assertEqual(hanging,result['forced'],proof)
            self.assertTrue(actor.handle is None and actor.thread is None and actor.job is None,proof)

    def test_real_immediate_job_and_explicit_environment_natural_exit(self):self.exercise(False)

    def test_real_immediate_job_and_explicit_environment_owned_timeout(self):self.exercise(True)


class ImmediateJobProbeTests(unittest.TestCase):
    def run_probe(self,source):
        m=importlib.import_module('engine_service_init_diagnostic')
        with tempfile.TemporaryDirectory(prefix='opengeul-job-probe-synthetic-')as name:
            folder=Path(name);(folder/'engine_service_init_diagnostic.py').write_text(source)
            marker=folder/'numeric.json'
            result=subprocess.run([sys.executable,'-I','-B','-S','-c',job_probe_code(False),str(folder),str(marker)],
                env=m.child_environment(os.environ)if os.name=='nt'else{'PATH':'/usr/bin:/bin'},
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=3)
            receipt,known=read_job_probe(marker)
        self.assertEqual(len(result.stdout),0);self.assertEqual(len(result.stderr),0)
        self.assertEqual(known,1)
        return result.returncode,receipt

    def test_actual_isolated_bootstrap_writes_numeric_success_with_no_site_or_raw_output(self):
        code,row=self.run_probe('import time\ndef immediate_job(*,record):\n'
            ' record(dict(stageCode=5,queryKnown=1,querySucceeded=1,bufferBytes=144,usedLength=144,flagsObserved=8192))\n'
            ' return True\n')
        self.assertEqual((code,row['stageCode'],row['matchedKnown'],row['matched'],row['exitIntent']),(0,10,1,1,0))
        self.assertEqual((row['querySucceeded'],row['bufferBytes'],row['usedLength'],row['flagsObserved']),(1,144,144,8192))

    def test_actual_isolated_import_failure_still_leaves_a_numeric_stage_before_immediate_query(self):
        code,row=self.run_probe('raise ImportError("synthetic-private-import")\n')
        self.assertEqual((code,row['stageCode'],row['importReturned'],row['errorCode'],row['exitIntent']),(1,2,0,31,1))
        self.assertEqual(row['queryKnown'],0)
        self.assertNotIn('synthetic-private',json.dumps(row))

    def test_actual_isolated_query_exception_keeps_last_stage_without_exception_text(self):
        code,row=self.run_probe('def exception_code(error): return 21\n'
            'def immediate_job(*,record):\n'
            ' record(dict(stageCode=5,queryKnown=1,querySucceeded=0,bufferBytes=144,usedLength=0,queryWin32Error=5))\n'
            ' raise RuntimeError("synthetic-private-query")\n')
        self.assertEqual((code,row['stageCode'],row['querySucceeded'],row['queryWin32Error'],row['errorCode']),(1,5,0,5,21))
        self.assertEqual(row['matchedKnown'],0)
        self.assertNotIn('synthetic-private',json.dumps(row))

    def test_closed_probe_reader_rejects_missing_oversize_unknown_duplicate_and_boolean_fields(self):
        with tempfile.TemporaryDirectory()as folder:
            path=Path(folder)/'probe.json'
            self.assertEqual(read_job_probe(path),(JOB_PROBE_DEFAULTS,0))
            valid=json.dumps(JOB_PROBE_DEFAULTS).encode()
            for raw in (b' '*2049,valid[:-1]+b',"raw":"synthetic-private"}',
                valid.replace(b'"stageCode": 0',b'"stageCode": true'),
                valid.replace(b'"schemaVersion": 1',b'"schemaVersion": 2'),
                valid[:-1]+b',"stageCode":0}'):
                path.write_bytes(raw)
                self.assertEqual(read_job_probe(path),(JOB_PROBE_DEFAULTS,0))

    def test_actor_projection_distinguishes_exit_timeout_and_death_without_raw_receipts(self):
        actor=NS(launch={'launchError':'synthetic-private','argv':['synthetic-private']})
        result=dict(exitCode=259,timedOut=True,forced=True,deathProved=False,handlesReleased=False,
            errors=[{'raw':'synthetic-private'}])
        row=actor_probe_summary(actor,result)
        self.assertEqual((row['exitCodeKnown'],row['exitCode'],row['timedOut'],row['deathProved']),(1,259,1,0))
        self.assertNotIn('synthetic-private',json.dumps(row))

    def test_actor_projection_keeps_absent_state_unknown_instead_of_false(self):
        row=actor_probe_summary(NS(launch={}),{})
        for field in('launchReturned','timedOut','terminationRequested','deathProved','handlesReleased'):
            self.assertEqual(row[field],-1)
            self.assertEqual(row[field+'Known'],0)


if __name__=='__main__':unittest.main()
