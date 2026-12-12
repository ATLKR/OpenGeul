"""Same-budget readiness against the real adapter body and synthetic workers."""
from contextlib import ExitStack
import ast
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'));sys.path.insert(0,str(ROOT/'e2e'))
import test_native_tsf_profile_adapter as fixture


class ModeReadinessTests(unittest.TestCase):
    setUp=fixture.RuntimeBoundaryTests.setUp
    contexts=fixture.RuntimeBoundaryTests.contexts

    def empty(self):
        p=self.adapter.protocol
        row={key:0 for key in p.MODE_FIELDS}
        row.update(modeStatus=10,modeOpenValueHresult=1,modeOpenType=0,
            modeConversionValueHresult=p.UNKNOWN_HRESULT,modeEnumerationCount=2,
            modeInstalledMask=3,modeReferencesAcquired=5,modeReferencesReleased=5)
        return row

    def ready_contexts(self,modes):
        stack=ExitStack();stack.enter_context(self.contexts())
        self.requests=[];self.pauses=[];self.after_pause=None
        decode=fixture.wire_fixture.p.decode_request;encode=fixture.wire_fixture.p.encode_response
        def request(raw,*,now_tick):
            value=decode(raw,now_tick=self.native.now);self.requests.append(dict(value));return value
        def response(value):
            value=dict(value);value['finishedTick']=value['startedTick']
            item=modes[min(len(self.spawned)-1,len(modes)-1)]
            if item is not None:value.update(item)
            return encode(value)
        def pause(seconds):
            self.assertGreater(seconds,0);self.assertLessEqual(seconds,.05);self.pauses.append(seconds)
            self.assertTrue(all(child.returncode is not None for child in self.spawned))
            self.assertIsNone(self.subject.pending_thread);self.assertIsNone(self.subject.pending_worker)
            self.assertIsNone(self.subject.pending_directory);self.assertFalse(self.subject.unusable)
            if self.after_pause is not None:self.after_pause()
        stack.enter_context(patch.object(fixture.wire_fixture.p,'decode_request',request))
        stack.enter_context(patch.object(fixture.wire_fixture.p,'encode_response',response))
        stack.enter_context(patch.object(self.adapter.time,'sleep',pause))
        return stack

    def test_empty_then_typed_uses_one_budget_runtime_and_absolute_tick_deadline(self):
        with self.ready_contexts([self.empty(),None]), \
                patch.object(self.adapter,'Budget',wraps=self.adapter.Budget)as budgets, \
                patch.object(self.adapter,'WindowsRuntime',wraps=self.adapter.WindowsRuntime)as runtimes:
            row=self.subject.current_mode_ready_profile()
        self.assertIs(self.adapter.protocol.require_current_mode(row['mode']),True)
        self.assertEqual((len(self.spawned),budgets.call_count,runtimes.call_count),(2,1,1))
        self.assertEqual({r['deadlineTick']for r in self.requests},{35000})
        self.assertEqual(len({(r['nonce0'],r['nonce1'])for r in self.requests}),2)
        self.assertEqual(self.events.count('close-thread'),2)
        self.assertEqual(self.events.count('close-worker-handle'),2)

    def test_three_empty_results_remain_unknown_and_stop_without_mode_normalization(self):
        with self.ready_contexts([self.empty()]):row=self.subject.current_mode_ready_profile()
        self.assertEqual((len(self.spawned),len(self.pauses)),(3,2))
        self.assertEqual((row['mode']['modeKnown'],row['mode']['modeOpenValueHresult']),(0,1))
        with self.assertRaises(ValueError):self.adapter.protocol.require_current_mode(row['mode'])

    def test_other_unknown_does_not_authorize_a_second_worker(self):
        mode=self.empty();mode['modeOpenValueHresult']=-1
        with self.ready_contexts([mode]):row=self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)
        with self.assertRaises(ValueError):self.adapter.protocol.require_current_mode(row['mode'])

    def test_owner_generation_change_between_retired_attempts_blocks_next_worker(self):
        with self.ready_contexts([self.empty()]):
            self.after_pause=lambda:self.keyboard.processes[200].update(creation=1101)
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)

    def test_unusable_gate_precedes_any_clock_or_runtime_creation(self):
        self.subject.unusable=True
        token=object();self.subject._failure_observation=(token,None)
        with patch.object(self.adapter,'Budget',side_effect=AssertionError('SYNTHETIC_NO_CLOCK'))as budgets, \
                patch.object(self.adapter,'WindowsRuntime',side_effect=AssertionError('SYNTHETIC_NO_RUNTIME'))as runtimes:
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.active_profile()
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual((budgets.call_count,runtimes.call_count),(0,0))
        self.assertIs(self.subject._failure_observation[0],token)

    def test_expiry_cannot_start_a_second_query_or_reset_either_deadline(self):
        self.expire_after_wait=True
        with self.ready_contexts([self.empty()]),patch.object(self.adapter,'Budget',wraps=self.adapter.Budget)as budgets:
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual((len(self.spawned),budgets.call_count),(1,1))
        packet=json.loads(self.subject.current_mode_readiness_packet())
        self.assertEqual((packet['deadlineTick'],packet['statusCode'],packet['errorCode']),(35000,5,12))
        self.assertTrue(self.subject.unusable)

    def test_cleanup_reserve_stops_unknown_without_another_worker(self):
        with self.ready_contexts([self.empty()]):
            self.after_pause=lambda:setattr(self,'clock',28.5)
            row=self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)
        with self.assertRaises(ValueError):self.adapter.protocol.require_current_mode(row['mode'])
        with patch.object(self.keyboard,'ready',side_effect=AssertionError('SYNTHETIC_NO_QUERY')), \
                patch.object(self.adapter,'Budget',side_effect=AssertionError('SYNTHETIC_NO_CLOCK')):
            packet=json.loads(self.subject.current_mode_readiness_packet())
        self.assertEqual((packet['statusCode'],packet['sampleCount'],packet['deadlineTick']),(4,1,35000))

    def test_thread_generation_change_is_rejected_before_next_worker(self):
        with self.ready_contexts([self.empty()]):
            self.after_pause=lambda:setattr(self.native,'hold_thread',lambda tid,pid:(77,1201))
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual((len(self.spawned),self.events.count('close-thread')),(1,2))

    def test_retirement_failure_prevents_a_later_worker(self):
        self.close_thread_fault=True
        with self.ready_contexts([self.empty()]):
            with self.assertRaises(RuntimeError):self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)
        self.assertTrue(self.subject.unusable);self.assertIsNotNone(self.subject.pending_thread)
        packet=json.loads(self.subject.current_mode_readiness_packet())
        self.assertEqual((packet['attemptCount'],packet['sampleCount'],packet['statusCode']),(1,0,5))

    def test_second_callback_failure_keeps_its_nonce_and_prefix_not_the_first(self):
        token=object();self.subject._failure_observation=(token,None)
        with self.ready_contexts([self.empty(),None]):
            self.after_pause=lambda:self.response_mutation.update(profile0=self.response['profile0']+1)
            with self.assertRaises(ValueError):self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),2)
        pending=self.subject._failure_observation
        self.assertIs(pending[0],token)
        self.assertEqual(pending[1]['request']['nonce0'],self.requests[1]['nonce0'])
        self.assertNotEqual(pending[1]['request']['nonce0'],self.requests[0]['nonce0'])
        packet=json.loads(self.adapter.profile_failure_packet(pending[1],phase=2))
        self.assertEqual(packet['nativeResponse']['nonce0'],self.requests[1]['nonce0'])
        summary=json.loads(self.subject.current_mode_readiness_packet())
        self.assertEqual((summary['attemptCount'],summary['sampleCount'],summary['statusCode']),(2,1,5))

    def test_default_active_profile_still_uses_separate_single_call_budgets(self):
        with self.contexts(),patch.object(self.adapter,'Budget',wraps=self.adapter.Budget)as budgets, \
                patch.object(self.adapter,'WindowsRuntime',wraps=self.adapter.WindowsRuntime)as runtimes:
            first=self.subject.active_profile();second=self.subject.active_profile()
        self.assertEqual((len(self.spawned),budgets.call_count,runtimes.call_count,self.ready_count),(2,2,2,4))
        self.assertEqual(first['profile'],second['profile'])
        self.assertNotEqual(first['nativeObservation']['nonce0'],second['nativeObservation']['nonce0'])

    def test_cached_packet_is_bounded_numeric_and_rejects_extra_or_malformed_fields(self):
        with self.ready_contexts([self.empty()]):self.subject.current_mode_ready_profile()
        raw=self.subject.current_mode_readiness_packet();self.assertLessEqual(len(raw),4096)
        packet=json.loads(raw)
        self.assertEqual((packet['sampleCount'],packet['statusCode'],packet['firstModeKnown'],packet['lastModeKnown']),(3,2,0,0))
        self.assertEqual((packet['sourceQualified'],packet['authority'],packet['acceptanceEligible'],packet['inputCallAttempts']),(0,0,0,0))
        self.subject._mode_ready_observation['private']='SYNTHETIC'
        self.assertEqual(json.loads(self.subject.current_mode_readiness_packet())['sampleCount'],0)

    def test_after_document_selector_calls_only_the_dedicated_native_method(self):
        def load(relative,name):
            spec=importlib.util.spec_from_file_location(name,ROOT/relative)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
        ime_module=load('e2e/windows_ime.py','synthetic_ready_windows_ime')
        with patch.dict(sys.modules,{'windows_ime':ime_module}):
            cases=load('e2e/native_ime_cases.py','synthetic_ready_native_ime_cases')
        calls=[];row={'mode':{},'profile':{}}
        attestor=SimpleNamespace(active_profile=lambda:calls.append('single')or row,
            current_mode_ready_profile=lambda:calls.append('ready')or row)
        ime=ime_module.MicrosoftKoreanTsfIme(SimpleNamespace(),attestor=attestor)
        with tempfile.TemporaryDirectory()as folder:
            harness=cases.NativeImeCases();harness.folder=Path(folder)
            self.assertIs(harness._ime_profile_call(ime,2,current_mode_ready=True),row)
            with self.assertRaises(ValueError):harness._ime_profile_call(ime,1,current_mode_ready=True)
        self.assertEqual(calls,['ready'])
        source=ast.parse((ROOT/'e2e/native_ime_cases.py').read_bytes())
        configure=next(n for n in ast.walk(source)if isinstance(n,ast.FunctionDef)and n.name=='_ime_configure')
        profile_calls=[n for n in ast.walk(configure)if isinstance(n,ast.Call)and isinstance(n.func,ast.Attribute)and n.func.attr=='_ime_profile_call']
        selected=[n for n in profile_calls if any(k.arg=='current_mode_ready'and isinstance(k.value,ast.Constant)and k.value.value is True for k in n.keywords)]
        self.assertEqual((len(profile_calls),len(selected)),(3,1))

    def test_only_the_complete_empty_prefix_is_retryable(self):
        good=self.empty();self.assertTrue(self.adapter._mode_ready_retryable(good))
        for key in self.adapter.protocol.MODE_FIELDS:
            if key=='modeEnumerationCount':continue
            value=dict(good);value[key]=value[key]+1
            self.assertFalse(self.adapter._mode_ready_retryable(value))
        for count in(0,1,65):
            self.assertFalse(self.adapter._mode_ready_retryable({**good,'modeEnumerationCount':count}))
        self.assertFalse(self.adapter._mode_ready_retryable({**good,'modeOpen':True}))

    def test_tick_expiry_alone_blocks_any_subsequent_worker(self):
        with self.ready_contexts([self.empty()]):
            self.after_pause=lambda:setattr(self.native,'now',35000)
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)
        self.assertEqual(json.loads(self.subject.current_mode_readiness_packet())['errorCode'],12)

    def test_mutating_shared_limits_cannot_extend_the_original_deadline(self):
        with self.ready_contexts([self.empty()]):
            def changed():
                self.native.budget.deadline+=30;self.native.budget.tick_limit+=30000
            self.after_pause=changed
            with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
        self.assertEqual(len(self.spawned),1)
        self.assertEqual(json.loads(self.subject.current_mode_readiness_packet())['deadlineTick'],35000)

    def test_pending_or_unproved_root_between_attempts_cannot_start_worker_two(self):
        for kind in('worker','thread','directory','unusable','root'):
            self.setUp()
            with self.ready_contexts([self.empty()]):
                def changed():
                    if kind=='root':self.adapter._UNPROVED_ROOTS.add((100,1000))
                    elif kind=='unusable':self.subject.unusable=True
                    else:setattr(self.subject,'pending_'+kind,object())
                self.after_pause=changed
                with self.assertRaises(self.adapter.TsfProfileError):self.subject.current_mode_ready_profile()
            self.assertEqual(len(self.spawned),1)

    def test_profile_anchor_change_after_a_valid_second_reply_is_rejected(self):
        with self.ready_contexts([self.empty(),None]):
            self.after_pause=lambda:self.readiness['profile']['component'].update(sha256='c'*64)
            with self.assertRaises(self.adapter.TsfProfileError)as caught:self.subject.current_mode_ready_profile()
        self.assertEqual((len(self.spawned),caught.exception.code),(2,10))

    def test_typed_closed_mode_is_accepted_without_normalizing_unknown(self):
        with self.ready_contexts([dict(modeOpen=0)]):row=self.subject.current_mode_ready_profile()
        self.assertIs(self.adapter.protocol.require_current_mode(row['mode']),False)
        self.assertEqual((len(self.spawned),row['mode']['modeKnown'],row['mode']['modeOpenType']),(1,1,3))


if __name__=='__main__':unittest.main()
