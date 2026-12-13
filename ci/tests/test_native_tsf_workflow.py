"""One exact native-stdlib sidecar, no product/Store/install/print changes."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ci'))
from policy import load_workflow,audit
from native_tsf_workflow import without_tsf_addendum,SIDECAR,BUILD_NAME,UI_NAME
from paired_live_workflow import without_live_prefix_addendum


class NativeTsfWorkflowTests(unittest.TestCase):
    def setUp(self):self.workflow=without_live_prefix_addendum(load_workflow(ROOT/'.github/workflows/msix.yml'))

    def test_exact_inverse_preserves_entire_original_workflow(self):
        before=deepcopy(self.workflow)
        for name,arch in (('native-e2e','x64'),('native-e2e-arm64','arm64')):
            before['jobs'][name]['steps']=without_tsf_addendum(before['jobs'][name]['steps'],arch)
        encoded=json.dumps(before,sort_keys=True,separators=(',',':')).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),'cf0b793684ecc5df94d3d30a8a938a8a393e27b7d02d56551704d9fbff2487dc')
        self.assertTrue(audit(self.workflow,workflow_path='.github/workflows/msix.yml'))

    def test_only_actual_native_ime_entry_points_prepare_tsf(self):
        jobs=self.workflow['jobs']
        prepared={name for name,job in jobs.items() if any(s.get('name')==BUILD_NAME for s in job['steps'])}
        self.assertEqual(prepared,{'native-e2e','native-e2e-arm64'})
        sidecars=[(name,s)for name,j in jobs.items()for s in j['steps']if s.get('name')==SIDECAR['name']]
        self.assertEqual(sidecars,[('native-e2e-arm64',SIDECAR)])
        self.assertEqual(jobs['native-e2e-arm64']['runs-on'],'windows-11-arm')
        for name in prepared:
            ui=next(s for s in jobs[name]['steps']if s.get('name')==UI_NAME)
            self.assertEqual(set(ui['env']),{'E2E_TSF_PROFILE_RECEIPT','E2E_TSF_NATIVE_PYTHON','E2E_TSF_READINESS'})
            self.assertNotIn('continue-on-error',ui)

    def test_altered_duplicate_reordered_or_leaky_addendum_rejected(self):
        for arch,name in (('x64','native-e2e'),('arm64','native-e2e-arm64')):
            for case in range(8):
                with self.subTest(arch=arch,case=case):
                    steps=deepcopy(self.workflow['jobs'][name]['steps'])
                    build=next(s for s in steps if s.get('name')==BUILD_NAME)
                    ui=next(s for s in steps if s.get('name')==UI_NAME)
                    python=next(s for s in steps if s.get('id')=='tsf-native-python')
                    if case==0:build['continue-on-error']='true'
                    elif case==1:steps.append(deepcopy(build))
                    elif case==2:build['run']+='echo altered\n'
                    elif case==3:ui['env']['GH_TOKEN']='secret-placeholder'
                    elif case==4:ui['env']['E2E_TSF_PROFILE_RECEIPT']='dist/build-receipt.json'
                    elif case==5:python['with']['architecture']='x86'
                    elif case==6:
                        steps.remove(build);steps.append(build)
                    else:python['with']['update-environment']='true'
                    with self.assertRaises(AssertionError):without_tsf_addendum(steps,arch)


if __name__=='__main__':unittest.main()
