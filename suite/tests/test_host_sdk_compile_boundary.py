"""Receipt-only checks of the actual SDK diagnostic definitions and hooks.

The source is the repository's runtime module. Extracting definitions avoids
importing Win32 dependencies or evaluating the module's environment/OS code.
"""
import ast
from copy import deepcopy
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import types
import unittest

SDK_SOURCE=Path(__file__).resolve().parents[1]/'e2e/native_uia_sdk_preparation.py'


def sdk_definitions():
    source=ast.parse(SDK_SOURCE.read_bytes())
    selected=[]
    names={'_LAST_COMPILE_BOUNDARY','PreparationError','_cache_compile_boundary',
        'closed_cached_compile_boundary'}
    found=set()
    for node in source.body:
        name=node.name if isinstance(node,(ast.FunctionDef,ast.ClassDef))else None
        assigned=[n.id for n in node.targets if isinstance(n,ast.Name)]if isinstance(node,ast.Assign)else []
        if name is not None and(name.startswith('_boundary_')or name in names)or any(n.startswith('_BOUNDARY_')or n in names for n in assigned):
            selected.append(node)
            found.update([name]if name is not None else assigned)
    assert names|{'_boundary_validate','_boundary_capture','_boundary_unknown'}<=found
    module=types.ModuleType('synthetic_sdk_compile_boundary_definitions')
    module.__file__=str(SDK_SOURCE)
    module.json=json;module.PureWindowsPath=PureWindowsPath
    exec(compile(ast.fix_missing_locations(ast.Module(body=selected,type_ignores=[])),
        str(SDK_SOURCE),'exec'),module.__dict__)
    return source,module


def observe(module,receipt,primary=None):
    module._cache_compile_boundary(receipt,primary)
    return module.closed_cached_compile_boundary()


class OpaqueError(AssertionError):
    def __str__(self):raise RuntimeError('SYNTHETIC_NO_EXCEPTION_STRING')


class Forbidden:
    def __getattribute__(self,name):raise RuntimeError('SYNTHETIC_NO_EXTERNAL_READ')


def sample(active=1):
    return dict(root=dict(waitResult=0,exitCode=0),querySucceeded=True,returnLength=48,
        activeProcesses=active,totalProcesses=2,terminatedProcesses=1)


def receipt(active=1):
    return dict(command=dict(path=r'C:\Windows\System32\cmd.exe'),
        compiler=dict(before={'cl.exe':dict(path=r'C:\Synthetic\cl.exe'),
            'link.exe':dict(path=r'C:\Synthetic\link.exe')}),
        stages=[dict(stage='discover'),dict(stage='compile',queryCount=5,droppedSamples=0,
            natural=False,samples=[sample(active)],cleanupErrors=[],handlesClosed=True,
            forcedOwnedJobCleanup=True)])


def diagnostic(count=1):
    return dict(identityCap=8,identityEnumerationComplete=True,naturalExitProved=False,
        census=dict(classification='complete',calls=[dict()]),
        members=[dict(pid=123456789,handleValue=123456789,creationTime=123456789,
            identityScope='newly-retained-diagnostic-samples-only',
            classification='consistent-at-separate-diagnostic-samples',handleClosed=True,
            membershipBefore=dict(apiSucceeded=True,inOwnedJob=True),
            membershipAfter=dict(apiSucceeded=True,inOwnedJob=True),
            state=dict(waitResult=258,exitCode=259),image=r'C:\Synthetic\cl.exe')for _ in range(count)])


class CompileBoundaryTests(unittest.TestCase):
    def test_compile_root_zero_does_not_qualify_remaining_job_or_natural_exit(self):
        _,m=sdk_definitions();value=observe(m,receipt(),OpaqueError())
        self.assertEqual((value['stageKind'],value['rootWait'],value['rootExit'],value['jobActive']),(2,0,0,1))
        self.assertEqual((value['naturalKnown'],value['natural'],value['handlesClosed'],value['forcedOwnedCleanup']),(1,0,1,1))
        self.assertEqual((value['primaryCategory'],value['naturalExitQualified'],value['acceptanceEligible']),(1,0,0))
        self.assertEqual(value,m._boundary_validate(value))

    def test_missing_and_invalid_values_remain_unknown_without_destroying_known_data(self):
        _,m=sdk_definitions();raw=receipt()
        raw['stages'][-1].update(queryCount=True,natural=1,handlesClosed='SYNTHETIC')
        raw['stages'][-1]['samples'][-1]['returnLength']=47
        value=observe(m,raw)
        self.assertEqual((value['stageKindKnown'],value['stageKind'],value['rootExitKnown'],value['rootExit']),(1,2,1,0))
        self.assertEqual((value['queryCountKnown'],value['naturalKnown'],value['handlesClosedKnown'],value['jobCountsKnown']),(0,0,0,0))
        self.assertGreater(value['invalidFieldCount'],0)
        absent=observe(m,{})
        self.assertEqual((absent['stageKnown'],absent['rootExitKnown'],absent['primaryCategoryKnown'],absent['primaryCategory']),(0,0,1,0))
        m._LAST_COMPILE_BOUNDARY=None
        self.assertEqual(m.closed_cached_compile_boundary(),m._boundary_unknown())

    def test_exception_categories_do_not_read_exception_text_or_attributes(self):
        _,m=sdk_definitions()
        for error,code in ((m.PreparationError(7),3),(TimeoutError(),2),(OpaqueError(),1),
                (OSError(),4),(RuntimeError(),5),(ValueError(),6),(TypeError(),7),(KeyboardInterrupt(),8),(None,0)):
            self.assertEqual(observe(m,{},error)['primaryCategory'],code)
        m.os=m.time=m.Path=m.runtime=Forbidden()
        self.assertEqual(observe(m,receipt(),OpaqueError())['stageKind'],2)

    def test_getter_deep_copy_and_strict_numeric_validator(self):
        _,m=sdk_definitions();value=observe(m,receipt())
        copy=m.closed_cached_compile_boundary();copy['rootExit']=2
        self.assertEqual(value['rootExit'],0)
        for field,bad in (('rootExit',True),('stageKind',3),('authority',1),('queryCount',4097),('extra','SYNTHETIC')):
            changed=deepcopy(value);changed[field]=bad
            with self.assertRaises(m._boundary_BoundaryError):m._boundary_validate(changed)
            m._LAST_COMPILE_BOUNDARY=changed
            self.assertEqual(m.closed_cached_compile_boundary(),m._boundary_unknown())

    def test_remaining_members_keep_only_fixed_roles_and_sampled_identity_flags(self):
        _,m=sdk_definitions();raw=receipt();raw['stages'][-1]['remainingMemberDiagnostic']=diagnostic()
        value=observe(m,raw);member=value['memberRows'][0]
        self.assertEqual((value['remainingKnown'],value['remainingIdentityCompleteKnown'],value['remainingIdentityComplete']),(1,1,1))
        self.assertEqual((member['identityConsistent'],member['reportedPinnedPathRole'],member['waitResult'],member['exitCode']),(1,2,258,259))
        self.assertEqual((value['naturalExitQualified'],value['mappedImageByteIdentityKnown']),(0,0))
        encoded=json.dumps(value,sort_keys=True)
        self.assertNotIn('123456789',encoded);self.assertNotIn('Synthetic',encoded);self.assertNotIn('image',encoded)
        for key in('members','image','pid','handleValue','creationTime'):self.assertNotIn(key,member)

    def test_invalid_member_does_not_promote_complete_or_discard_known_compile_sample(self):
        _,m=sdk_definitions();raw=receipt();raw['stages'][-1]['remainingMemberDiagnostic']=diagnostic()
        row=raw['stages'][-1]['remainingMemberDiagnostic']['members'][0]
        row.update(identityScope=Forbidden(),creationTime=True,handleClosed='SYNTHETIC')
        row['membershipAfter']['inOwnedJob']=False
        value=observe(m,raw,OpaqueError())
        self.assertEqual((value['stageKnown'],value['rootExitKnown'],value['remainingIdentityCompleteKnown']),(1,1,0))
        self.assertEqual(value['memberRows'][0]['identityConsistent'],0)
        self.assertEqual(value['memberRows'][0]['reportedPinnedPathRole'],2)

    def test_bounded_lists_and_maximum_packet_never_export_raw_strings(self):
        _,m=sdk_definitions();raw=receipt();raw['stages'][-1]['remainingMemberDiagnostic']=diagnostic(8)
        value=observe(m,raw)
        self.assertEqual((value['observationAttempted'],len(value['memberRows'])),(1,8))
        self.assertLessEqual(len(json.dumps(value,separators=(',',':')).encode()),m._BOUNDARY_CAP)
        raw['stages'][-1]['remainingMemberDiagnostic']=diagnostic(9)
        raw['stages'][-1]['samples']=[sample()for _ in range(65)]
        value=observe(m,raw)
        self.assertEqual((value['stageKnown'],value['sampleKnown'],value['remainingMemberCountKnown']),(1,0,0))
        def numbers_only(item):
            if type(item)is dict:return all(type(k)is str and numbers_only(v)for k,v in item.items())
            if type(item)is list:return all(numbers_only(v)for v in item)
            return type(item)is int
        self.assertTrue(numbers_only(value))

    def test_actual_finally_keeps_original_primary_when_optional_capture_fails(self):
        source,m=sdk_definitions()
        original=next(n for n in source.body if isinstance(n,ast.FunctionDef)and n.name=='_prepare')
        original_try=next(n for n in original.body if isinstance(n,ast.Try))
        fake=deepcopy(original);fake.name='synthetic_prepare_finally'
        fake.args=ast.arguments(posonlyargs=[],args=[ast.arg(arg='receipt'),ast.arg(arg='supplied')],
            kwonlyargs=[],kw_defaults=[],defaults=[])
        fake.body=[ast.Assign(targets=[ast.Name(id='primary',ctx=ast.Store())],value=ast.Constant(None)),
            ast.Try(body=[ast.Raise(exc=ast.Name(id='supplied',ctx=ast.Load()))],
                handlers=deepcopy(original_try.handlers),orelse=[],finalbody=deepcopy(original_try.finalbody))]
        old_calls=[]
        m.budget=types.SimpleNamespace(now=lambda **_:0);m.folder=PurePosixPath('/synthetic');m.numeric={}
        m.shared=types.SimpleNamespace(_write_json=lambda *args:old_calls.append(2))
        m._capture_numeric=lambda *args:old_calls.append(1)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fake],type_ignores=[])),
            'SYNTHETIC_ORIGINAL_FINALLY','exec'),m.__dict__)
        def broken(*args):raise OpaqueError()
        m._boundary_capture=broken
        primary=OpaqueError()
        with self.assertRaises(OpaqueError)as caught:m.synthetic_prepare_finally(receipt(),primary)
        self.assertIs(caught.exception,primary);self.assertEqual(old_calls,[1,2])
        self.assertIsNone(m._LAST_COMPILE_BOUNDARY)
        self.assertEqual(m.closed_cached_compile_boundary()['observationAttempted'],0)

    def test_actual_cache_hooks_do_not_alias_receipt_or_read_external_state(self):
        _,m=sdk_definitions();raw=receipt();primary=OpaqueError()
        m.os=m.time=m.Path=m.open=Forbidden()
        value=observe(m,raw,primary)
        self.assertEqual((value['stageKind'],value['jobActive'],value['primaryCategory']),(2,1,1))
        raw['stages'][-1]['samples'][-1]['activeProcesses']=7
        value['jobActive']=8
        self.assertEqual(m.closed_cached_compile_boundary()['jobActive'],1)

    def test_natural_flag_requires_original_complete_zero_exit_empty_job_sample(self):
        _,m=sdk_definitions();raw=receipt();raw['stages'][-1]['natural']=True
        value=observe(m,raw)
        self.assertEqual((value['rootExitKnown'],value['jobCountsKnown'],value['jobActive'],value['naturalKnown']),(1,1,1,0))
        forged=deepcopy(value);forged.update(naturalKnown=1,natural=1)
        with self.assertRaises(m._boundary_BoundaryError):m._boundary_validate(forged)
        raw=receipt(0);raw['stages'][-1]['natural']=True
        value=observe(m,raw)
        self.assertEqual((value['naturalKnown'],value['natural'],value['naturalExitQualified']),(1,1,0))


if __name__=='__main__':unittest.main()
