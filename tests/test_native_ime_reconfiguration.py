"""Synthetic document transitions exercise the real configure entry point."""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e'))
import native_ime_cases as cases


def mode(native):
    return dict(schemaVersion=2, sourceQualified=0, acceptanceEligible=0, modeStatus=0, modeManagerHresult=0,
        modeCompartmentManagerHresult=0, modeEnumerationHresult=0,
        modeEnumerationNextHresult=0, modeOpenCompartmentHresult=0,
        modeConversionCompartmentHresult=0, modeOpenValueHresult=0,
        modeConversionValueHresult=0, modeVariantClearHresult=0,
        modeEnumerationCount=2, modeInstalledMask=3, modeOpenType=3,
        modeConversionType=3, modeOpen=1, modeConversion=int(native),
        modeKnown=1, modeReferencesAcquired=5, modeReferencesReleased=5,
        rootPid=100, rootTid=101, rootCreated=1000, rootHwnd=98,
        focusPid=200, focusTid=201, focusCreated=1100, focusThreadCreated=1200,
        focusHwnd=99, callbackPid=200, callbackTid=201, preChecked=1, postChecked=1)


class ReconfigurationTests(unittest.TestCase):
    def configure(self, restore, current_mode, changes=None):
        calls=[]; state={'native':True,'transitioned':False}
        profile={'identity':'unchanged'}
        focus={'focusPid':200,'focusTid':201,'focus':99,'layout':0x04120412}
        keyboard=SimpleNamespace(entries=[], prerequisites=lambda:{}, ready=lambda **unused:dict(focus),
            send=lambda keys,**unused:calls.append(('keys',tuple(keys))))
        current=SimpleNamespace(page=SimpleNamespace(wait_for_timeout=lambda unused:None),
            menu=lambda command:calls.append(('menu',command)),
            wait_loaded=lambda name, *, new_document=False:calls.append(('loaded',name,new_document)),
            prepare=lambda:None, open=lambda path:calls.append(('open',path)))
        class Harness(cases.NativeImeCases):
            def _ime_receipt(self,name,value):calls.append(('receipt',name,value))
            def _ime_profile_call(self,ime,phase,*,current_mode_ready=False):
                assert type(current_mode_ready)is bool and current_mode_ready==(phase==2 and state['transitioned'])
                calls.append(('profile',phase))
                observed=mode(state['native'])
                if state['transitioned'] and changes:observed.update(changes)
                return {'profile':profile,'mode':observed}
            def _ime_save_as(self,current,name):
                state['native']=current_mode
                state['transitioned']=True
                return Path('synthetic.hwpx')
        observer=SimpleNamespace(read=lambda:[
            {'type':'compositionstart','isTrusted':True,'data':''},
            {'type':'compositionupdate','isTrusted':True,'data':'한'},
            {'type':'compositionend','isTrusted':True,'data':'한'}],close=lambda:None)
        driver=ModuleType('driver');driver.until=lambda predicate,**unused:predicate()
        policy=ModuleType('native_document_policy')
        policy.assert_body_markers=lambda *args,**unused:{'bodyText':'한'}
        ime=SimpleNamespace(last_requested_native=False)
        self.last_ime,self.calls=ime,calls
        with patch.dict(sys.modules,{'driver':driver,'native_document_policy':policy}), \
                patch.object(cases,'require_korean_prerequisites',return_value=True), \
                patch.object(cases,'CompositionObserver',return_value=observer):
            Harness()._ime_configure(keyboard,ime,current,'synthetic',restore=restore)
        return ime,calls

    def test_new_document_uses_current_mode_after_save_dialog(self):
        ime,calls=self.configure(None,False)
        self.assertIs(ime.last_requested_native,False)
        self.assertTrue([row for row in calls if row[0]=='loaded'])
        self.assertTrue(all(row==('loaded',None,True) for row in calls if row[0]=='loaded'))
        self.assertEqual([row for row in calls if row[0]=='profile'],[('profile',1),('profile',2),('profile',2)])

    def test_restored_document_uses_current_mode_after_save_dialog(self):
        ime,calls=self.configure(Path('restored.hwpx'),False)
        self.assertIs(ime.last_requested_native,False)
        self.assertIn(('open',Path('restored.hwpx')),calls)
        self.assertEqual([row for row in calls if row[0]=='keys'],[('keys',tuple('gks')),('keys',('RIGHT',))])

    def test_unknown_failed_and_empty_current_values_preserve_diagnostic_and_fail_without_a_cached_mode(self):
        for restore in (None,Path('restored.hwpx')):
            for changes in ({'modeKnown':0,'modeStatus':1},
                    {'modeKnown':0,'modeStatus':10,'modeOpenValueHresult':-1},
                    {'modeKnown':0,'modeStatus':11,'modeConversionType':0,'modeConversion':0}):
                with self.subTest(restore=restore,changes=changes),self.assertRaisesRegex(ValueError,'current mode is unknown'):
                    self.configure(restore,False,changes)
                self.assertIsNone(self.last_ime.last_requested_native)
                receipts=[row[2] for row in self.calls if row[:2]==('receipt','synthetic-current-mode.numeric.json')]
                self.assertEqual(len(receipts),1)
                self.assertEqual({key:receipts[0][key] for key in changes},changes)


if __name__ == '__main__':unittest.main()
