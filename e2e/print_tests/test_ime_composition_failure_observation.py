"""Failure-only cached IME observations; no native APIs or real document input."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]


def load(relative,name):
    spec=importlib.util.spec_from_file_location(name,ROOT/relative)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


IME=load('e2e/windows_ime.py','composition_candidate_windows_ime')
with patch.dict(sys.modules,{'windows_ime':IME}):
    CASES=load('e2e/native_ime_cases.py','composition_candidate_native_ime_cases')
FIXED='ime-composition-failure.numeric.json'


def event(kind,data='',trusted=True):
    return {'type':kind,'data':data,'isTrusted':trusted,'inputType':None,'isComposing':None,'time':1}


LIVE=[event('compositionstart'),event('compositionupdate','한글')]
COMMIT=LIVE+[event('compositionend','한글')]
FOCUS={'foreground':11,'root':11,'focusRoot':11,'layout':0x04120412,
       'visible':True,'enabled':True,'guiFlags':0,'menuOwner':0}
TRUST_KINDS={'compositionstart':'Start','compositionupdate':'Update','compositionend':'End',
             'beforeinput':'BeforeInput','input':'Input'}
TRUST_FIELDS=tuple(trust+kind+'Count' for kind in TRUST_KINDS.values() for trust in ('trusted','untrusted'))


class Primary(Exception):
    def __str__(self):raise AssertionError()
    def __repr__(self):raise AssertionError()


class Opaque:
    def __str__(self):raise AssertionError()
    def __repr__(self):raise AssertionError()
    def __int__(self):raise AssertionError()
    def __bool__(self):raise AssertionError()
    def __eq__(self,other):raise AssertionError()


class Harness(CASES.NativeImeCases):
    def __init__(self,folder,keyboard,order,success_stop,receipt_failure=None):
        self.folder=Path(folder);self.document=self.folder/'synthetic.hwpx'
        self.keyboard=keyboard;self.order=order;self.success_stop=success_stop
        self.receipt_failure=receipt_failure
        page=SimpleNamespace(wait_for_timeout=lambda milliseconds:None)
        self.current=SimpleNamespace(page=page,menu=lambda command:None,
            wait_loaded=self._wait_loaded,prepare=lambda:None)
    def _wait_loaded(self,name,*,new_document=False):
        if name is not None or new_document is not True:
            raise AssertionError('Changed explicit native new-document readiness')
    def _ime_owner(self):return SimpleNamespace(close=lambda:None),self.current
    def _ime_keyboard(self,*unused):return self.keyboard
    def _ime_configure(self,*unused):return None
    def _ime_set_mode_by_key(self,*unused):return None
    def _ime_receipt(self,name,value):
        self.order.append(('success-receipt',name))
        if self.receipt_failure is not None:raise self.receipt_failure
    def checked(self,name):
        if name=='trusted-composition-commit':raise self.success_stop


def execute(folder,*,failure='live',reads=2,packet_fault=None,existing=False):
    order=[];primary=Primary();success_stop=Primary();until_calls=[]
    class Keyboard:
        def __init__(self):self.entries=[];self.last_observation=dict(FOCUS);self.binding={}
        def __enter__(self):return self
        def __exit__(self,*unused):order.append('keyboard-close')
        def ready(self,*a,**k):raise AssertionError('Diagnostic must not query focus')
        def send(self,keys,**unused):
            order.append(('send-count',len(keys)))
            if failure=='send' and keys==list('gksrmf'):raise primary
            if failure=='right-send' and keys==['RIGHT']:raise primary
            self.entries.append({'requestedEvents':len(keys)*2,'sentEvents':len(keys)*2})
    keyboard=Keyboard()
    class Observer:
        def __init__(self,*unused):self.calls=0;order.append('observer-init')
        def read(self):
            self.calls+=1;order.append('read')
            if failure=='read':raise primary
            if failure=='second-read' and self.calls==2:raise primary
            if failure=='third-read' and self.calls==3:raise primary
            if failure=='live':return []
            if self.calls==1:return deepcopy(LIVE)
            if failure=='commit':return deepcopy(LIVE)
            return deepcopy(COMMIT)
        def close(self):
            order.append(('observer-close',self.calls,(Path(folder)/FIXED).exists()))
    def until(predicate,*,timeout,pump):
        until_calls.append(timeout)
        targeted=(failure=='live' or failure=='read' or
                  failure in ('commit','second-read') and len(until_calls)==2)
        if targeted:
            for _ in range(reads):
                try:predicate()
                except BaseException as error:
                    if error is primary:raise
            raise primary
        return predicate()
    driver=ModuleType('driver');driver.digest=lambda path:'synthetic-sha';driver.until=until
    if existing:(Path(folder)/FIXED).write_bytes(b'SYNTHETIC_EXISTING')
    subject=Harness(folder,keyboard,order,success_stop,primary if failure=='success-receipt' else None)
    context=patch.object(CASES,'composition_failure_packet',side_effect=packet_fault,create=True) if packet_fault else patch.dict({}, {})
    with patch.dict(sys.modules,{'driver':driver}),patch.object(CASES,'CompositionObserver',Observer),\
            patch.object(CASES,'MicrosoftKoreanTsfIme',return_value=SimpleNamespace(records=[])),context:
        try:subject.test_supported_real_windows_korean_ime_commit_cancel_replace_roundtrip()
        except BaseException as caught:actual=caught
        else:raise AssertionError()
    return SimpleNamespace(primary=primary,success_stop=success_stop,actual=actual,order=order,
                           until_calls=until_calls,keyboard=keyboard)


class Projection(unittest.TestCase):
    def observation(self):
        return dict(readAttemptCount=1,readReturnCount=1,lastReadReturned=1,cachedPhaseCode=2,
                    cachedReadOrdinal=1,events=IME.composition_failure_events(LIVE))

    def test_each_kind_and_exact_trust_has_one_distinct_numeric_counter(self):
        for kind,label in TRUST_KINDS.items():
            for trusted in (True,False):
                with self.subTest(kind=kind,trusted=trusted):
                    value=IME.composition_failure_events([event(kind,'SYNTHETIC_PRIVATE',trusted)])
                    selected=('trusted' if trusted else 'untrusted')+label+'Count'
                    self.assertEqual({key:value[key] for key in TRUST_FIELDS},
                                     {key:int(key==selected) for key in TRUST_FIELDS})
                    self.assertEqual((value['trustedCount'],value['untrustedCount']),(int(trusted),int(not trusted)))

    def test_trust_type_totals_reconcile_with_existing_kind_and_trust_counts(self):
        rows=[event(kind,trusted=trusted) for kind in TRUST_KINDS for trusted in (True,False)]
        value=IME.composition_failure_events(rows)
        for label in TRUST_KINDS.values():
            self.assertEqual(value['trusted'+label+'Count']+value['untrusted'+label+'Count'],
                             value[label[0].lower()+label[1:]+'Count'])
        for trust in ('trusted','untrusted'):
            self.assertEqual(sum(value[trust+label+'Count'] for label in TRUST_KINDS.values()),value[trust+'Count'])

    def test_invalid_and_unknown_events_never_enter_trust_type_counts(self):
        rows=[event('unknown'),event('input',trusted=1),event('input',Opaque()),
              event(Opaque()),event('input','x'*257),Opaque()]
        value=IME.composition_failure_events(rows)
        self.assertEqual((value['invalidEventCount'],value['unknownTypeCount']),(6,1))
        self.assertEqual(sum(value[key] for key in TRUST_FIELDS),0)
        self.assertEqual((value['trustedCount'],value['untrustedCount']),(0,0))

    def test_histogram_boundaries_preserve_integer_packet_cap_and_closed_v2_shape(self):
        for count in (0,256,257):
            observation=self.observation()
            observation['events']=IME.composition_failure_events([event('input',trusted=False)]*count)
            raw=IME.composition_failure_packet(observation,entries=[],entry_start=0,cached_focus=FOCUS,stage_code=2)
            value=json.loads(raw)
            self.assertEqual(value['schemaVersion'],2)
            self.assertEqual(value['untrustedInputCount'],count if count<=256 else 0)
            self.assertTrue(all(type(number) is int for number in value.values()))
            self.assertLessEqual(len(raw),4096)
            self.assertEqual((value['acceptanceEligible'],value['sourceQualified']),(0,0))
        observation=self.observation()
        for key in TRUST_FIELDS:observation['events'].pop(key)
        value=json.loads(IME.composition_failure_packet(observation,entries=[],entry_start=0,cached_focus=FOCUS,stage_code=2))
        self.assertEqual((value['schemaVersion'],value['eventsKnown']),(2,0))
        self.assertEqual(sum(value[key] for key in TRUST_FIELDS),0)

    def test_malformed_cached_histogram_is_unknown_without_coercion_or_schema_promotion(self):
        for mutation in ({'trustedStartCount':Opaque()},{'trustedStartCount':True},
                         {'untrustedInputCount':65537},{'schemaVersion':1}):
            with self.subTest(fields=tuple(mutation)):
                observation=self.observation();observation['events'].update(mutation)
                value=json.loads(IME.composition_failure_packet(observation,entries=[],entry_start=0,
                    cached_focus=FOCUS,stage_code=2))
                self.assertEqual((value['schemaVersion'],value['eventsKnown']),(2,0))
                self.assertEqual(sum(value[key] for key in TRUST_FIELDS),0)

    def test_packet_rejects_each_kind_total_and_both_trust_total_mismatches(self):
        # Keep the untrusted grand total consistent to isolate each kind guard.
        mutations=[{'untrusted'+label+'Count':1,'untrustedCount':1} for label in TRUST_KINDS.values()]
        mutations.extend(({'trustedCount':3},{'untrustedCount':1}))
        empty=IME.composition_failure_events(None)
        for mutation in mutations:
            with self.subTest(fields=tuple(mutation)):
                observation=self.observation();observation['events'].update(mutation)
                value=json.loads(IME.composition_failure_packet(observation,entries=[],entry_start=0,
                    cached_focus=FOCUS,stage_code=2))
                self.assertEqual({key:value[key] for key in empty},empty)
                self.assertEqual((value['schemaVersion'],value['readCountersKnown'],value['readReturnCount']),(2,1,1))

    def test_no_events_wrong_pending_and_expected_composition_are_distinct(self):
        empty=IME.composition_failure_events([])
        wrong=IME.composition_failure_events([event('compositionstart'),event('compositionupdate','SYNTHETIC_PRIVATE')])
        good=IME.composition_failure_events(LIVE)
        committed=IME.composition_failure_events(COMMIT)
        self.assertEqual((empty['eventsKnown'],empty['eventCount'],empty['liveActive']),(1,0,0))
        self.assertEqual((wrong['liveActive'],wrong['combinedExpectedMatch']),(1,0))
        self.assertEqual((good['liveActive'],good['combinedExpectedMatch']),(1,1))
        self.assertEqual((committed['liveActive'],committed['committedExpectedMatch']),(0,1))
        self.assertTrue(all(type(v) is int for value in (empty,wrong,good,committed) for v in value.values()))
        self.assertNotIn('SYNTHETIC_PRIVATE',json.dumps(wrong))

    def test_split_commit_plus_pending_and_untrusted_counts(self):
        rows=[event('compositionstart'),event('compositionupdate','한'),event('compositionend','한'),
              event('compositionstart'),event('compositionupdate','글',False)]
        before=deepcopy(rows);value=IME.composition_failure_events(rows)
        self.assertEqual(rows,before)
        self.assertEqual((value['combinedExpectedMatch'],value['pendingExpectedMatch'],value['untrustedCount']),(1,0,1))
        self.assertEqual((value['startCount'],value['updateCount'],value['endCount']),(2,2,1))
        with self.assertRaisesRegex(AssertionError,'^IME event trust was not verified$'):
            IME.inspect_live_composition(rows,'한글')

    def test_nonbuiltin_or_oversized_events_do_not_coerce_values(self):
        class Rows(list):
            def __len__(self):raise AssertionError()
        for rows in (Rows(),Opaque(),[Opaque()], [event('compositionupdate',Opaque())],LIVE*129):
            value=IME.composition_failure_events(rows)
            self.assertEqual(value['eventsKnown'],0)
        value=IME.composition_failure_events([dict(event('input'),private=Opaque())])
        self.assertEqual(value['eventsKnown'],1)

    def test_packet_excludes_prefix_entries_and_unused_private_values(self):
        value=json.loads(IME.composition_failure_packet(self.observation(),
            entries=[Opaque(),{'requestedEvents':12,'sentEvents':10,'private':Opaque()}],entry_start=1,
            cached_focus=dict(FOCUS,private=Opaque()),stage_code=2))
        self.assertEqual((value['entryCount'],value['requestedEventsTotal'],value['sentEventsTotal']),(1,12,10))
        self.assertEqual((value['countAgreementKnown'],value['allRequestedSentAgree']),(1,0))
        self.assertEqual((value['cachedFocusKnown'],value['cachedForegroundRootMatch']),(1,1))
        self.assertNotIn('private',json.dumps(value))
        self.assertTrue(all(type(v) is int for v in value.values()))

    def test_impossible_or_stale_read_counters_and_zero_root_are_unknown(self):
        for mutation in ({'readReturnCount':0},{'cachedReadOrdinal':0},{'cachedPhaseCode':4},
                         {'lastReadReturned':0}):
            observation=self.observation();observation.update(mutation)
            value=json.loads(IME.composition_failure_packet(observation,entries=[],entry_start=0,
                cached_focus=dict(FOCUS,root=0,foreground=0,focusRoot=0),stage_code=2))
            self.assertEqual(value['readCountersKnown'],0)
            self.assertEqual((value['cachedFocusKnown'],value['cachedForegroundRootMatch']),(0,0))

    def test_nonbuiltin_mapping_and_count_values_are_not_coerced(self):
        class Mapping(dict):
            def get(self,*unused):raise AssertionError()
        class Count(int):
            def __int__(self):raise AssertionError()
        value=json.loads(IME.composition_failure_packet(Mapping(),entries=[
            {'requestedEvents':Count(12),'sentEvents':Opaque()}],entry_start=0,cached_focus=Mapping(),stage_code=1))
        self.assertEqual((value['readCountersKnown'],value['entryCountsKnown'],value['cachedFocusKnown']),(0,0,0))


class EntryPoint(unittest.TestCase):
    def test_live_timeout_records_before_close_without_an_extra_read(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder)
            self.assertIs(result.actual,result.primary)
            self.assertEqual(result.until_calls,[10])
            self.assertEqual(result.order.count('read'),2)
            self.assertIn(('observer-close',2,True),result.order)
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertEqual(value['schemaVersion'],2)
            self.assertEqual((value['stageCode'],value['eventsKnown'],value['eventCount']),(2,1,0))
            self.assertEqual((value['readAttemptCount'],value['readReturnCount'],value['lastReadReturned']),(2,2,1))
            self.assertEqual((value['entryCount'],value['requestedEventsTotal'],value['sentEventsTotal']),(1,12,12))
            self.assertEqual((value['diagnosticOnly'],value['acceptanceEligible'],value['sourceQualified']),(1,0,0))
            self.assertEqual((value['cachedAfterObservation'],value['failureInstantObservation'],value['cachedFocusIsFailureInstant']),(1,0,0))
            self.assertTrue(all(type(v) is int for v in value.values()))
            self.assertLessEqual((Path(folder)/FIXED).stat().st_size,4096)

    def test_commit_timeout_uses_the_second_wait_cache_and_original_two_timeouts(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='commit',reads=2)
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertIs(result.actual,result.primary)
            self.assertEqual(result.until_calls,[10,10])
            self.assertEqual(result.order.count('read'),3)
            self.assertEqual((value['stageCode'],value['cachedPhaseCode'],value['entryCount']),(4,4,2))
            self.assertEqual((value['requestedEventsTotal'],value['sentEventsTotal']),(14,14))
            self.assertEqual(value['liveActive'],1)

    def test_send_failure_before_first_read_keeps_events_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='send')
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertIs(result.actual,result.primary)
            self.assertEqual(result.order.count('read'),0)
            self.assertEqual((value['eventsKnown'],value['readAttemptCount'],value['cachedOverflowKnown']),(0,0,0))
            self.assertEqual((value['stageCode'],value['entryCount']),(1,0))

    def test_right_send_failure_does_not_promote_live_cache_to_commit_observation(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='right-send')
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertIs(result.actual,result.primary)
            self.assertEqual((value['stageCode'],value['cachedPhaseCode'],value['cachedReadOrdinal']),(3,2,1))
            self.assertEqual((value['readAttemptCount'],value['readReturnCount']),(1,1))
            self.assertEqual(result.order.count('read'),1)

    def test_failed_read_is_not_retried_or_mislabelled_as_overflow(self):
        for failure,returned in (('read',0),('second-read',1)):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as folder:
                result=execute(folder,failure=failure)
                value=json.loads((Path(folder)/FIXED).read_bytes())
                self.assertIs(result.actual,result.primary)
                self.assertEqual((value['readReturnCount'],value['lastReadReturned'],value['lastReadOverflowKnown']),(returned,0,0))
                self.assertEqual(result.order.count('read'),returned+1)

    def test_diagnostic_faults_and_existing_receipt_keep_primary_and_close(self):
        for fault,existing in ((Primary(),False),(None,True)):
            with self.subTest(existing=existing),tempfile.TemporaryDirectory() as folder:
                result=execute(folder,packet_fault=fault,existing=existing)
                self.assertIs(result.actual,result.primary)
                self.assertEqual(sum(type(item) is tuple and item[0]=='observer-close' for item in result.order),1)
                if existing:self.assertEqual((Path(folder)/FIXED).read_bytes(),b'SYNTHETIC_EXISTING')

    def test_third_read_failure_is_counted_without_promoting_the_previous_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='third-read')
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertIs(result.actual,result.primary)
            self.assertEqual((value['stageCode'],value['readAttemptCount'],value['readReturnCount'],value['lastReadReturned']),(5,3,2,0))
            self.assertEqual((value['cachedPhaseCode'],value['cachedReadOrdinal'],value['lastReadOverflowKnown']),(4,2,0))
            self.assertEqual(result.order.count('read'),3)
            self.assertIn(('observer-close',3,True),result.order)

    def test_existing_success_receipt_failure_uses_the_actual_third_read_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='success-receipt')
            value=json.loads((Path(folder)/FIXED).read_bytes())
            self.assertIs(result.actual,result.primary)
            self.assertEqual((value['stageCode'],value['readAttemptCount'],value['readReturnCount'],value['lastReadReturned']),(5,3,3,1))
            self.assertEqual((value['cachedPhaseCode'],value['cachedReadOrdinal'],value['lastReadOverflowKnown']),(5,3,1))
            self.assertEqual(result.order.count('read'),3)
            self.assertIn(('observer-close',3,True),result.order)

    def test_event_projection_and_writer_faults_preserve_original_read_count_and_primary(self):
        for target in ('events','writer'):
            with self.subTest(target=target),tempfile.TemporaryDirectory() as folder:
                context=(patch.object(CASES,'composition_failure_events',side_effect=Primary()) if target=='events'
                         else patch.object(Path,'open',side_effect=Primary()))
                with context:result=execute(folder)
                self.assertIs(result.actual,result.primary)
                self.assertEqual(result.order.count('read'),2)
                self.assertEqual(sum(type(item) is tuple and item[0]=='observer-close' for item in result.order),1)
                if target=='events':
                    value=json.loads((Path(folder)/FIXED).read_bytes())
                    self.assertEqual((value['eventsKnown'],value['readReturnCount']),(0,2))

    def test_success_keeps_original_three_reads_and_writes_no_failure_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='success')
            self.assertIs(result.actual,result.success_stop)
            self.assertEqual(result.until_calls,[10,10])
            self.assertEqual(result.order.count('read'),3)
            self.assertIn(('success-receipt','actual-gksrmf-commit.json'),result.order)
            self.assertIn(('observer-close',3,False),result.order)
            self.assertFalse((Path(folder)/FIXED).exists())



class InitialProbe(unittest.TestCase):
    name='ime-initial-probe-failure.numeric.json'

    def verify(self,folder,known,native):
        path=Path(folder)/self.name
        self.assertTrue(path.is_file())
        raw=path.read_bytes()
        self.assertLessEqual(len(raw),512)
        value=json.loads(raw)
        self.assertTrue(all(type(v)is int for v in value.values()))
        self.assertEqual(value,dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,sourceQualified=0,
            cachedOnly=1,failureInstantObservation=0,stageCode=2,initialProbeVerified=known,initialProbeNative=native))

    def test_verified_probe_precedes_and_is_independent_of_the_current_mode(self):
        for native in (False,True,None):
            with self.subTest(native=native),tempfile.TemporaryDirectory() as folder:
                reads=[];sent=[]
                def configure(h,keyboard,ime,current,label,*args):
                    rows=([event('compositionstart'),event('compositionupdate','한'),event('compositionend','한',native is not None)]
                          if native is not False else [dict(event('input','gks'),inputType='insertText')])
                    observer=SimpleNamespace(read=lambda:reads.append(1)or rows,close=lambda:None)
                    source=SimpleNamespace(entries=[],prerequisites=lambda:{},ready=lambda **kw:dict(FOCUS),
                                           send=lambda keys,**kw:sent.append(len(keys)))
                    driver=ModuleType('driver');driver.until=lambda predicate,**kw:predicate()
                    policy=ModuleType('native_document_policy')
                    def markers(path,expected,excluded,*,exact_text):
                        body='한' if native is not False else 'gks'
                        if exact_text!=body or expected!=[body] or excluded:raise AssertionError()
                        return {'bodyText':body}
                    policy.assert_body_markers=markers
                    protocol=ModuleType('native_tsf_profile.protocol')
                    protocol.require_current_mode=lambda unused:not native
                    h._ime_profile_call=lambda *a,**kw:{'profile':{},'mode':{}}
                    h._ime_save_as=lambda *a:None
                    with patch.dict(sys.modules,{'driver':driver,'native_document_policy':policy,
                            'native_tsf_profile.protocol':protocol}),patch.object(CASES,'CompositionObserver',return_value=observer),\
                            patch.object(CASES,'require_korean_prerequisites',return_value=True):
                        return CASES.NativeImeCases._ime_configure(h,source,ime,current,label,*args)
                with patch.object(Harness,'_ime_configure',configure):result=execute(folder)
                if native is None:
                    self.assertIs(type(result.actual),AssertionError)
                    self.assertEqual(result.actual.args,('IME event trust was not verified',))
                    self.assertEqual((sent,reads,result.order.count('read'),result.until_calls),([3,1],[1],0,[]))
                    self.assertFalse((Path(folder)/self.name).exists())
                    continue
                self.assertIs(result.actual,result.primary)
                self.assertEqual((sent,reads,result.order.count('read'),result.until_calls),([3,1],[1,1],2,[10]))
                self.verify(folder,1,int(native))

    def test_missing_probe_and_stale_or_untyped_caches_are_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder)
            self.assertIs(result.actual,result.primary)
            self.verify(folder,0,0)
        token=object()
        for cached in ([object(),True],[token,1],[token,Opaque()],Opaque(),[token,True,False],None):
            with tempfile.TemporaryDirectory() as folder:
                h=CASES.NativeImeCases();h.folder=Path(folder)
                h._ime_initial_probe_failure(token,cached,2)
                self.verify(folder,0,0)

    def test_no_success_output_or_replacement_of_previous_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,failure='success')
            self.assertIs(result.actual,result.success_stop)
            path=Path(folder)/self.name
            self.assertFalse(path.exists())
            path.write_bytes(b'prior')
            result=execute(folder)
            self.assertIs(result.actual,result.primary)
            self.assertEqual(path.read_bytes(),b'prior')


if __name__=='__main__':unittest.main()
