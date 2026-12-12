"""Offline native information-message ownership and public recent-menu flow."""
import copy
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e'))
import native_controls


class Probe:
    def __init__(self):
        self.dialog = {'hwnd': 10, 'root': 10, 'pid': 202, 'tid': 91, 'cls': '#32770',
                       'visible': True, 'enabled': True, 'owners': [20]}
        self.button = {**self.dialog, 'hwnd': 11, 'cls': 'Button'}
        self.foreground_hwnd = 10; self.hit_hwnd = 11; self.reads = 0; self.change = None
    def verify_process(self, pid, record):
        if pid != 202 or record != {'creation': 123, 'session': 1}:
            raise AssertionError('Held process changed')
    def window(self, hwnd):
        if hwnd == 10:
            self.reads += 1
            if self.reads == 2 and self.change: self.dialog.update(self.change)
            return copy.deepcopy(self.dialog)
        if hwnd == 11: return copy.deepcopy(self.button)
        raise AssertionError('Unowned HWND')
    def hit(self, point): return self.hit_hwnd
    def foreground(self): return self.foreground_hwnd


class Control:
    def __init__(self, text='최근 문서가 없습니다.', hwnd=10, pid=202):
        self.handle = hwnd; self.pid = pid; self.text = text
        self.visible = True; self.enabled = True; self.id = 1
    def process_id(self): return self.pid
    def class_name(self): return 'Button' if self.handle == 11 else '#32770'
    def is_visible(self): return self.visible
    def is_enabled(self): return self.enabled
    def window_text(self): return self.text
    def control_id(self): return self.id
    def rectangle(self): return SimpleNamespace(left=20, top=40, right=80, bottom=80)


class NativeInformationTests(unittest.TestCase):
    def acknowledge(self, *, probe=None, message=None, button=None, accessible_pid=202):
        self.inputs = []; probe = probe or Probe(); dialog = Control(); accessible = Control(pid=accessible_pid)
        message = message or Control(); button = button or Control('OK', 11)
        dialog.descendants = lambda **kwargs: [button]
        accessible.descendants = lambda **kwargs: [message]
        helper = getattr(native_controls, 'acknowledge_information_dialog', None)
        self.assertIsNotNone(helper, 'Actual native information handler is required')
        return helper(probe, dialog, accessible, 202, {'creation': 123, 'session': 1},
                      '최근 문서가 없습니다.', self.inputs.append)

    def test_wrong_text_owner_or_ambiguous_message_never_confirms(self):
        message = Control(pid=999)
        with self.assertRaises(AssertionError): self.acknowledge(message=message)
        self.assertEqual(self.inputs, [])
        probe = Probe(); dialog = Control(); accessible = Control(); button = Control('OK', 11)
        dialog.descendants = lambda **kwargs: [button]
        accessible.descendants = lambda **kwargs: [Control(), Control()]
        inputs = []
        with self.assertRaises(AssertionError):
            native_controls.acknowledge_information_dialog(probe, dialog, accessible, 202,
                {'creation': 123, 'session': 1}, '최근 문서가 없습니다.', inputs.append)
        self.assertEqual(inputs, [])

    def session_acknowledge(self, *, replaced_after_click=False, button_id=1, failed_write=False):
        import driver
        probe = Probe(); probe.closed = False; dialog = Control(); accessible = Control(); button = Control('OK', 11)
        dialog.descendants = lambda **kwargs: [button]
        accessible.descendants = lambda **kwargs: [Control()]
        button.id=button_id
        dialog.wait = Mock(); dialog.wrapper_object = lambda: dialog
        accessible.wrapper_object = lambda: accessible
        dialog.set_focus = lambda: None
        state = {'exists': True}; self.physical_inputs = []
        def click(*, coords):
            self.physical_inputs.append(coords)
            if replaced_after_click: probe.dialog['tid'] = 92
            else: state['exists'] = False
        probe.user = SimpleNamespace(IsWindow=lambda hwnd: state['exists'])
        probe.close = lambda: setattr(probe, 'closed', True)
        with tempfile.TemporaryDirectory() as folder:
            session = driver.Session.__new__(driver.Session)
            session.mode = 'native'; session.folder = Path(folder); session.proc = SimpleNamespace(pid=202, _handle=1)
            (session.folder/'runtime.json').write_text('{}')
            modules = {'pywinauto': SimpleNamespace(Desktop=lambda **kwargs: SimpleNamespace(
                window=lambda **filters: dialog if kwargs['backend'] == 'win32' else accessible),
                mouse=SimpleNamespace(click=click)),
                'print_focus': SimpleNamespace(WindowsFocusProbe=lambda: probe,
                    _bind_native_print_processes=lambda *args: ({202: {'creation': 123, 'session': 1}}, None))}
            original_open=Path.open
            def write_boundary(path,*args,**kwargs):
                if failed_write and path.name=='native-information-buttons-failure.json':raise OSError('synthetic private error')
                return original_open(path,*args,**kwargs)
            with patch.dict(sys.modules, modules), patch.object(driver, 'os', SimpleNamespace(name='nt')), patch.object(Path,'open',write_boundary):
                try: return session.acknowledge_native_information('최근 문서가 없습니다.')
                finally:
                    self.assertTrue(probe.closed)
                    failure=session.folder/'native-information-buttons-failure.json'
                    self.information_failure_bytes=failure.read_bytes() if failure.exists() else None
                    if replaced_after_click:
                        self.assertFalse((session.folder/'native-information-1.json').exists())


    def test_session_failure_entrypoint_records_numeric_buttons_without_input(self):
        with self.assertRaisesRegex(AssertionError,'Expected one owned native information confirmation button'):
            self.session_acknowledge(button_id=1000)
        self.assertEqual(self.physical_inputs,[])
        self.assertEqual(json.loads(self.information_failure_bytes)['buttons'][0]['controlId'],1000)
        with self.assertRaisesRegex(AssertionError,'Expected one owned native information confirmation button'):
            self.session_acknowledge(button_id=1000,failed_write=True)
        self.assertEqual(self.physical_inputs,[])
        self.assertIsNone(self.information_failure_bytes)

    def test_session_confirms_once_and_records_same_owned_dialog_closure(self):
        record = self.session_acknowledge()
        self.assertEqual(self.physical_inputs, [(50, 60)])
        self.assertTrue(record['actualPhysicalConfirmation'])
        self.assertTrue(record['sameOwnedDialogClosed'])

    def test_session_does_not_accept_same_hwnd_thread_replacement_as_closed(self):
        with self.assertRaisesRegex(RuntimeError, 'identity changed'):
            self.session_acknowledge(replaced_after_click=True)
        self.assertEqual(self.physical_inputs, [(50, 60)])

    def test_exact_native_message_has_two_bindings_then_one_physical_confirmation(self):
        probe = Probe(); record = self.acknowledge(probe=probe)
        self.assertEqual(self.inputs, [(50, 60)])
        self.assertEqual(probe.reads, 2)
        self.assertEqual(record['message'], '최근 문서가 없습니다.')
        self.assertEqual(record['button']['hwnd'], 11)

    def test_wrong_or_normalized_message_never_confirms(self):
        for text in ('최근 문서가 있습니다.', '최근 문서가 없습니다', ' 최근 문서가 없습니다.', '최근\n문서가 없습니다.'):
            with self.subTest(text=text), self.assertRaises(AssertionError):
                self.acknowledge(message=Control(text))
            self.assertEqual(self.inputs, [])

    def test_wrong_process_window_thread_or_accessible_owner_never_confirms(self):
        for key, value in (('pid', 999), ('root', 20), ('tid', 0), ('cls', 'Tauri Window'),
                           ('visible', False), ('enabled', False)):
            probe = Probe(); probe.dialog[key] = value
            with self.subTest(key=key), self.assertRaises(AssertionError): self.acknowledge(probe=probe)
            self.assertEqual(self.inputs, [])
        with self.assertRaises(AssertionError): self.acknowledge(accessible_pid=999)
        self.assertEqual(self.inputs, [])

    def test_wrong_button_id_owner_readiness_hit_or_foreground_never_confirms(self):
        for key, value in (('id', 2), ('pid', 999), ('visible', False), ('enabled', False)):
            button = Control('OK', 11); setattr(button, key, value)
            with self.subTest(key=key), self.assertRaises(AssertionError): self.acknowledge(button=button)
            self.assertEqual(self.inputs, [])
        for key, value in (('hit_hwnd', 20), ('foreground_hwnd', 20)):
            probe = Probe(); setattr(probe, key, value)
            with self.subTest(key=key), self.assertRaises(AssertionError): self.acknowledge(probe=probe)
            self.assertEqual(self.inputs, [])

    def test_same_hwnd_thread_substitution_before_confirmation_fails(self):
        probe = Probe(); probe.change = {'tid': 92}
        with self.assertRaises(AssertionError): self.acknowledge(probe=probe)
        self.assertEqual(self.inputs, [])


    def test_initial_button_failure_keeps_id_gate_and_attaches_numeric_inventory(self):
        button=Control('private-button-text',11);button.id=1000
        with self.assertRaises(AssertionError) as caught:self.acknowledge(button=button)
        self.assertEqual(self.inputs,[])
        value=native_controls.information_button_failure(caught.exception)
        self.assertIsNotNone(value)
        self.assertEqual(value['selectedCount'],0)
        self.assertEqual(value['buttonCount'],1)
        row=value['buttons'][0]
        self.assertEqual(row['controlId'],1000)
        self.assertEqual((row['hwndMatches'],row['pidMatches'],row['rootMatches']),(1,1,1))
        self.assertEqual((row['visible'],row['enabled'],row['nativeReady']),(1,1,1))
        raw=json.dumps(value)
        self.assertNotIn('private-button-text',raw)
        self.assertNotIn('최근',raw)
        for item in value['buttons']:
            self.assertTrue(all(type(v)is int for v in item.values()))

    def test_numeric_inventory_is_limited_and_never_reads_control_text(self):
        probe=Probe();dialog=Control();accessible=Control()
        buttons=[Control('private',11) for _ in range(70)]
        for button in buttons:
            button.id=1000
            button.window_text=lambda:(_ for _ in ()).throw(AssertionError('text read forbidden'))
        dialog.descendants=lambda **kwargs:buttons
        accessible.descendants=lambda **kwargs:[Control()]
        with self.assertRaises(AssertionError) as caught:
            native_controls.acknowledge_information_dialog(probe,dialog,accessible,202,
                {'creation':123,'session':1},'최근 문서가 없습니다.',lambda p:self.fail('input forbidden'))
        value=native_controls.information_button_failure(caught.exception)
        self.assertEqual((value['buttonCount'],len(value['buttons']),value['truncated']),(70,64,1))
        self.assertLessEqual(len(json.dumps(value).encode()),32*1024)
        changed=copy.deepcopy(value);changed['title']='private'
        caught.exception._opengeul_information_buttons=changed
        self.assertIsNone(native_controls.information_button_failure(caught.exception))


    def test_button_query_error_preserves_exception_and_records_no_error_text(self):
        button=Control('private-button',11)
        def unavailable():raise ValueError('synthetic private exception')
        button.control_id=unavailable
        with self.assertRaisesRegex(ValueError,'synthetic private exception') as caught:self.acknowledge(button=button)
        self.assertEqual(self.inputs,[])
        value=native_controls.information_button_failure(caught.exception)
        self.assertIsNotNone(value)
        self.assertEqual(value['selectedCount'],-1)
        self.assertEqual(value['buttons'][0]['failed']&1,1)
        self.assertNotIn('private',json.dumps(value))

    def test_diagnostic_collection_error_does_not_replace_original_failure(self):
        button=Control('OK',11);button.id=1000
        with patch.object(native_controls,'_information_button_inventory',side_effect=RuntimeError('private failure')):
            with self.assertRaisesRegex(AssertionError,'Expected one owned native information confirmation button') as caught:
                self.acknowledge(button=button)
        self.assertEqual(self.inputs,[])
        self.assertIsNone(native_controls.information_button_failure(caught.exception))

    def test_driver_persists_only_closed_numeric_failure_and_preserves_prior_artifact(self):
        import driver
        button=Control('private',11);button.id=1000
        with self.assertRaises(AssertionError) as caught:self.acknowledge(button=button)
        with tempfile.TemporaryDirectory() as folder:
            session=driver.Session.__new__(driver.Session);session.folder=Path(folder)
            session._record_information_button_failure(caught.exception)
            target=Path(folder)/'native-information-buttons-failure.json'
            raw=target.read_bytes();value=json.loads(raw)
            self.assertEqual(value['buttons'][0]['controlId'],1000)
            session._record_information_button_failure(caught.exception)
            self.assertEqual(target.read_bytes(),raw)
            target.unlink()
            caught.exception._opengeul_information_buttons={'title':'private'}
            session._record_information_button_failure(caught.exception)
            self.assertFalse(target.exists())

    def recent(self, *, native_error=None):
        # Import this mixin only; no setUp, native process or product is started.
        with patch.object(os, 'environ', {'E2E_FIXTURES': str(ROOT), 'E2E_OUTPUT': str(ROOT)}):
            module = importlib.import_module('test_supported_features')
        case = SimpleNamespace(recent_guard=Mock(), assertEqual=self.assertEqual, assertIn=self.assertIn)
        case.session = SimpleNamespace(dialogs=[],
            acknowledge_native_information=Mock(side_effect=native_error))
        dialog = Mock(); dialog.is_visible.return_value = False; dialog.count.return_value = 0
        status = Mock(); status.inner_text.return_value = '최근 문서가 없습니다'
        case.page = SimpleNamespace(evaluate=lambda expression:1, locator=lambda selector: dialog if selector == '.recent-documents-dialog' else status)
        with patch.object(module, 'menu') as public_menu, patch.object(module, 'until', side_effect=lambda predicate, **kwargs: predicate()):
            result = module.SupportedNativeTests.recent_paths(case)
        public_menu.assert_called_once_with(case.page, 'file:open-recent')
        case.session.acknowledge_native_information.assert_called_once_with('최근 문서가 없습니다.', operation='file:open-recent-empty', locale_code=1)
        return result

    def test_empty_recent_uses_actual_native_confirmation_without_browser_alert_event(self):
        self.assertEqual(self.recent(), (None, []))

    def test_native_confirmation_failure_cannot_be_reported_as_empty_recent(self):
        with self.assertRaisesRegex(AssertionError, 'native ownership'):
            self.recent(native_error=AssertionError('native ownership'))


class SourceErrorLocaleTests(unittest.TestCase):
    def exercise(self, message, *, code=2, purpose='open', buttons=1):
        import types
        from unittest.mock import patch
        events=[]
        button=SimpleNamespace(is_visible=lambda:True,is_enabled=lambda:True,window_text=lambda:'OK',
                               click_input=lambda:events.append('click'))
        dialog=SimpleNamespace(handle=66,descendants=lambda **kwargs:[button]*buttons,
                               set_focus=lambda:events.append('focus'),
                               wait_not=lambda state,**kwargs:events.append((state,kwargs)))
        text=SimpleNamespace(window_text=lambda:message)
        accessible=SimpleNamespace(descendants=lambda **kwargs:[text])
        def desktop(*,backend):
            if backend=='uia':return SimpleNamespace(window=lambda **kwargs:accessible)
            return object()
        module=types.ModuleType('pywinauto');module.Desktop=desktop
        with patch.dict(sys.modules,{'pywinauto':module}),patch.object(native_controls,'bind_dialog',return_value=dialog) as bind:
            try:value=native_controls.dismiss_error_dialog(202,locale_code=code,purpose=purpose)
            except BaseException as error:
                error.synthetic_events=events;error.synthetic_bind_count=bind.call_count;raise
        return value,events,bind.call_count

    def test_only_the_source_defined_localized_open_alert_has_one_original_click(self):
        for code,prefix in ((1,'파일 열기에 실패했습니다:\n'),(2,'Open file failed:\n')):
            message=prefix+'synthetic'
            value,events,count=self.exercise(message,code=code)
            self.assertEqual((value,count),(message,1))
            self.assertEqual(events,['focus','click',('visible',{'timeout':20})])
        for code,message in ((2,'파일 열기에 실패했습니다:\nsynthetic'),(1,'Open file failed:\nsynthetic'),
                             (2,'prefix Open file failed:\nsynthetic'),(1,'파일 열기 실패:\nsynthetic')):
            with self.subTest(code=code),self.assertRaises(AssertionError) as caught:self.exercise(message,code=code)
            self.assertEqual(caught.exception.synthetic_events,[])
        for options in ({'code':0},{'code':True},{'purpose':'drop'},{'purpose':'unknown'}):
            with self.subTest(options=options),self.assertRaises((AssertionError,ValueError)) as caught:
                self.exercise('synthetic',**options)
            self.assertEqual(caught.exception.synthetic_events,[])
            self.assertEqual(caught.exception.synthetic_bind_count,0)
        with self.assertRaises(AssertionError) as caught:self.exercise('Open file failed:\nsynthetic',buttons=2)
        self.assertEqual(caught.exception.synthetic_events,[])
