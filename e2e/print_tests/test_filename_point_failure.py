"""Scratch candidate only: actual method/policy AST with synthetic native callees."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import time
import types
import unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1]
RED=False

ORIGINAL_SHA256={'native_document_windows.py': '44e6a1da5f4e55fd22c4c9821fddda8ac4b502435c663c4206b15706293844cb', 'native_document_policy.py': 'c97769f7ea5eb4bb9f94ba294243707511b36873983e5bc5928e921e66c9d572'}
CANDIDATE_SHA256={'native_document_windows.py': '8d1f9d93175ca576a9aa5461dae57a837043dced4bf3f5520f19c12173bba76a', 'native_document_policy.py': 'dcf8524668a96dc73217d40ae33997b9973f3801bbfaa42cc2b7c11f52f6bf5b'}
SEALED_BLOCKS={
 'native_document_windows.py':('            # BEGIN FILENAME_POINT_FAILURE_HOOK_V1\n','            # END FILENAME_POINT_FAILURE_HOOK_V1\n','3747cff251d19891b60e28d14cd5864c64a8ec3bfab72a44ebe282da91666a79'),
 'native_document_policy.py':('\n# BEGIN FILENAME_POINT_FAILURE_POLICY_V1\n','# END FILENAME_POINT_FAILURE_POLICY_V1\n','d19c1189f3dfe0ce6a4649030443c9bcb5f8ce7b43d2a003c33d5d210fba161b'),
}
KEY_PROBES=[]
def source_bytes(name,original=False):
    if name not in ORIGINAL_SHA256:raise ValueError(1)
    raw=(ROOT/name).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=CANDIDATE_SHA256[name]:raise ValueError(1)
    if not original:return raw
    begin,end,pinned=SEALED_BLOCKS[name];begin=begin.encode();end=end.encode()
    if raw.count(begin)!=1 or raw.count(end)!=1:raise ValueError(1)
    first=raw.index(begin);last=raw.index(end,first)+len(end);block=raw[first:last]
    if hashlib.sha256(block).hexdigest()!=pinned:raise ValueError(1)
    restored=raw[:first]+raw[last:]
    if hashlib.sha256(restored).hexdigest()!=ORIGINAL_SHA256[name]:raise ValueError(1)
    return restored

def method(raw):
    tree=ast.parse(raw)
    for c in tree.body:
        if isinstance(c,ast.ClassDef):
            for n in c.body:
                if isinstance(n,ast.FunctionDef)and n.name=='before_filename_input':return n
    raise AssertionError()
def policy():
    tree=ast.parse(source_bytes('native_document_policy.py'))
    nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name in('_window','require_filename_control','filename_point_failure_observation')]
    ns={};exec(compile(ast.Module(body=nodes,type_ignores=[]),'candidate_policy.py','exec'),ns);return ns

def values():
    common=dict(pid=170001,tid=180002,visible=True,enabled=True,root=1300003,owners=[1100004])
    child=dict(common,hwnd=1400005,cls='Edit');combo=dict(common,hwnd=1400006,cls='ComboBox')
    dialog=dict(common,hwnd=1300003,cls='#32770',root=1300003)
    return child,deepcopy(child),dialog,combo

def helper_args():
    child,hit,dialog,_=values()
    return [child,hit,dialog,dialog['hwnd'],[100,120,300,140],[0,0,400,300],[10,20,410,320],[100,120,300,140],(200,130)]

def run_method(candidate=True,*,change=None,record_fault=False,helper_fault=False):
    ns=policy();child,hit,row,combo=values()
    if change:hit.update(change)
    elif change is None:hit['hwnd']+=1
    before=deepcopy((child,hit,row,combo));trace=[];records=[];primary_calls=[]
    class Primary(AssertionError):
        def __str__(self):raise AssertionError('No primary text')
        def __repr__(self):raise AssertionError('No primary repr')
    primary=Primary()
    def assertion(unused):primary_calls.append(1);return primary
    ns['AssertionError']=assertion
    tree=method(source_bytes('native_document_windows.py',original=not candidate))
    exec(compile(ast.Module(body=[tree],type_ignores=[]),'actual_before_filename_input.py','exec'),ns)
    class Rect:
        def __init__(self,a,b,c,d):self.left,self.top,self.right,self.bottom=a,b,c,d
    class Parent:
        handle=combo['hwnd']
        def class_name(self):trace.append(4);return'ComboBox'
    class Control:
        handle=child['hwnd']
        def parent(self):trace.append(2);return Parent()
        def process_id(self):trace.append(3);return row['pid']
        def class_name(self):trace.append(5);return'Edit'
        def rectangle(self):trace.append(7);return Rect(100,120,300,140)
    class Dialog:
        def client_rect(self):trace.append(8);return Rect(0,0,400,300)
        def client_to_screen(self,p):trace.append(9);return(p[0]+10,p[1]+20)
        def window_text(self):trace.append(13);return'SYNTHETIC_TITLE'
    class Probe:
        def __init__(self):self.index=0
        def window(self,hwnd):
            self.index+=1;trace.append(1)
            expected=(child,combo,hit)[self.index-1]
            if hwnd!=expected['hwnd']:raise AssertionError()
            return expected
        def parent(self,hwnd):trace.append(6);return combo['hwnd']
        def hit(self,p):trace.append(10);return hit['hwnd']
        def foreground(self):trace.append(11);return row['hwnd']
    def record(operation,packet):
        trace.append(12)
        if operation!='filename-point-failure-numeric':raise AssertionError()
        records.append(packet)
        if record_fault:raise KeyboardInterrupt()
    def dialog_live(unused):trace.append(0);return row
    owner=types.SimpleNamespace(probe=Probe(),_record=record)
    self=types.SimpleNamespace(owner=owner,_dialog_live=dialog_live,key='SYNTHETIC_KEY',picker_purpose='save')
    module=types.ModuleType('native_document_policy')
    if helper_fault:
        def broken(*unused):raise KeyboardInterrupt()
        module.filename_point_failure_observation=broken
    else:module.filename_point_failure_observation=ns['filename_point_failure_observation']
    numeric=dict(stageCode=0,knownMask=0,passedMask=0,hitMatchesChild=-1,foregroundMatchesDialog=-1)
    result=None;error=None
    with mock.patch.dict(sys.modules,{'native_document_policy':module}):
        try:result=ns['before_filename_input'](self,Dialog(),Control(),_numeric=numeric)
        except BaseException as caught:error=caught
    return dict(result=result,error=error,primary=primary,primaryCalls=primary_calls,trace=trace,records=records,numeric=numeric,rowsUnchanged=(child,hit,row,combo)==before)

class CandidateTests(unittest.TestCase):
    def test_actual_failure_branch_records_once_without_extra_queries(self):
        baseline=run_method(False);candidate=run_method(not RED)
        self.assertEqual(len(candidate['records']),1)
        self.assertIs(candidate['error'],candidate['primary']);self.assertEqual(candidate['primaryCalls'],[1])
        self.assertEqual([x for x in candidate['trace']if x!=12],baseline['trace'])
        self.assertEqual(candidate['trace'].count(1),3);self.assertEqual(candidate['trace'].count(10),1);self.assertEqual(candidate['trace'].count(11),1)
        self.assertEqual(candidate['numeric'],dict(stageCode=6,knownMask=4095,passedMask=4095,hitMatchesChild=0,foregroundMatchesDialog=-1))
        packet=candidate['records'][0]
        self.assertEqual((packet['knownFieldMask'],packet['differentFieldMask'],packet['alreadyReadForegroundEqualsDialog']),(255,1,1))
        self.assertEqual((packet['sameGenerationKnown'],packet['originalForegroundPredicateEvaluationKnown']),(0,0))
        self.assertTrue(candidate['rowsUnchanged'])
    def test_sealed_inverse_restores_whole_source_and_original_method_asts(self):
        for name in ('native_document_windows.py','native_document_policy.py'):
            restored=source_bytes(name,True)
            self.assertEqual(hashlib.sha256(restored).hexdigest(),ORIGINAL_SHA256[name])
        a=method(source_bytes('native_document_windows.py',True));b=method(source_bytes('native_document_windows.py'))
        def gate(n):return next(x for x in ast.walk(n)if isinstance(x,ast.If)and any(isinstance(t,ast.Name)and t.id=='observed_failure'for t in ast.walk(x.test)))
        self.assertEqual(ast.dump(gate(a).test,include_attributes=False),ast.dump(gate(b).test,include_attributes=False))
        self.assertEqual(ast.dump(gate(a).body[-1],include_attributes=False),ast.dump(gate(b).body[-1],include_attributes=False))
    def test_eight_field_changes_distinguish_same_hwnd_and_preserve_callee_count(self):
        changes=[('hwnd',1400007),('pid',170009),('tid',180009),('cls','SYNTHETIC_OTHER_CLASS'),('visible',False),('enabled',False),('root',1300009),('owners',[1100009])]
        for index,(key,value)in enumerate(changes):
            with self.subTest(fieldCode=index):
                r=run_method(True,change={key:value});packet=r['records'][0]
                self.assertEqual(packet['differentFieldMask'],1<<index)
                self.assertEqual(packet['fieldEqualStates'],[0 if i==index else 1 for i in range(8)])
                self.assertEqual(packet['rowFieldSetsExact'],[1,1,1])
                self.assertEqual((packet['knownFieldMask'],r['numeric']['foregroundMatchesDialog']),(255,-1))
                self.assertEqual((r['trace'].count(1),r['trace'].count(10),r['trace'].count(11)),(3,1,1))
                self.assertIs(r['error'],r['primary']);self.assertTrue(r['rowsUnchanged'])
    def test_success_path_is_unobserved_with_identical_queries_and_numeric5keys(self):
        a=run_method(False,change={});b=run_method(True,change={})
        self.assertIsNone(a['error']);self.assertIsNone(b['error'])
        self.assertEqual(a['result'],b['result']);self.assertEqual(a['trace'],b['trace']);self.assertEqual(b['records'],[])
        self.assertEqual(b['numeric'],dict(stageCode=7,knownMask=4095,passedMask=4095,hitMatchesChild=1,foregroundMatchesDialog=1))
    def test_record_or_helper_baseexception_never_replaces_original_exception(self):
        baseline=run_method(False)
        for options in (dict(record_fault=True),dict(helper_fault=True)):
            with self.subTest(kind=len(options)):
                r=run_method(True,**options);self.assertIs(r['error'],r['primary']);self.assertEqual(r['primaryCalls'],[1])
                self.assertEqual([x for x in r['trace']if x!=12],baseline['trace']);self.assertEqual(r['numeric'],baseline['numeric'])
    def test_partial_fields_are_unknown_and_malformed_geometry_never_fabricates_data(self):
        h=policy()['filename_point_failure_observation'];a=helper_args();saved=deepcopy(a)
        del a[1]['pid'];a[1]['tid']=True;value=h(*a)
        self.assertEqual(value['fieldEqualStates'][1:3],[-1,-1]);self.assertEqual(value['knownFieldMask'],255-2-4)
        self.assertEqual(value['differentFieldMask'],0);self.assertEqual(value['rowFieldSetsExact'],[1,0,1])
        for index,bad in [(4,[0,0,0,1]),(5,[0,0,True,1]),(6,[0,0,float('nan'),1]),(7,[100,120,299,140]),(8,[100,120])]:
            args=helper_args();args[index]=bad;self.assertIsNone(h(*args))
        self.assertEqual(helper_args(),saved)
        args=helper_args();args[3]=True;self.assertEqual(h(*args)['alreadyReadForegroundEqualsDialog'],-1)
    def test_closed_numeric_packet_under4096_and_no_dynamic_identifiers_or_strings(self):
        h=policy()['filename_point_failure_observation'];args=helper_args()
        for row in args[:3]:row['cls']='SYNTHETIC_UNAPPROVED_CLASS';row['privateInput']='SYNTHETIC_PRIVATE_INPUT'
        value=h(*args)
        def numeric(v):return all(numeric(x)for x in v.values())if type(v)is dict else all(numeric(x)for x in v)if type(v)is list else type(v)is int
        self.assertTrue(numeric(value));raw=json.dumps(value,ensure_ascii=True,separators=(',',':')).encode()
        self.assertLessEqual(len(raw),4096);self.assertNotIn(b'SYNTHETIC_',raw)
        for number in(170001,180002,1300003,1400005,1100004):self.assertNotIn(str(number).encode(),raw)
        self.assertEqual(value['classRoleCodes'],[0,0,0]);self.assertEqual(value['rowFieldSetsExact'],[0,0,0])

    def test_exact_dict_nonstring_collision_key_rejected_before_hash_or_equality(self):
        state={'armed':False,'hashCalls':0,'equalityCalls':0}
        class Key:
            def __hash__(self):
                if state['armed']:
                    state['hashCalls']+=1
                    raise KeyboardInterrupt()
                return hash('hwnd')
            def __eq__(self,other):
                if state['armed']:
                    state['equalityCalls']+=1
                    raise KeyboardInterrupt()
                return False
        args=helper_args();bad=Key();row={bad:1};row.update(args[1]);args[1]=row
        self.assertIs(type(row),dict)
        state['armed']=True;returned=False;value=object()
        try:value=policy()['filename_point_failure_observation'](*args);returned=True
        except BaseException:pass
        KEY_PROBES.append(dict(hashCalls=state['hashCalls'],equalityCalls=state['equalityCalls'],returnedNone=int(returned and value is None)))
        self.assertEqual((state['hashCalls'],state['equalityCalls']),(0,0))
        self.assertTrue(returned);self.assertIsNone(value)

class NumericResult(unittest.TestResult):
    def __init__(self):super().__init__();self.closed=[]
    def addError(self,t,e):self.errors.append((t,''));self.closed.append(dict(test=t._testMethodName,kind=1,errorType=e[0].__name__))
    def addFailure(self,t,e):self.failures.append((t,''));self.closed.append(dict(test=t._testMethodName,kind=2,errorType=e[0].__name__))
    def addSubTest(self,t,s,e):
        if e is not None:self.addFailure(t,e)if issubclass(e[0],t.failureException)else self.addError(t,e)
if __name__=='__main__':
    r=NumericResult();start=time.monotonic()
    suite=unittest.TestSuite([CandidateTests('test_exact_dict_nonstring_collision_key_rejected_before_hash_or_equality')])if sys.argv[1:]==['--only-key-guard']else unittest.defaultTestLoader.loadTestsFromTestCase(CandidateTests)
    suite.run(r);value=dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),skipped=len(r.skipped),seconds=round(time.monotonic()-start,3),descriptors=r.closed,keyProbes=KEY_PROBES,actualQueries=0,actualInput=0)
    print(json.dumps(value,separators=(',',':')))
    raise SystemExit(0 if r.wasSuccessful()else 1)
