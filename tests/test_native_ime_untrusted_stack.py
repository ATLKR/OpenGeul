"""Synthetic V8 listener/cache boundaries; never Windows IME qualification."""
from pathlib import Path
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'e2e'))
import windows_ime as ime
import native_ime_cases as cases


FIELDS={'schemaVersion','diagnosticOnly','acceptanceEligible','sourceQualified',
    'eventObserved','captureAttempted','available','overflow','unsupported','exception',
    'observedCallerFrameCount','scriptRole','sourceKnown','line','column'}


def cache(**changes):
    value=dict.fromkeys(FIELDS,0)
    value.update(schemaVersion=1,diagnosticOnly=1,**changes)
    return value


class Page:
    def __init__(self,payload):self.payload=payload;self.calls=[]
    def evaluate(self,script,key):
        self.calls.append((script,key))
        return self.payload


RUNNER=r'''
const fs=require('node:fs');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const OriginalError=Error;OriginalError.stackTraceLimit=4;
let listener=null,captureCalls=0,skipMatched=true,listenerExcluded=true;
const originalCapture=OriginalError.captureStackTrace;
class Area extends EventTarget {
  addEventListener(type,fn,...rest){if(type==='compositionend')listener=fn;return super.addEventListener(type,fn,...rest);}
  // Node 24's boolean removal option differs from the browser DOM contract.
  removeEventListener(type,fn,options){return super.removeEventListener(type,fn,{capture:options===true});}
}
const area=new Area();globalThis.document={querySelector:()=>area,activeElement:area};
globalThis.window={};const key='SYNTHETIC_OBSERVER';
function run(script){return new Function('key','return ('+script+')(key)')(key);}
run(input.init);
OriginalError.captureStackTrace=function(error,skip){
  captureCalls++;skipMatched=skipMatched&&skip===listener;
  originalCapture(error,skip);
  listenerExcluded=listenerExcluded&&!/\bat observe\b/.test(error.stack);
  if(input.mode==='getter-throw')Object.defineProperty(error,'stack',{get(){throw new OriginalError('SYNTHETIC');}});
  else if(input.mode==='non-string')Object.defineProperty(error,'stack',{get(){return [];}});
  else if(input.mode==='oversize')Object.defineProperty(error,'stack',{get(){return 'Error\n    at '+'.'.repeat(4097);}});
  else if(input.mode==='bad-format')Object.defineProperty(error,'stack',{get(){return 'Error\nnot a V8 frame';}});
  else if(/^frames[089]$/.test(input.mode)){
    const n=Number(input.mode.slice(6));
    Object.defineProperty(error,'stack',{get(){return 'Error'+Array.from({length:n},()=> '\n    at SYNTHETIC (https://unapproved.invalid/private?query=hidden#hash:1:2)').join('');}});
  }
};
if(input.mode==='unsupported')OriginalError.captureStackTrace=undefined;
if(input.mode==='constructor-throw'){
  function ThrowingError(){throw new OriginalError('SYNTHETIC');}
  ThrowingError.captureStackTrace=OriginalError.captureStackTrace;globalThis.Error=ThrowingError;
}
function emit(trusted=false){
  if(trusted){listener({type:'compositionend',isTrusted:true,data:'SYNTHETIC_ONLY'});return;}
  const event=new Event('compositionend');Object.defineProperty(event,'data',{value:'SYNTHETIC_ONLY'});
  area.dispatchEvent(event);
}
emit(input.mode==='trusted');emit(input.mode==='trusted');
const payload=run(input.read),held=window[key],before=held.receipt.events.length;
run(input.close);emit();
const result={cache:payload.untrustedEndStack??null,events:payload.events.length,
  originalData:payload.events.every(e=>e.data==='SYNTHETIC_ONLY'),captureCalls,
  skipMatched,listenerExcluded,windowDeleted:window[key]===undefined,
  cleanupStable:held.receipt.events.length===before};
process.stdout.write(JSON.stringify(result));
'''


class UntrustedEndStackTests(unittest.TestCase):
    def observer(self,payload=None):
        page=Page(payload or {'events':[],'overflow':False})
        keyboard=SimpleNamespace(ready=lambda:None)
        return ime.CompositionObserver(page,keyboard),page

    def scripts(self):
        observer,page=self.observer();observer.read();observer.close()
        self.assertEqual(len(page.calls),3)
        return dict(init=page.calls[0][0],read=page.calls[1][0],close=page.calls[2][0])

    def node(self,mode):
        node=shutil.which('node');self.assertIsNotNone(node,'Existing Node is required for the actual initializer boundary')
        environment={key:os.environ[key]for key in ('SystemRoot',)if key in os.environ}
        result=subprocess.run([node,'-e',RUNNER],input=json.dumps(dict(self.scripts(),mode=mode)),
            text=True,encoding='utf-8',stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            timeout=10,env=environment)
        self.assertEqual(result.returncode,0,'Synthetic Node initializer execution failed')
        return json.loads(result.stdout)

    def assert_non_authoritative(self,value):
        self.assertEqual(set(value),FIELDS)
        self.assertTrue(all(type(number)is int for number in value.values()))
        self.assertEqual([value[k]for k in ('scriptRole','sourceKnown','line','column','acceptanceEligible','sourceQualified')],[0]*6)

    def test_actual_v8_capture_skips_the_listener_once_and_cleanup_still_removes_it(self):
        result=self.node('native');value=result['cache']
        self.assertIsInstance(value,dict,'Missing cached untrusted compositionend stack prefix')
        self.assert_non_authoritative(value)
        self.assertEqual((value['eventObserved'],value['captureAttempted'],value['available']),(1,1,1))
        self.assertTrue(0<value['observedCallerFrameCount']<=8)
        self.assertEqual(result['captureCalls'],1)
        self.assertTrue(all(result[k]for k in ('skipMatched','listenerExcluded','windowDeleted','cleanupStable','originalData')))
        self.assertEqual(result['events'],2)

    def test_trusted_end_has_no_diagnostic_attempt(self):
        result=self.node('trusted');value=result['cache'];self.assert_non_authoritative(value)
        self.assertEqual((value['eventObserved'],value['captureAttempted'],result['captureCalls']),(0,0,0))
        self.assertEqual(result['events'],2)

    def test_constructor_getter_and_unsupported_capture_preserve_original_events(self):
        for mode,flag in (('constructor-throw','exception'),('getter-throw','exception'),
                ('unsupported','unsupported'),('non-string','unsupported'),('bad-format','unsupported')):
            with self.subTest(mode=mode):
                result=self.node(mode);value=result['cache'];self.assert_non_authoritative(value)
                self.assertEqual((value['eventObserved'],value['captureAttempted'],value[flag],value['available']),(1,1,1,0))
                self.assertEqual(value['observedCallerFrameCount'],0)
                self.assertEqual(result['events'],2);self.assertTrue(result['originalData'])
                self.assertLessEqual(result['captureCalls'],1)

    def test_stack_and_frame_caps_export_no_source_location_or_url(self):
        for mode,count,overflow in (('frames0',0,0),('frames8',8,0),('frames9',0,1),('oversize',0,1)):
            with self.subTest(mode=mode):
                value=self.node(mode)['cache'];self.assert_non_authoritative(value)
                self.assertEqual((value['observedCallerFrameCount'],value['overflow'],value['available']),(count,overflow,1-overflow))
                self.assertNotIn('unapproved',json.dumps(value))

    def test_reader_uses_one_evaluate_and_returns_the_original_event_list(self):
        events=[{'type':'compositionend','isTrusted':False,'data':'SYNTHETIC_ONLY'}]
        value=cache(eventObserved=1,captureAttempted=1,available=1,observedCallerFrameCount=2)
        observer,page=self.observer({'events':events,'overflow':False,'untrustedEndStack':value})
        before=len(page.calls)
        self.assertIs(observer.read(),events);self.assertEqual(len(page.calls),before+1)
        self.assertEqual(observer.untrusted_end_stack_cache,value)
        self.assertIsNot(observer.untrusted_end_stack_cache,value)
        self.assertIs(events[0]['isTrusted'],False)

    def test_invalid_cache_is_unknown_and_cannot_gain_nominal_authority(self):
        valid=cache(eventObserved=1,captureAttempted=1,available=1,observedCallerFrameCount=2)
        values=[None,{},dict(valid,unexpected=0),dict(valid,available=True),dict(valid,observedCallerFrameCount=9),
            dict(valid,available=0),dict(valid,sourceKnown=1),dict(valid,scriptRole=1),dict(valid,line=1),
            dict(valid,column=1),dict(valid,acceptanceEligible=1),dict(valid,sourceQualified=1),
            dict(valid,overflow=1),dict(valid,captureAttempted=0),dict(valid,eventObserved=0)]
        for value in values:
            with self.subTest(shape=type(value).__name__):
                events=[];observer,page=self.observer({'events':events,'overflow':False,'untrustedEndStack':value})
                self.assertIs(observer.read(),events)
                packet=json.loads(ime.untrusted_end_stack_failure_packet(observer.untrusted_end_stack_cache))
                self.assertEqual(packet['cacheValid'],0)
                self.assertEqual(packet['available'],0)
                self.assertEqual(packet['observedCallerFrameCount'],0)
                self.assertEqual(packet['sourceKnown'],0)

    def test_packet_is_bounded_cached_only_and_does_not_change_original_trust_rejection(self):
        value=cache(eventObserved=1,captureAttempted=1,available=1,observedCallerFrameCount=8)
        raw=ime.untrusted_end_stack_failure_packet(value);packet=json.loads(raw)
        self.assertLessEqual(len(raw),4096)
        self.assertEqual((packet['cacheValid'],packet['cachedOnly'],packet['failureInstantObservation']),(1,1,0))
        self.assertEqual(packet['acceptanceEligible'],0)
        with self.assertRaisesRegex(AssertionError,'^IME event trust was not verified$'):
            ime.inspect_live_composition([{'type':'compositionstart','isTrusted':True,'data':''},
                {'type':'compositionend','isTrusted':False,'data':'SYNTHETIC_ONLY'}],'SYNTHETIC_ONLY')

    def test_failure_sidecar_reads_only_cached_numbers_and_preserves_the_primary(self):
        self.assertTrue(hasattr(cases.NativeImeCases,'_ime_untrusted_end_stack_failure'))
        value=cache(eventObserved=1,captureAttempted=1,available=1,observedCallerFrameCount=2)
        class Observer:
            untrusted_end_stack_cache=value
            def read(self):raise AssertionError('A failure sidecar must not read the DOM')
        with tempfile.TemporaryDirectory()as folder:
            case=cases.NativeImeCases();case.folder=Path(folder)
            primary=AssertionError('SYNTHETIC PRIMARY')
            try:raise primary
            except AssertionError:
                case._ime_untrusted_end_stack_failure(Observer())
                self.assertIs(sys.exception(),primary)
            packet=json.loads((case.folder/'ime-untrusted-end-stack.numeric.json').read_bytes())
            self.assertEqual(packet['observedCallerFrameCount'],2)
            with patch.object(Path,'open',side_effect=OSError('SYNTHETIC')):
                try:raise primary
                except AssertionError:
                    case._ime_untrusted_end_stack_failure(Observer())
                    self.assertIs(sys.exception(),primary)


if __name__=='__main__':unittest.main()
