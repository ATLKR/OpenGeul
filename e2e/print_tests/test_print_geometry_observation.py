"""Synthetic numeric print DOM observations; no actual browser or Windows print."""
from copy import deepcopy
from contextlib import contextmanager,ExitStack
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
MODULE=ROOT/'print_geometry_observation.py'
ORIGINAL_SHA256='4f77494bcaffb19a97bcdf44a0b7870eaad6aea06712195c4ade709668edc4dd'
ORIGINAL_PRINT_AST_SHA256='7e118c9dc2e36f946cc014ef6c80ab4d68ccbe32080a7b97658959b66131f3bb'
POSTIMAGE_SHA256='da1c7bae61a01c1b64335c88d07ecbff6d25f695766697974e71312eeb083a62'
BLOCK_SHA256='7f6f38390f71c39a3fcbea0b60264e9a2ce05f14017887b73b824bad6fe2eb75'
BLOCK=b'''            # BEGIN PRINT_GEOMETRY_OBSERVATION_V1
            try:
                if case['name'] in ('basic-hwp', 'basic-hwpx'):
                    from print_geometry_observation import observe_print_geometry
                    observe_print_geometry(session, case['name'], folder)
            except Exception:
                pass  # Optional numeric observation never changes the print result.
            # END PRINT_GEOMETRY_OBSERVATION_V1
'''

def without_geometry_observation(raw):
    # Strip just the one reviewed pre-dialog registration, then require the complete V1 file.
    event_block=b'''            # BEGIN OWNED BASIC PRINT EVENT
            if admission is None and case.get('name') in ('basic-hwp', 'basic-hwpx'):
                try:
                    from print_geometry_observation import arm_print_geometry
                    arm_print_geometry(resources, session, case['name'], folder)
                except Exception:
                    pass  # Optional. No retry, new input, or change to the print verdict.
            # END OWNED BASIC PRINT EVENT
'''
    if (type(raw) is not bytes or not 0<len(raw)<=1024*1024 or raw.count(event_block)!=1
            or hashlib.sha256(raw).hexdigest()!='cd86f637bfdee3f5a984884894dc5496a9a00cfcc7ebb2226812318305c5b47c'):
        raise ValueError(1)
    raw=raw.replace(event_block,b'',1)
    if (type(raw)is not bytes or not 0<len(raw)<=1024*1024 or raw.count(BLOCK)!=1
            or hashlib.sha256(BLOCK).hexdigest()!=BLOCK_SHA256
            or hashlib.sha256(raw).hexdigest()!=POSTIMAGE_SHA256):raise ValueError(1)
    restored=raw.replace(BLOCK,b'',1)
    if hashlib.sha256(restored).hexdigest()!=ORIGINAL_SHA256:raise ValueError(1)
    return restored

def helper():
    if not MODULE.is_file():return None
    spec=importlib.util.spec_from_file_location('synthetic_print_geometry',MODULE)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value

def snapshot():
    return dict(schemaVersion=1,failureCode=0,nodeVisits=5,fontStatusBefore=2,fontStatusAfter=2,
        rootDisplayCode=2,printMediaKnown=1,printMediaMatches=0,viewport=[800,600,1],pages=[dict(
        pageCode=1,viewBox=[0,0,793.7,1122.5],pageBoxState=5,pageBox=[0,0,793.7,1121],
        svgBoxState=5,svgBox=[0,0,793.7,1121],pageDisplayCode=2,svgDisplayCode=3,
        texts=[[1,10,20,1,50,12,1,5,[10,8,50,12],5,[1,0,0,1,0,0]]],
        paths=[[1,5,[10,20,30,40],5,[1,0,0,1,0,0]]])])

NODE_PROBE=r"""
const vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const S='http://www.w3.org/2000/svg';
const raw=()=>{throw new Error('BANNED_SOURCE_CONTENT');};
function element(tag,options={}) {
 const node={localName:tag,namespaceURI:S,isConnected:true,children:[],parentElement:null,
  classList:{contains:name=>name==='hop-print-page'},
  hasAttribute:name=>name==='viewBox'||name==='textLength',
  getBoundingClientRect:()=>({x:0,y:0,width:793.7,height:1121}),
  getBBox:()=>({x:10,y:8,width:50,height:12}),
  getCTM:()=>({a:1,b:0,c:0,d:1,e:0,f:0}),
  x:{baseVal:{numberOfItems:1,getItem:()=>({value:10})}},
  y:{baseVal:{numberOfItems:1,getItem:()=>({value:20})}},
  textLength:{baseVal:{value:50}},viewBox:{baseVal:{x:0,y:0,width:793.7,height:1122.5}},
  getAttribute:raw,setAttribute:raw,appendChild:raw,remove:raw,
 };
 for(const key of ['textContent','innerHTML','outerHTML','d','href','src'])Object.defineProperty(node,key,{get:raw});
 Object.defineProperty(node,'firstElementChild',{get:()=>node.children[0]??null});
 Object.defineProperty(node,'nextElementSibling',{get:()=>{
  if(!node.parentElement)return null;const list=node.parentElement.children;return list[list.indexOf(node)+1]??null;
 }});
 return Object.assign(node,options);
}
function add(parent,child){parent.children.push(child);child.parentElement=parent;return child;}
const root=element('div');root.namespaceURI='http://www.w3.org/1999/xhtml';
const pages=input.pages??1;
for(let p=0;p<pages;p++){
 const page=add(root,element('div'));page.namespaceURI='http://www.w3.org/1999/xhtml';
 const svg=add(page,element('svg'));
 for(let i=0;i<(input.texts??1);i++)add(svg,element('text'));
 for(let i=0;i<(input.paths??1);i++)add(svg,element('path'));
 if(input.hiddenRoot){
  page.getBoundingClientRect=svg.getBoundingClientRect=()=>({x:0,y:0,width:0,height:0});
  for(const node of svg.children){node.getCTM=()=>null;node.getBBox=()=>({x:0,y:0,width:0,height:0});}
 }
 if(input.nullCTM)for(const node of svg.children)node.getCTM=()=>null;
 if(input.missingGeometry){
  delete page.getBoundingClientRect;delete svg.getBoundingClientRect;
  for(const node of svg.children){delete node.getBBox;delete node.getCTM;}
 }
 if(input.largeGeometry)for(const node of svg.children){
  node.getBBox=()=>({x:999999.999,y:-999999.999,width:999999.999,height:999999.999});
  node.getCTM=()=>({a:999999.999,b:999999.999,c:999999.999,d:999999.999,e:999999.999,f:999999.999});
  node.x.baseVal.getItem=()=>({value:999999.999});node.y.baseVal.getItem=()=>({value:999999.999});
  node.textLength.baseVal.value=999999.999;
 }
 if(input.badNumber)svg.viewBox.baseVal.width=NaN;
 if(input.throwBBox)svg.children[0].getBBox=()=>{throw {get message(){throw 1;},toString(){throw 1;}};};
 if(input.ambiguousX)svg.children[0].x.baseVal.numberOfItems=2;
 if(input.nodes)for(let i=0;i<input.nodes;i++)add(svg,element('g'));
}
let fontReads=0;
const document={fonts:{get status(){const values=input.fonts??['loaded','loaded'];return values[Math.min(fontReads++,1)];}},querySelectorAll:selector=>{
 if(selector!=='#hop-print-root')throw new Error('UNEXPECTED_SELECTOR');
 return input.roots===0?[]:input.roots===2?[root,root]:[root];
}};
const context={document,innerWidth:800,innerHeight:600,devicePixelRatio:1,
 matchMedia:query=>{if(query!=='print')throw new Error('UNEXPECTED_MEDIA');return{matches:input.printMedia===true};},
 getComputedStyle:node=>{
  if(input.throwFont&&node.localName==='text')throw {get message(){throw 1;},toString(){throw 1;}};
  return{display:node===root&&input.hiddenRoot?'none':node.localName==='svg'?'inline':'block',fontSize:'12px',fontFamily:input.family??'HCRBatang'};
 }};
const observe=vm.runInNewContext(input.expression,context,{timeout:1000});
const value=observe();process.stdout.write(JSON.stringify(value));
"""

def _node_probe_environment(environment, *, platform):
    if platform != 'nt':
        return {'PATH':'/usr/bin:/bin'}
    system_root=environment.get('SystemRoot')
    if (type(system_root) is not str or not 0<len(system_root)<=32767
            or any(ord(char)<32 or char in '<>"|?*' for char in system_root)):
        raise ValueError('Synthetic Node requires a valid Windows SystemRoot')
    root=PureWindowsPath(system_root)
    if (not root.is_absolute() or len(root.drive)!=2 or root.drive[1]!=':'
            or not root.drive[0].isascii() or not root.drive[0].isalpha()
            or '..' in root.parts or ':' in system_root[2:]):
        raise ValueError('Synthetic Node requires a valid Windows SystemRoot')
    return {'SystemRoot':system_root,'PATH':str(root/'System32')}

@contextmanager
def bounded_bindings(module,*,error=None,bad_signature=False):
    calls=[];token=object()
    class Channel:
        def evaluateExpression(self,expression,isFunction,arg,timeout=0):
            if isFunction is not None:raise AssertionError('Unexpected function flag')
            calls.append(('evaluateExpression',timeout,dict(expression=expression,arg=deepcopy(arg)),False,None))
            async def result():
                if error is not None:raise error
                return {'value':token}
            return result()
    if bad_signature:
        def unsupported(self,expression,arg):raise AssertionError('Unsupported channel must not run')
        Channel.evaluateExpression=unsupported
    class ImplPage:pass
    class ImplFrame:pass
    class Frame:
        def _sync(self,awaitable):
            iterator=awaitable.__await__()
            try:next(iterator)
            except StopIteration as done:return done.value
            raise AssertionError('Synthetic RPC unexpectedly yielded')
    class Page:
        def evaluate(self,*args,**kwargs):raise AssertionError('Unbounded fallback is forbidden')
    page=Page();frame=Frame();impl=ImplFrame();owner=ImplPage();channel=Channel()
    page._impl_obj=owner;page.main_frame=frame;frame._impl_obj=impl
    owner._main_frame=impl;impl._page=owner;impl._channel=channel;channel._object=impl
    def serialize_argument(arg,register_callback=None):
        if arg is not None or register_callback is not None:raise AssertionError('Unexpected evaluator argument')
        return {'value':{'v':'null'},'handles':[]}
    def parse_result(value):
        if value is not token:raise AssertionError('Unexpected response decoder boundary')
        return snapshot()
    bindings=(Page,Frame,ImplPage,ImplFrame,Channel,serialize_argument,parse_result)
    with mock.patch.object(module,'_runtime_bindings',return_value=bindings,create=True):yield page,calls

class GeometryTests(unittest.TestCase):
    def module(self):
        value=helper();self.assertIsNotNone(value,'Missing numeric geometry observer');return value
    def node(self,**options):
        module=self.module();node=shutil.which('node')
        self.assertIsNotNone(node,'Node is required for actual JavaScript execution')
        result=subprocess.run([node,'-e',NODE_PROBE],input=json.dumps(dict(expression=module.OBSERVATION_JS,**options)).encode(),
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=5,env=_node_probe_environment(os.environ,platform=os.name))
        self.assertEqual(result.returncode,0,'Synthetic JavaScript DOM observation failed')
        self.assertLessEqual(len(result.stdout),16384)
        return json.loads(result.stdout)
    def test_closed_numeric_snapshot_roundtrip(self):
        m=self.module();packet=m.make_packet(5,snapshot());raw=m.packet_bytes(packet)
        self.assertEqual(m.read_packet(raw),packet)
        self.assertEqual((packet['caseCode'],packet['syntheticOnly'],packet['sourceReportedOnly'],packet['qualification'],packet['fontIdentityKnown']),(5,1,1,0,0))
        self.assertLessEqual(len(raw),16384)
    def test_real_javascript_reads_standard_geometry_without_raw_content(self):
        m=self.module();value=self.node();packet=m.make_packet(6,value)
        self.assertEqual((value['failureCode'],len(value['pages']),value['pages'][0]['texts'][0][6]),(0,1,1))
        raw=m.packet_bytes(packet)
        self.assertNotIn(b'HCRBatang',raw);self.assertNotIn(b'BANNED_SOURCE_CONTENT',raw)
        self.assertNotIn(b'TimesNewRoman',m.packet_bytes(m.make_packet(5,self.node(family='TimesNewRoman'))))
        self.assertEqual(self.node(family='SYNTHETIC_UNAPPROVED_FONT')['pages'][0]['texts'][0][6],0)
        self.assertEqual(self.node(family='"HCR Batang"')['pages'][0]['texts'][0][6],1)
        self.assertEqual(self.node(family="'Times New Roman'")['pages'][0]['texts'][0][6],3)
        self.assertEqual(self.node(family='HCR Batang, Arial')['pages'][0]['texts'][0][6],0)
        fonts=self.node(fonts=['loading','loaded'])
        self.assertEqual((fonts['fontStatusBefore'],fonts['fontStatusAfter']),(1,2))
    def test_hidden_root_keeps_svg_attributes_and_marks_empty_layout_unknown_ctm(self):
        m=self.module();value=self.node(hiddenRoot=True)
        self.assertEqual(value['failureCode'],0)
        self.assertEqual((value['rootDisplayCode'],value['printMediaKnown'],value['printMediaMatches']),(1,1,0))
        page=value['pages'][0]
        self.assertEqual((page['pageBoxState'],page['pageBox'],page['svgBoxState'],page['svgBox']),(4,[0,0,0,0],4,[0,0,0,0]))
        self.assertEqual(page['viewBox'],[0,0,793.7,1122.5])
        text=page['texts'][0]
        self.assertEqual((text[1],text[2],text[5]),(10,20,12))
        self.assertEqual((text[7],text[8],text[9],text[10]),(4,[0,0,0,0],4,[]))
        self.assertEqual(m.make_packet(5,value)['qualification'],0)
    def test_nullable_ctm_does_not_invent_identity_or_discard_measured_bbox(self):
        m=self.module();value=self.node(nullCTM=True)
        self.assertEqual(value['failureCode'],0)
        text=value['pages'][0]['texts'][0];path=value['pages'][0]['paths'][0]
        self.assertEqual((text[7],text[8],text[9],text[10]),(5,[10,8,50,12],4,[]))
        self.assertEqual((path[1],path[2],path[3],path[4]),(5,[10,8,50,12],4,[]))
        m.make_packet(6,value)
        value=self.node(throwBBox=True)
        self.assertEqual(value['failureCode'],0)
        text=value['pages'][0]['texts'][0]
        self.assertEqual((text[7],text[8],text[9]),(2,[],5))
        m.make_packet(5,value)
        value=self.node(missingGeometry=True)
        self.assertEqual(value['failureCode'],0)
        text=value['pages'][0]['texts'][0]
        self.assertEqual((text[7],text[8],text[9],text[10]),(1,[],1,[]))
        self.assertEqual((value['pages'][0]['pageBoxState'],value['pages'][0]['pageBox']),(1,[]))
        m.make_packet(5,value)
    def test_javascript_absence_ambiguity_exception_and_limits_are_numeric(self):
        m=self.module()
        for options in(dict(roots=0),dict(roots=2),dict(pages=7),dict(texts=65),dict(nodes=4097),
                dict(badNumber=True),dict(throwFont=True),dict(ambiguousX=True)):
            with self.subTest(code=len(options)):
                value=self.node(**options);self.assertNotEqual(value['failureCode'],0)
                self.assertEqual((value['pages'],value['viewport']),([],[]));m.make_packet(5,value)
    def test_strict_shape_bool_nonfinite_width_and_unknown_fields_reject(self):
        m=self.module();values=[]
        for value in(True,float('nan'),float('inf'),'SYNTHETIC_PRIVATE'):
            item=snapshot();item['pages'][0]['texts'][0][1]=value;values.append(item)
        item=snapshot();item['pages'][0]['viewBox'][2]=0;values.append(item)
        item=snapshot();item['pages'][0]['texts'][0][6]=5;values.append(item)
        item=snapshot();item['pages'][0]['extra']='SYNTHETIC_PRIVATE';values.append(item)
        item=snapshot();item['viewport'].append(1);values.append(item)
        item=snapshot();item['fontStatusBefore']=True;values.append(item)
        item=snapshot();item['fontStatusAfter']=3;values.append(item)
        for index,value in enumerate(values):
            with self.subTest(index=index),self.assertRaises(m.GeometryError):m.make_packet(5,value)
        with self.assertRaises(m.GeometryError):m.make_packet(True,snapshot())
        with self.assertRaises(m.GeometryError):m.make_packet(4,snapshot())
    def test_closed_failures_do_not_admit_partial_geometry_or_text(self):
        m=self.module();value=dict(schemaVersion=1,failureCode=6,nodeVisits=1,fontStatusBefore=0,fontStatusAfter=0,
            rootDisplayCode=0,printMediaKnown=0,printMediaMatches=0,viewport=[],pages=[])
        packet=m.make_packet(5,value);self.assertEqual(packet['observationKnown'],0)
        value['pages']=snapshot()['pages']
        with self.assertRaises(m.GeometryError):m.make_packet(5,value)
    def test_parser_rejects_duplicate_keys_dynamic_strings_and_byte_cap(self):
        m=self.module();raw=m.packet_bytes(m.make_packet(5,snapshot()))
        for value in(raw.rstrip()[:-1]+b',"schemaVersion":1}',b'{"SYNTHETIC_PRIVATE":NaN}',raw+b' '*16384):
            with self.assertRaises(m.GeometryError):m.read_packet(value)
        packet=m.make_packet(5,snapshot());packet['qualification']=True
        with self.assertRaises(m.GeometryError):m.packet_bytes(packet)
    def test_unavailable_geometry_cannot_be_healed_with_identity_or_coordinates(self):
        m=self.module();values=[]
        item=snapshot();item['pages'][0]['texts'][0][9]=4;values.append(item)
        item=snapshot();item['pages'][0]['pageBoxState']=1;values.append(item)
        item=snapshot();item['pages'][0]['paths'][0][1]=4;values.append(item)
        item=snapshot();item['printMediaKnown']=0;item['printMediaMatches']=1;values.append(item)
        for index,value in enumerate(values):
            with self.subTest(index=index),self.assertRaises(m.GeometryError):m.make_packet(5,value)
    def test_same_frame_channel_gets_fixed_timeout_and_no_unbounded_fallback(self):
        m=self.module();self.assertTrue(callable(getattr(m,'observe_print_geometry',None)),'Missing bounded observation')
        with tempfile.TemporaryDirectory()as folder,bounded_bindings(m)as(page,calls):
            self.assertTrue(m.observe_print_geometry(SimpleNamespace(page=page),'basic-hwp',Path(folder)))
            self.assertEqual(len(calls),1)
            method,timeout,params,internal,title=calls[0]
            self.assertEqual((method,timeout,internal,title),('evaluateExpression',1000,False,None))
            self.assertEqual(params,{'expression':m.OBSERVATION_JS,'arg':{'value':{'v':'null'},'handles':[]}})
            packet=m.read_packet((Path(folder)/m.FILENAME).read_bytes())
            self.assertEqual((packet['caseCode'],packet['observationKnown']),(5,1))
    def test_unsupported_signature_or_rpc_error_is_numeric_and_noninterfering(self):
        m=self.module();self.assertTrue(callable(getattr(m,'observe_print_geometry',None)),'Missing bounded observation')
        class Primary(Exception):
            def __str__(self):raise AssertionError('No exception text')
            def __repr__(self):raise AssertionError('No exception repr')
        for bad_signature,error,expected in((True,None,8),(False,Primary(),9)):
            with tempfile.TemporaryDirectory()as folder,bounded_bindings(m,error=error,bad_signature=bad_signature)as(page,calls):
                self.assertTrue(m.observe_print_geometry(SimpleNamespace(page=page),'basic-hwpx',Path(folder)))
                value=m.read_packet((Path(folder)/m.FILENAME).read_bytes())
                self.assertEqual((value['caseCode'],value['observationKnown'],value['snapshot']['failureCode']),(6,0,expected))
                self.assertEqual(len(calls),int(not bad_signature))
    def test_exact_basic_scope_exclusive_file_and_unsupported_runtime(self):
        m=self.module();session=SimpleNamespace(page=object())
        with tempfile.TemporaryDirectory()as folder,mock.patch.object(m,'bounded_snapshot',return_value=snapshot())as read:
            path=Path(folder)
            self.assertFalse(m.observe_print_geometry(session,'table-0',path));read.assert_not_called()
            self.assertTrue(m.observe_print_geometry(session,'basic-hwp',path));raw=(path/m.FILENAME).read_bytes()
            self.assertFalse(m.observe_print_geometry(session,'basic-hwp',path))
            self.assertEqual(read.call_count,1);self.assertEqual((path/m.FILENAME).read_bytes(),raw)
        # The real local Playwright is unsupported unless exactly 1.65.1; no page RPC follows.
        with tempfile.TemporaryDirectory()as folder,mock.patch.object(m,'_runtime_bindings',side_effect=m.GeometryError(8)):
            self.assertTrue(m.observe_print_geometry(session,'basic-hwpx',Path(folder)))
            self.assertEqual(m.read_packet((Path(folder)/m.FILENAME).read_bytes())['snapshot']['failureCode'],8)
    def test_javascript_output_cap_and_path_count_fail_closed(self):
        m=self.module()
        for options,code in((dict(texts=64,paths=64,largeGeometry=True),7),(dict(paths=65),5)):
            value=self.node(**options);self.assertEqual(value['failureCode'],code)
            self.assertLessEqual(len(m.packet_bytes(m.make_packet(5,value))),16384)
    def test_runtime_version_guard_never_admits_the_local_162_shape(self):
        m=self.module();version=SimpleNamespace(version='1.62.0')
        with mock.patch.dict(sys.modules,{'playwright._repo_version':version}):
            with self.assertRaises(m.GeometryError)as caught:m._runtime_bindings()
        self.assertEqual(caught.exception.code,8)
    def test_sealed_block_inverse_restores_original_whole_bytes_and_print_ast(self):
        raw=(ROOT/'virtual_print.py').read_text(encoding='utf-8').encode();restored=without_geometry_observation(raw)
        node=next(n for n in ast.parse(restored).body if isinstance(n,ast.FunctionDef)and n.name=='print_document')
        self.assertEqual(hashlib.sha256(restored).hexdigest(),ORIGINAL_SHA256)
        self.assertEqual(hashlib.sha256(ast.dump(node,include_attributes=False).encode()).hexdigest(),ORIGINAL_PRINT_AST_SHA256)
        mutations=(restored,raw.replace(BLOCK,BLOCK*2,1),raw.replace(b'basic-hwp',b'basic-xxx',1),raw+b'\n')
        for value in mutations:
            with self.assertRaises(ValueError):without_geometry_observation(value)
        damaged=raw.replace(b"if queue.jobs():raise AssertionError('Queue contains stale jobs')",b"if False:raise AssertionError('Queue contains stale jobs')",1)
        self.assertNotEqual(damaged,raw)
        with mock.patch(__name__+'.POSTIMAGE_SHA256',hashlib.sha256(damaged).hexdigest()):
            with self.assertRaises(ValueError):without_geometry_observation(damaged)
    def test_actual_print_function_observes_once_after_snapshot_without_changing_primary(self):
        raw=(ROOT/'virtual_print.py').read_text(encoding='utf-8').encode();tree=ast.parse(raw)
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='print_document')
        class Primary(Exception):
            def __str__(self):raise AssertionError('No primary exception text')
            def __repr__(self):raise AssertionError('No primary exception repr')
        for diagnostic_error in(False,True):
            events=[];primary=Primary()
            with tempfile.TemporaryDirectory()as temporary:
                root=Path(temporary);fixture=root/'synthetic.hwpx';fixture.write_bytes(b'SYNTHETIC_OWNED')
                class Queue:
                    name='synthetic-queue'
                    def __enter__(self):return self
                    def __exit__(self,*unused):events.append('queue-close')
                    def jobs(self):return [{}]if'print'in events else[]
                class Session:
                    proc=SimpleNamespace(pid=1,_handle=2);page=object()
                    def __init__(self,mode,folder,*args,**kwargs):
                        self.mode=mode;folder.mkdir();(folder/'runtime.json').write_text('{}')
                def observe(session,name,folder):
                    events.append('geometry')
                    self.assertEqual((session.mode,name),('native','basic-hwp'))
                    if diagnostic_error:raise Primary()
                def inspect(*args):events.append('inspect');raise primary
                def save(session,output,folder):output.write_bytes(b'%PDF-'+b'x'*120+b'%%EOF')
                namespace=dict(ExitStack=ExitStack,shutil=shutil,json=json,VirtualQueue=Queue,Session=Session,
                    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest(),stop_session=lambda s:events.append('session-close'),
                    capture_failure=lambda *args:False,system_dialog=lambda *args:None,configure_media=lambda *a,**k:None,
                    snapshot=lambda *args:events.append('snapshot'),click_owned_print_dialog=lambda *a,**k:events.append('print'),
                    save_print_output=save,print_output_wait=lambda folder,phase,check,seconds:check(),
                    completed_job=lambda *args:True,inspect_print_pdf=inspect)
                exec(compile(ast.Module(body=[function],type_ignores=[]),'virtual_print.py','exec'),namespace)
                with mock.patch.dict(sys.modules,{'print_geometry_observation':SimpleNamespace(observe_print_geometry=observe)}):
                    with self.assertRaises(Primary)as caught:namespace['print_document'](root/'synthetic.exe',fixture,{'name':'basic-hwp','pages':[{}]},root/'case')
                self.assertIs(caught.exception,primary)
                self.assertEqual(events,['snapshot','geometry','print','inspect','session-close','queue-close'])
                self.assertTrue(json.loads((root/'case/source-preservation.json').read_bytes())['unchanged'])

class NumericResult(unittest.TestResult):
    def __init__(self):super().__init__();self.closed=[]
    def addError(self,test,err):self.errors.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=1,errorType=err[0].__name__))
    def addFailure(self,test,err):self.failures.append((test,''));self.closed.append(dict(test=test._testMethodName,kind=2,errorType=err[0].__name__))
    def addSubTest(self,test,subtest,err):
        if err is not None:self.addFailure(test,err)if issubclass(err[0],test.failureException)else self.addError(test,err)
if __name__=='__main__':
    if sys.argv[1:]==['--red']:suite=unittest.TestSuite([GeometryTests('test_closed_numeric_snapshot_roundtrip')])
    elif sys.argv[1:]==['--adapter-red']:suite=unittest.TestSuite(GeometryTests(name)for name in(
        'test_same_frame_channel_gets_fixed_timeout_and_no_unbounded_fallback',
        'test_unsupported_signature_or_rpc_error_is_numeric_and_noninterfering'))
    elif sys.argv[1:]==['--availability-red']:suite=unittest.TestSuite(GeometryTests(name)for name in(
        'test_hidden_root_keeps_svg_attributes_and_marks_empty_layout_unknown_ctm',
        'test_nullable_ctm_does_not_invent_identity_or_discard_measured_bbox'))
    else:suite=unittest.defaultTestLoader.loadTestsFromTestCase(GeometryTests)
    started=time.monotonic();result=NumericResult();suite.run(result)
    print(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),seconds=round(time.monotonic()-started,3),descriptors=result.closed),separators=(',',':')))
    raise SystemExit(0 if result.wasSuccessful()else 1)
