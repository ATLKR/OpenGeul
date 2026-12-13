"""Synthetic configure failure boundary; no OS, provider or document access."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'e2e'))
import native_ime_cases as cases
from native_tsf_profile import protocol

FIXED='ime-initial-probe-failure.numeric.json'
PREIMAGE='c7e18d71a1285b472c8116105d6331b0f3363fa4b2a359d871d55581f5cbd95d'
POSTIMAGE='5753babce656e64549255c220baee1990ab62ddb22af7788cb815f65f5f0bcdf'


def pristine_bytes():
    """Invert only this checked-in product file; never load a sibling checkout."""
    source=(ROOT/'e2e/native_ime_cases.py').read_bytes()
    assert hashlib.sha256(source).hexdigest()==POSTIMAGE
    text=source.decode('utf-8')
    wrapper='''    def _ime_initial_probe_failure(self,token,cache,stage):
        try:
            if type(stage)is not int or not 1<=stage<=5:return
            self._ime_write_initial_probe_failure(token,cache,stage)
        except BaseException:pass

'''
    writer='    def _ime_write_initial_probe_failure(self,token,cache,stage):'
    original='    def _ime_initial_probe_failure(self,token,cache,stage):'
    wrapped='''        try:
            ime.last_requested_native=require_current_mode(after_profile['mode'])
        except ValueError:
            # Stage6 is current-mode validation after the document transition,
            # not one of the later composition stages1..5. Never approve mode
            # from the older scratch probe; retain its verified bit only.
            try:
                if label=='new-body' and restore is None:
                    self._ime_write_initial_probe_failure(probe_token,probe_cache,6)
            except BaseException:pass
            raise
'''
    changes=((wrapper,''),(writer,original),
        ('            if type(stage)is not int or not 1<=stage<=6:return\n',
         '            if type(stage)is not int or not 1<=stage<=5:return\n'),
        ('            if stage==6 and not verified:return\n',''),
        ('        probe_token=None\n',''),
        ('                    probe_token=probe_cache[0]\n',''),
        (wrapped,"        ime.last_requested_native=require_current_mode(after_profile['mode'])\n"))
    for old,new in changes:
        assert text.count(old)==1
        text=text.replace(old,new,1)
    raw=text.encode('utf-8')
    assert hashlib.sha256(raw).hexdigest()==PREIMAGE
    return raw


def mode(known):
    value=dict(schemaVersion=2,sourceQualified=0,acceptanceEligible=0,modeStatus=0,
        modeManagerHresult=0,modeCompartmentManagerHresult=0,modeEnumerationHresult=0,
        modeEnumerationNextHresult=0,modeOpenCompartmentHresult=0,modeConversionCompartmentHresult=0,
        modeOpenValueHresult=0,modeConversionValueHresult=0,modeVariantClearHresult=0,
        modeEnumerationCount=2,modeInstalledMask=3,modeOpenType=3,modeConversionType=3,
        modeOpen=1,modeConversion=0,modeKnown=1,modeReferencesAcquired=5,modeReferencesReleased=5,
        rootPid=100,rootTid=101,rootCreated=1000,rootHwnd=98,focusPid=200,focusTid=201,
        focusCreated=1100,focusThreadCreated=1200,focusHwnd=99,callbackPid=200,callbackTid=201,
        preChecked=1,postChecked=1)
    if not known:value.update(modeKnown=0,modeStatus=10,modeOpenValueHresult=1,
        modeConversionValueHresult=protocol.UNKNOWN_HRESULT,modeOpenType=0,
        modeConversionType=0,modeOpen=0)
    return value


def event(kind,data='',trusted=True,input_type=None):
    return dict(type=kind,data=data,isTrusted=trusted,inputType=input_type,isComposing=None,time=1)


def execute(folder,*,module=cases,native=True,label='new-body',restore=None,known=False,
            valid_events=True,cache_mode='valid',mutate=None,writer_failure=False):
    order=[];token=object();cache=[token] if cache_mode=='valid' else None
    state=SimpleNamespace(after=False,primary=None,cache=cache,token=token)
    focus=dict(focusPid=200,focusTid=201,focus=99,layout=0x04120412)
    keyboard=SimpleNamespace(entries=[],prerequisites=lambda:order.append('prerequisites') or {},
        ready=lambda **unused:order.append('ready') or dict(focus),
        send=lambda keys,**unused:order.append(('keys',tuple(keys))))
    current=SimpleNamespace(page=SimpleNamespace(wait_for_timeout=lambda value:order.append(('wait',value))),
        menu=lambda value:order.append(('menu',value)),
        wait_loaded=lambda value,**kwargs:order.append(('loaded',value,kwargs.get('new_document',False))),
        prepare=lambda:order.append('prepare'),open=lambda value:order.append('open'))
    class Harness(module.NativeImeCases):
        def _ime_receipt(self,name,value):order.append(('receipt',name))
        def _ime_profile_call(self,ime,phase,*,current_mode_ready=False):
            order.append(('profile',phase,current_mode_ready))
            if current_mode_ready and mutate:mutate(cache)
            return dict(profile={'identity':'fixed'},mode=mode(known if current_mode_ready else True))
        def _ime_save_as(self,current,name):
            order.append('save-probe');state.after=True;return Path('synthetic.hwpx')
    h=Harness();h.folder=Path(folder)
    if writer_failure:
        def fail(*args):raise SystemExit(9)
        h._ime_write_initial_probe_failure=fail
    rows=([event('compositionstart'),event('compositionupdate','한'),event('compositionend','한',valid_events)]
        if native else [event('input',v,valid_events,'insertText') for v in 'gks'])
    observer=SimpleNamespace(read=lambda:order.append('observer-read') or rows,
        close=lambda:order.append('observer-close'))
    driver=ModuleType('driver');driver.until=lambda fn,**unused:fn()
    policy=ModuleType('native_document_policy')
    def body(path,expected,absent,*,exact_text):
        order.append('body-oracle')
        if exact_text!=('한' if native else 'gks'):raise AssertionError()
        return {'bodyText':exact_text}
    policy.assert_body_markers=body
    real=protocol.require_current_mode
    def validate(value):
        order.append('require-current-mode')
        try:return real(value)
        except ValueError as error:state.primary=error;raise
    ime=SimpleNamespace(last_requested_native=False,current_mode_readiness_packet=lambda:b'{"schemaVersion":1}')
    caught=None
    with patch.dict(sys.modules,{'driver':driver,'native_document_policy':policy}), \
         patch.object(module,'require_korean_prerequisites',return_value=True), \
         patch.object(module,'CompositionObserver',return_value=observer), \
         patch.object(protocol,'require_current_mode',side_effect=validate):
        try:h._ime_configure(keyboard,ime,current,label,cache,restore=restore)
        except BaseException as error:caught=error
    return SimpleNamespace(order=order,actual=caught,primary=state.primary,ime=ime,cache=cache,token=token)


class ModeFailureTests(unittest.TestCase):
    def verify(self,folder,native):
        raw=(Path(folder)/FIXED).read_bytes();value=json.loads(raw)
        self.assertTrue(len(raw)<=512 and all(type(v)is int for v in value.values()))
        self.assertTrue(value==dict(schemaVersion=1,diagnosticOnly=1,acceptanceEligible=0,sourceQualified=0,
            cachedOnly=1,failureInstantObservation=0,stageCode=6,initialProbeVerified=1,initialProbeNative=int(native)))

    def test_current_mode_failure_keeps_verified_earlier_native_bit_and_exception(self):
        for native in (False,True):
            with self.subTest(native=int(native)),tempfile.TemporaryDirectory() as folder:
                result=execute(folder,native=native)
                self.assertTrue(result.primary is not None and result.actual is result.primary)
                self.assertIsNone(result.ime.last_requested_native)
                self.verify(folder,native)

    def test_first_new_body_boundary_only(self):
        for label,restore in (('other',None),('new-body',Path('restored.hwpx'))):
            with tempfile.TemporaryDirectory() as folder:
                result=execute(folder,label=label,restore=restore)
                self.assertTrue(result.primary is result.actual and result.actual is not None)
                self.assertFalse((Path(folder)/FIXED).exists())

    def test_invalid_probe_stops_before_current_mode_and_emits_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,valid_events=False)
            self.assertTrue(type(result.actual)is AssertionError and result.primary is None)
            self.assertTrue('require-current-mode' not in result.order)
            self.assertFalse((Path(folder)/FIXED).exists())

    def test_current_typed_mode_does_not_reuse_cached_initial_native_bit(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,native=True,known=True)
            self.assertIsNone(result.actual)
            self.assertIs(result.ime.last_requested_native,False)
            self.assertFalse((Path(folder)/FIXED).exists())

    def test_missing_stale_and_untyped_caches_cannot_emit_stage6(self):
        mutations=(lambda rows:rows.__setitem__(0,object()),lambda rows:rows.__setitem__(1,1),
                   lambda rows:rows.append(False))
        for mutate in mutations:
            with tempfile.TemporaryDirectory() as folder:
                result=execute(folder,mutate=mutate)
                self.assertTrue(result.primary is result.actual and result.actual is not None)
                self.assertFalse((Path(folder)/FIXED).exists())
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,cache_mode='missing')
            self.assertTrue(result.primary is result.actual and result.actual is not None)
            self.assertFalse((Path(folder)/FIXED).exists())

    def test_failed_or_exclusive_writer_keeps_exact_primary_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            result=execute(folder,writer_failure=True)
            self.assertTrue(result.primary is result.actual and result.actual is not None)
            self.assertFalse((Path(folder)/FIXED).exists())
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/FIXED;raw=b'{"preserved":1}\n';path.write_bytes(raw)
            result=execute(folder)
            self.assertTrue(result.primary is result.actual and result.actual is not None)
            self.assertTrue(path.read_bytes()==raw)

    def test_existing_entry_rejects_stage6_and_keeps_all_five_stages(self):
        token=object()
        for stage in range(1,6):
            for cache,verified,native in (([token,True],1,1),([token,False],1,0),([object(),True],0,0)):
                with tempfile.TemporaryDirectory() as folder:
                    h=cases.NativeImeCases();h.folder=Path(folder)
                    h._ime_initial_probe_failure(token,cache,stage)
                    row=json.loads((Path(folder)/FIXED).read_bytes())
                    self.assertTrue((row['stageCode'],row['initialProbeVerified'],row['initialProbeNative'])==(stage,verified,native))
        for stage in (0,6,7,True,1.0,None):
            with tempfile.TemporaryDirectory() as folder:
                h=cases.NativeImeCases();h.folder=Path(folder)
                h._ime_initial_probe_failure(token,[token,True],stage)
                self.assertFalse((Path(folder)/FIXED).exists())

    def test_original_query_call_input_and_wait_order_unchanged(self):
        original=ModuleType('verified_pristine_mode_cases')
        exec(compile(pristine_bytes(),'<verified-pristine-native-ime>','exec'),original.__dict__)
        for native in (False,True):
            with tempfile.TemporaryDirectory() as olddir,tempfile.TemporaryDirectory() as newdir:
                old=execute(olddir,module=original,native=native);new=execute(newdir,native=native)
                self.assertTrue(old.order==new.order)
                self.assertTrue(new.order[-1]=='require-current-mode')
                self.assertTrue([v for v in new.order if type(v)is tuple and v[0]=='keys']==[('keys',tuple('gks')),('keys',('RIGHT',))])

    def test_single_writer_and_exact_inverse_restore_original_module_ast(self):
        oldraw=pristine_bytes()
        self.assertTrue(hashlib.sha256(oldraw).hexdigest()==PREIMAGE)
        original=ast.parse(oldraw);candidate=ast.parse((ROOT/'e2e/native_ime_cases.py').read_bytes())
        cls=lambda tree:next(n for n in tree.body if type(n)is ast.ClassDef and n.name=='NativeImeCases')
        old=cls(original);new=cls(candidate)
        method=lambda owner,name:next(n for n in owner.body if type(n)is ast.FunctionDef and n.name==name)
        dump=lambda node:ast.dump(node,include_attributes=False)
        statement=lambda source:ast.parse(source).body[0]
        wrapper=ast.parse('''def _ime_initial_probe_failure(self,token,cache,stage):
    try:
        if type(stage)is not int or not 1<=stage<=5:return
        self._ime_write_initial_probe_failure(token,cache,stage)
    except BaseException:pass
''').body[0]
        self.assertTrue(dump(method(new,'_ime_initial_probe_failure'))==dump(wrapper))
        writer=copy.deepcopy(method(new,'_ime_write_initial_probe_failure'))
        writer.name='_ime_initial_probe_failure'
        body=writer.body[0].body
        self.assertTrue(dump(body[0])==dump(statement('if type(stage)is not int or not 1<=stage<=6:return')))
        self.assertTrue(dump(body[2])==dump(statement('if stage==6 and not verified:return')))
        body[0]=copy.deepcopy(method(old,'_ime_initial_probe_failure').body[0].body[0]);body.pop(2)
        self.assertTrue(dump(writer)==dump(method(old,'_ime_initial_probe_failure')))
        configure=copy.deepcopy(method(new,'_ime_configure'))
        self.assertTrue(dump(configure.body[0])==dump(statement('probe_token=None')))
        configure.body.pop(0);removed=0
        expected=statement('probe_token=probe_cache[0]')
        for owner in ast.walk(configure):
            for field in ('body','orelse','finalbody'):
                rows=getattr(owner,field,None)
                if type(rows)is not list:continue
                for index,node in tuple(enumerate(rows)):
                    if dump(node)==dump(expected):
                        self.assertTrue(index>0 and dump(rows[index-1])==dump(statement("probe_cache.append(observed['native'])")))
                        rows.pop(index);removed+=1
        self.assertTrue(removed==1)
        wrapped=ast.parse('''try:
    ime.last_requested_native=require_current_mode(after_profile['mode'])
except ValueError:
    try:
        if label=='new-body' and restore is None:
            self._ime_write_initial_probe_failure(probe_token,probe_cache,6)
    except BaseException:pass
    raise
''').body[0]
        matches=[i for i,n in enumerate(configure.body) if dump(n)==dump(wrapped)]
        self.assertTrue(len(matches)==1)
        configure.body[matches[0]]=copy.deepcopy(wrapped.body[0])
        self.assertTrue(dump(configure)==dump(method(old,'_ime_configure')))
        new.body.remove(method(new,'_ime_write_initial_probe_failure'))
        new.body[new.body.index(method(new,'_ime_initial_probe_failure'))]=writer
        new.body[new.body.index(method(new,'_ime_configure'))]=configure
        self.assertTrue(dump(candidate)==dump(original))

    def test_pristine_inverse_reads_only_the_checked_in_product_file(self):
        original=Path.read_bytes;reads=[]
        def read(path):
            reads.append(path)
            self.assertTrue(path==ROOT/'e2e/native_ime_cases.py')
            return original(path)
        with patch.object(Path,'read_bytes',read):
            raw=pristine_bytes()
        self.assertTrue(hashlib.sha256(raw).hexdigest()==PREIMAGE)
        self.assertTrue(reads==[ROOT/'e2e/native_ime_cases.py'])


if __name__=='__main__':unittest.main()
