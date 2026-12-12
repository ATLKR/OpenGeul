"""Source-defined default-OK configuration for only the recent-empty alert."""
import copy
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e'))
import native_controls
import test_native_information_dialog as legacy
Control, Probe = legacy.Control, legacy.Probe

OPERATION = 'file:open-recent-empty'
MESSAGE = '최근 문서가 없습니다.'


class RecentProbe(Probe):
    def __init__(self):
        super().__init__()
        self.owner = dict(hwnd=20,root=20,pid=202,tid=90,cls='Tauri Window',
                          visible=True,enabled=False,owners=[])
        self.owner_reads = self.verified = 0
        self.change_owner = None
    def verify_process(self, pid, record):
        super().verify_process(pid,record)
        self.verified += 1
    def window(self, hwnd):
        if hwnd == 20:
            self.owner_reads += 1
            if self.owner_reads == 2 and self.change_owner:self.owner.update(self.change_owner)
            return copy.deepcopy(self.owner)
        return super().window(hwnd)


def fixture():
    probe=RecentProbe();dialog=Control('OpenGeul');accessible=Control()
    button=Control('caption-must-not-be-used',11);button.id=0
    button.window_text=lambda:(_ for _ in ()).throw(AssertionError('No button-caption inference'))
    dialog.descendants=lambda **kwargs:[button]
    accessible.descendants=lambda **kwargs:[Control()]
    return probe,dialog,accessible,button


class RecentEmptyTaskDialogTests(unittest.TestCase):
    def acknowledge(self, *, mutate=None, operation=OPERATION, message=MESSAGE, locale_code=1):
        self.inputs=[]
        probe,dialog,accessible,button=fixture()
        if mutate:mutate(probe,dialog,accessible,button)
        value=native_controls.acknowledge_information_dialog(probe,dialog,accessible,202,
            {'creation':123,'session':1},message,self.inputs.append,operation=operation,locale_code=locale_code)
        return value,probe

    def test_zero_physical_gwl_is_separate_from_the_source_default_ok_definition(self):
        value,probe=self.acknowledge()
        self.assertEqual(self.inputs,[(50,60)])
        self.assertEqual(value['sourceDefinedLogicalId'],1)
        self.assertEqual(value['observedNativeGwlId'],0)
        self.assertEqual(value['sourceOperation'],OPERATION)
        self.assertEqual(value['dialogTitle'],'OpenGeul')
        self.assertNotIn('buttonId',value)
        self.assertNotIn('callbackObserved',value)
        self.assertEqual((probe.reads,probe.owner_reads,probe.verified),(2,2,4))

    def test_english_recent_alert_keeps_two_bindings_one_input_and_exact_message(self):
        def english(probe,dialog,accessible,button):
            accessible.descendants=lambda **kwargs:[Control('No recent documents.')]
        value,probe=self.acknowledge(mutate=english,message='No recent documents.',locale_code=2)
        self.assertEqual(self.inputs,[(50,60)])
        self.assertEqual(value['message'],'No recent documents.')
        self.assertEqual((probe.reads,probe.owner_reads,probe.verified),(2,2,4))
        for code in (0,True,3):
            with self.subTest(code=code),self.assertRaises((AssertionError,ValueError)):
                self.acknowledge(mutate=english,message='No recent documents.',locale_code=code)
            self.assertEqual(self.inputs,[])
        with self.assertRaises(AssertionError):self.acknowledge(message=MESSAGE,locale_code=2)
        self.assertEqual(self.inputs,[])

    def test_explicit_operation_is_required_and_no_other_request_can_use_this_branch(self):
        for operation,message in ((None,MESSAGE),('other',MESSAGE),(OPERATION,'other'),(True,MESSAGE)):
            with self.subTest(operation=operation),self.assertRaises((AssertionError,ValueError)):
                self.acknowledge(operation=operation,message=message)
            self.assertEqual(self.inputs,[])

    def test_wrong_source_title_or_message_has_no_input(self):
        for mutate in (lambda p,d,a,b:setattr(d,'text','Other'),
                       lambda p,d,a,b:setattr(a,'descendants',lambda **k:[Control('other')]),
                       lambda p,d,a,b:setattr(a,'descendants',lambda **k:[Control(),Control()])):
            with self.subTest(),self.assertRaises(AssertionError):self.acknowledge(mutate=mutate)
            self.assertEqual(self.inputs,[])

    def test_full_configuration_has_one_distinct_ready_button_and_no_extra_controls(self):
        for damage in ('empty','extra','duplicate','hidden','disabled','dialog-hwnd','foreign'):
            def mutate(probe,dialog,accessible,button):
                if damage=='empty':dialog.descendants=lambda **k:[]
                elif damage=='extra':dialog.descendants=lambda **k:[button,Control('other',12)]
                elif damage=='duplicate':dialog.descendants=lambda **k:[button,button]
                elif damage=='hidden':button.visible=False
                elif damage=='disabled':button.enabled=False
                elif damage=='dialog-hwnd':button.handle=10
                else:button.pid=999
            with self.subTest(damage=damage),self.assertRaises(AssertionError):self.acknowledge(mutate=mutate)
            self.assertEqual(self.inputs,[])

    def test_owner_or_target_replacement_between_readings_has_no_input(self):
        for damage in ('foreign-owner','owner-thread','dialog-thread','hit','foreground','empty-owner'):
            def mutate(probe,dialog,accessible,button):
                if damage=='foreign-owner':probe.owner['pid']=999
                elif damage=='owner-thread':probe.change_owner={'tid':99}
                elif damage=='dialog-thread':probe.change={'tid':99}
                elif damage=='hit':probe.hit_hwnd=10
                elif damage=='foreground':probe.foreground_hwnd=20
                else:probe.dialog['owners']=[]
            with self.subTest(damage=damage),self.assertRaises(AssertionError):self.acknowledge(mutate=mutate)
            self.assertEqual(self.inputs,[])

    def test_changing_observed_gwl_or_bounds_before_click_is_rejected(self):
        for damage in ('gwl','bounds'):
            def mutate(probe,dialog,accessible,button):
                calls=[]
                if damage=='gwl':
                    def identifier():calls.append(1);return 0 if len(calls)==1 else 1
                    button.control_id=identifier
                else:
                    def rectangle():
                        calls.append(1);return SimpleNamespace(left=20,top=40,right=80 if len(calls)==1 else 82,bottom=80)
                    button.rectangle=rectangle
            with self.subTest(damage=damage),self.assertRaises(AssertionError):self.acknowledge(mutate=mutate)
            self.assertEqual(self.inputs,[])

    def test_private_exception_is_preserved_and_never_becomes_a_button_caption(self):
        primary=AssertionError('SYNTHETIC-private-error')
        def mutate(probe,dialog,accessible,button):button.control_id=lambda:(_ for _ in ()).throw(primary)
        with self.assertRaises(AssertionError) as caught:self.acknowledge(mutate=mutate)
        self.assertIs(caught.exception,primary);self.assertEqual(self.inputs,[])

    def test_non_recent_default_path_keeps_original_strict_physical_id(self):
        value,_=self.acknowledge(operation=None,mutate=lambda p,d,a,b:setattr(b,'id',1))
        self.assertEqual(value['buttonId'],1)
        self.assertNotIn('sourceDefinedLogicalId',value)

    def test_driver_inverse_is_one_exact_38_line_addendum_before_original_guard(self):
        path=ROOT/'tests/fixtures/native-recent-information-inverse-20261210.json'
        encoded=path.read_bytes()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),'f87e5b03f3c80f008b0e29a0ebbd8eab3d81cd84430a63ab7da2ab21fdb01fc5')
        value=json.loads(encoded)
        self.assertEqual(set(value),{'schemaVersion','file','beforeBytes','beforeSha256','afterBytes','afterSha256','hunks'})
        self.assertEqual((value['schemaVersion'],value['file'],value['beforeSha256']),
            (1,'driver.py','46b9ab26ab82d0108260136b3e48d13dc3d1d59c30b2d267e8d5598c6590dbed'))
        self.assertEqual(len(value['hunks']),1)
        hunk=value['hunks'][0]
        self.assertEqual(set(hunk),{'afterStart','beforeLines','afterLines'})
        self.assertEqual((len(hunk['beforeLines']),len(hunk['afterLines'])),(38,38))
        def restore(raw):
            if len(raw)!=value['afterBytes'] or hashlib.sha256(raw).hexdigest()!=value['afterSha256']:
                raise ValueError('Exact reviewed driver postimage required')
            lines=raw.splitlines(keepends=True);start=hunk['afterStart']
            after=[line.encode() for line in hunk['afterLines']]
            if lines[start:start+len(after)]!=after:raise ValueError('Exact driver hunk required')
            lines[start:start+len(after)]=[line.encode() for line in hunk['beforeLines']]
            result=b''.join(lines)
            if len(result)!=value['beforeBytes'] or hashlib.sha256(result).hexdigest()!=value['beforeSha256']:
                raise ValueError('Original driver guard differs')
            return result
        from test_clipboard_callback_observation import before_native_cdp_defaults_source
        raw=before_native_cdp_defaults_source()
        self.assertEqual(hashlib.sha256(restore(raw)).hexdigest(),value['beforeSha256'])
        for damaged in (raw+b'\n',raw.replace(b'operation=operation)',b'operation=None)',1),
                        raw+b''.join(line.encode() for line in hunk['afterLines'])):
            with self.assertRaises(ValueError):restore(damaged)

    def test_public_recent_profile_clear_and_restart_postconditions_are_unchanged(self):
        from test_clipboard_callback_observation import current_reviewed_source
        raw=current_reviewed_source('test_supported_features.py')
        after="self.session.acknowledge_native_information('최근 문서가 없습니다.', operation='file:open-recent-empty')".encode()
        before="self.session.acknowledge_native_information('최근 문서가 없습니다.')".encode()
        self.assertEqual(raw.count(after),1)
        self.assertEqual(hashlib.sha256(raw.replace(after,before,1)).hexdigest(),
            'be5114820792ececcac7564cdc00f2b91c8440ee3da5483f98b524dc073bf27c')


class RecentSessionTests(unittest.TestCase):
    def test_explicit_recent_entrypoint_clicks_once_and_keeps_original_closure_proof(self):
        # Exercise the original Session method with its real physical-click and
        # post-click retained-HWND checks, replacing only the synthetic boundary.
        import driver
        original=native_controls.acknowledge_information_dialog
        def operation(probe,dialog,accessible,pid,record,message,click,**kwargs):
            dialog.text='OpenGeul'
            base_window=probe.window
            probe.window=lambda hwnd:dict(hwnd=20,root=20,pid=202,tid=90,cls='Tauri Window',visible=True,enabled=False,owners=[]) if hwnd==20 else base_window(hwnd)
            self.assertEqual(kwargs,{'operation':OPERATION,'locale_code':1})
            return original(probe,dialog,accessible,pid,record,message,click,**kwargs)
        method=driver.Session.acknowledge_native_information
        def call(session,message):return method(session,message,operation=OPERATION,locale_code=1)
        with patch.object(driver.Session,'acknowledge_native_information',call),patch.object(driver,'acknowledge_information_dialog',operation):
            record=legacy.NativeInformationTests.session_acknowledge(self,button_id=0)
        self.assertEqual(self.physical_inputs,[(50,60)])
        self.assertTrue(record['actualPhysicalConfirmation']);self.assertTrue(record['sameOwnedDialogClosed'])
        self.assertEqual(record['observedNativeGwlId'],0)


if __name__=='__main__':unittest.main()
