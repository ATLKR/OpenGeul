"""Small Win32 observation boundary and independent ZIP/XML oracle tests."""
import copy
from contextlib import nullcontext
import io
import json
import tempfile
import sys
from pathlib import Path
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'e2e'))
from native_document_policy import (choose_editor_hwnd, require_editor, require_hit,
    require_focus_map, require_owned_dialog, double_checked_action, assert_body_markers,
    require_dialog_action)

def editor(hwnd=10):
    return dict(hwnd=hwnd, root=hwnd, pid=202, tid=91, cls='Tauri Window',
                visible=True, enabled=True, owners=[])

def package(body='DOC-A &amp; Ω', extra='', *, section_namespace='http://www.hancom.co.kr/hwpml/2011/section'):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('mimetype', b'application/hwp+zip')
        archive.writestr('Contents/header.xml', b'<head/>')
        archive.writestr('Contents/content.hpf', b'<package/>')
        archive.writestr('Contents/section0.xml', (
            f'<hs:sec xmlns:hs="{section_namespace}" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
            f'<hp:p><hp:run><hp:t>{body}</hp:t>{extra}</hp:run></hp:p></hs:sec>').encode())
    return data.getvalue()

class EditorOwnershipTests(unittest.TestCase):
    def test_new_window_is_exactly_one_new_owned_root(self):
        self.assertEqual(choose_editor_hwnd([editor(10)], [editor(10), editor(20)], 202), 20)

    def test_first_window_is_the_sole_owned_root(self):
        self.assertEqual(choose_editor_hwnd([], [editor(10)], 202), 10)

    def test_no_new_window_or_two_new_windows_are_not_selectable(self):
        for after in ([editor(10)], [editor(10), editor(20), editor(30)]):
            with self.subTest(after=after), self.assertRaises(AssertionError):
                choose_editor_hwnd([editor(10)], after, 202)

    def test_foreign_pid_never_becomes_the_new_editor(self):
        with self.assertRaises(AssertionError):
            choose_editor_hwnd([editor(10)], [editor(10), {**editor(20), 'pid': 999}], 202)

    def test_duplicate_hwnd_and_boolean_hwnd_are_rejected(self):
        for after in ([editor(10), editor(10)], [{**editor(10), 'hwnd': True}]):
            with self.subTest(after=after), self.assertRaises(AssertionError):
                choose_editor_hwnd([], after, 202)

    def test_same_editor_identity_is_ready(self):
        self.assertEqual(require_editor(editor(), editor()), editor())

    def test_changed_editor_identity_is_rejected(self):
        for key, value in [('hwnd', 11), ('root', 11), ('pid', 999), ('tid', 92),
                           ('cls', 'CabinetWClass'), ('owners', [99]),
                           ('visible', False), ('enabled', False)]:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                require_editor({**editor(), key: value}, editor())

    def test_same_pid_other_editor_is_not_an_owned_hit(self):
        with self.assertRaises(AssertionError):
            require_hit({**editor(20), 'hwnd': 21}, editor(10), {202})

    def test_held_webview_child_of_exact_editor_is_an_owned_hit(self):
        child = {**editor(), 'hwnd': 11, 'pid': 303, 'cls': 'Chrome_RenderWidgetHostHWND'}
        self.assertEqual(require_hit(child, editor(), {202, 303}), child)

    def test_unheld_pid_hidden_or_disabled_hit_is_rejected(self):
        child = {**editor(), 'hwnd': 11, 'pid': 303}
        for changed, allowed in [(child, {202}), ({**child, 'visible': False}, {202, 303}),
                                 ({**child, 'enabled': False}, {202, 303})]:
            with self.subTest(changed=changed), self.assertRaises(AssertionError):
                require_hit(changed, editor(), allowed)

    def test_read_only_focus_binds_target_page_to_native_foreground(self):
        rows = [{'pageKey': 'A', 'focused': False}, {'pageKey': 'B', 'focused': True}]
        self.assertEqual(require_focus_map('B', rows), rows)

    def test_false_ambiguous_or_missing_page_focus_is_rejected(self):
        for rows in ([{'pageKey': 'A', 'focused': True}],
                     [{'pageKey': 'A', 'focused': False}, {'pageKey': 'B', 'focused': False}],
                     [{'pageKey': 'A', 'focused': True}, {'pageKey': 'B', 'focused': True}],
                     [{'pageKey': 'B', 'focused': True}, {'pageKey': 'B', 'focused': False}],
                     [{'pageKey': 'B', 'focused': 1}]):
            with self.subTest(rows=rows), self.assertRaises(AssertionError):
                require_focus_map('B', rows)

    def test_dialog_is_owned_by_the_exact_editor_not_merely_app_pid(self):
        dialog = {**editor(40), 'cls': '#32770', 'owners': [20]}
        with self.assertRaises(AssertionError):
            require_owned_dialog(dialog, editor(10), {10, 20})

    def test_exact_editor_dialog_chain_is_accepted(self):
        dialog = {**editor(40), 'cls': '#32770', 'owners': [10]}
        self.assertEqual(require_owned_dialog(dialog, editor(10), {10, 20}), dialog)

    def test_dialog_cycle_foreign_pid_and_foreign_root_are_rejected(self):
        dialog = {**editor(40), 'cls': '#32770', 'owners': [10]}
        for change in ({'owners': []}, {'owners': [20, 10]}, {'owners': [10, 10]},
                       {'pid': 999}, {'root': 10}, {'enabled': False}, {'cls': 'Tauri Window'}):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                require_owned_dialog({**dialog, **change}, editor(10), {10, 20})

    def test_action_is_sent_once_after_two_identical_observations(self):
        events = []
        def read(): events.append('read'); return {'hwnd': 10, 'tid': 91}
        result = double_checked_action(read, lambda state: events.append(('input', state)))
        self.assertEqual(events, ['read', 'read', ('input', {'hwnd': 10, 'tid': 91})])
        self.assertEqual(result, {'hwnd': 10, 'tid': 91})

    def test_changed_second_observation_sends_no_input(self):
        reads = iter([{'hwnd': 10, 'tid': 91}, {'hwnd': 10, 'tid': 92}]); events = []
        with self.assertRaises(AssertionError):
            double_checked_action(lambda: next(reads), events.append)
        self.assertEqual(events, [])

class BodyOracleTests(unittest.TestCase):
    def test_real_zip_xml_unicode_and_body_markers_are_checked(self):
        result = assert_body_markers(package(), ['DOC-A & Ω'], ['DOC-B'], exact_text='DOC-A & Ω')
        self.assertIsInstance(result, dict)
        self.assertEqual(result['bodyText'], 'DOC-A & Ω')

    def test_required_marker_moved_into_header_fails(self):
        extra = '<hp:ctrl><hp:header><hp:subList><hp:p><hp:run><hp:t>DOC-A</hp:t></hp:run></hp:p></hp:subList></hp:header></hp:ctrl>'
        with self.assertRaises(AssertionError):
            assert_body_markers(package('', extra), ['DOC-A'])

    def test_duplicate_missing_cross_document_or_changed_exact_text_fails(self):
        for value in ('DOC-A DOC-A', 'OTHER', 'DOC-A DOC-B', 'OLD DOC-A'):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                assert_body_markers(package(value), ['DOC-A'], ['DOC-B'], exact_text='DOC-A')

    def test_same_marker_hidden_in_a_control_is_not_accepted_twice(self):
        extra = '<hp:ctrl><hp:footNote><hp:subList><hp:p><hp:run><hp:t>DOC-A</hp:t></hp:run></hp:p></hp:subList></hp:footNote></hp:ctrl>'
        with self.assertRaises(AssertionError):
            assert_body_markers(package('DOC-A', extra), ['DOC-A'])

    def test_split_text_runs_form_one_body_marker(self):
        result = assert_body_markers(package('DOC</hp:t><hp:t>-A'), ['DOC-A'])
        self.assertIsInstance(result, dict)
        self.assertEqual(result['bodyText'], 'DOC-A')

    def test_invalid_zip_is_rejected_by_original_container_oracle(self):
        with self.assertRaises(ValueError): assert_body_markers(b'PK\x03\x04bad', ['DOC-A'])

    def test_paragraph_namespace_cannot_impersonate_section_root(self):
        with self.assertRaises(AssertionError):
            assert_body_markers(package('DOC-A', section_namespace='http://www.hancom.co.kr/hwpml/2011/paragraph'), ['DOC-A'])

class DialogSemanticsTests(unittest.TestCase):
    def expected(self):
        return {'controlId': 1000, 'label': '저장', 'title': '저장 확인',
                'promptText': '창 B 문서.hwpx의 변경 내용을 저장할까요?'}

    def test_expected_control_label_prompt_and_title_are_kept(self):
        self.assertEqual(require_dialog_action(self.expected(), self.expected()), self.expected())

    def test_same_handle_changed_meaning_before_first_read_sends_no_input(self):
        for key, value in [('controlId', 1001), ('label', '저장 안 함'), ('title', '다른 대화상자'),
                           ('promptText', '창 A 문서.hwpx의 변경 내용을 저장할까요?')]:
            events = []
            with self.subTest(key=key), self.assertRaises(AssertionError):
                double_checked_action(lambda: require_dialog_action({**self.expected(), key: value}, self.expected()),
                                      events.append)
            self.assertEqual(events, [])

    def test_same_handle_changed_meaning_before_second_read_sends_no_input(self):
        events = []
        reads = iter([self.expected(), {**self.expected(), 'label': '저장 안 함'}])
        with self.assertRaises(AssertionError):
            double_checked_action(lambda: require_dialog_action(next(reads), self.expected()), events.append)
        self.assertEqual(events, [])

    def test_picker_expected_action_id_is_independent_of_current_button(self):
        expected = {'controlId': 1, 'label': 'Save', 'title': 'Save As', 'promptText': None}
        with self.assertRaises(AssertionError):
            require_dialog_action({**expected, 'controlId': 2}, expected)

class UnexpectedWebDialogTests(unittest.TestCase):
    def owner(self):
        from native_document_windows import OwnedDocumentWindows
        owner = OwnedDocumentWindows.__new__(OwnedDocumentWindows)
        owner.session = SimpleNamespace(dialogs=[], proc=SimpleNamespace(pid=202))
        owner.probe = SimpleNamespace(verify_process=lambda *args: None)
        owner.processes = {202: {}}
        owner.fatal_error = None
        return owner

    def test_readiness_poll_cannot_swallow_an_unexpected_confirmation(self):
        from driver import until
        owner = self.owner(); events = []; calls = []
        dialog = SimpleNamespace(type='confirm', message='unexpected owned synthetic confirmation',
                                 dismiss=lambda: events.append('dismiss'))
        def observed():
            calls.append('read')
            if len(calls) == 1: owner._unexpected_web_dialog('A')(dialog)
            events.append('later-document-input')
            return True
        with self.assertRaises(RuntimeError):
            until(observed, timeout=.1, pump=lambda seconds: None)
        self.assertEqual(calls, ['read'])
        self.assertEqual(events, ['dismiss'])

    def test_unexpected_dialog_latches_failure_before_all_later_inputs(self):
        owner = self.owner()
        dialog = SimpleNamespace(type='alert', message='unexpected', dismiss=lambda: None)
        try: owner._unexpected_web_dialog('A')(dialog)
        except Exception: pass
        with self.assertRaises(RuntimeError): owner._app()

class FilenameInputBoundaryTests(unittest.TestCase):
    def picker(self, *, second_child=None, second_bounds=None, second_hit=None, second_foreground=None,
               preparing_hits=(), drift=None, bounds=None, pdf=False,
               folder=None, cancel=False, cover=None):
        """Exercise Session's real scoped filename dispatch with read-only Win32 fakes."""
        import driver
        from native_document_windows import BoundDocumentWindow
        events = []; state = {'visible': True, 'typed': None, 'reads': 0, 'hit_read': False}
        # Keep the two actual pre-write reads independent of readiness samples.
        pending=list(preparing_hits);preflight=[];state['writing']=False;self.points=[]
        clock=[0.0]
        def pause(seconds):
            clock[0]+=seconds
            if drift=='child':child['tid']+=1
            if drift=='combo':combo['hwnd']+=1
            if drift=='dialog':dialog_row['owners']=[21]
            if drift=='hidden':child['visible']=False
            if drift=='layout' and len(preflight)==1:bounds[0]+=2
        parent = {**editor(20), 'pid': 321, 'enabled': False}
        dialog_row = {**editor(66), 'pid': 321, 'tid': 99, 'cls': '#32770', 'owners': [20]}
        child = {**dialog_row, 'hwnd': 67, 'root': 66, 'cls': 'Edit'}
        combo = {**child, 'hwnd': 68, 'cls': 'ComboBox'}
        def observe(hwnd):
            if hwnd == 20: return copy.deepcopy(parent)
            if hwnd == 66: return copy.deepcopy(dialog_row)
            if hwnd == 68: return copy.deepcopy(combo)
            if hwnd == 69 and cover is not None: return {**combo, **cover}
            if hwnd == 67:
                if not state['writing']:return copy.deepcopy(child)
                if state['hit_read']:
                    state['hit_read'] = False; events.append('hit-read')
                else:
                    state['reads'] += 1; events.append('child-read')
                return {**child, **(second_child or {})} if state['reads'] >= 2 else copy.deepcopy(child)
            raise AssertionError('Unexpected fake HWND')
        def rectangle():
            values = second_bounds if state['reads'] >= 2 and second_bounds is not None else (bounds or [10, 10, 110, 30])
            return SimpleNamespace(**dict(zip(('left', 'top', 'right', 'bottom'), values)))
        def set_text(text):
            events.append(('filename', text))
            state['typed']=text
            if drift=='write':raise OSError('Uncertain native write')
        filename = SimpleNamespace(handle=67, class_name=lambda: 'Edit', process_id=lambda: 321,
            parent=lambda: SimpleNamespace(handle=68, class_name=lambda: 'ComboBox', process_id=lambda: 321),
            is_visible=lambda: True, is_enabled=lambda: True, rectangle=rectangle,
            set_edit_text=set_text,
            window_text=lambda: state['typed'])
        button = SimpleNamespace(control_id=lambda: 2 if pdf else 1, is_visible=lambda: True,
            is_enabled=lambda: True, click_input=lambda: state.update(visible=False))
        dialog = SimpleNamespace(handle=66, process_id=lambda: 321, class_name=lambda: '#32770',
            window_text=lambda: 'Save As', set_focus=lambda: None,
            descendants=lambda **kw: [button] if kw.get('class_name') == 'Button' else [filename],
            client_rect=lambda: SimpleNamespace(left=0, top=0, right=300, bottom=200),
            client_to_screen=lambda point: point)
        desktop = SimpleNamespace(window=lambda **kw: SimpleNamespace(wait=lambda *args, **kw: None,
            wrapper_object=lambda: dialog))
        def hit(point):
            self.points.append(point)
            if not state['writing']:
                preflight.append(point)
                if drift=='timeout':return 66
                return pending.pop(0) if pending else 67
            state['hit_read'] = True
            return second_hit if state['reads'] >= 2 and second_hit is not None else 67
        probe = SimpleNamespace(window=observe, hit=hit,
            foreground=lambda: 20 if drift=='foreground' and clock[0] else
                second_foreground if state['reads'] >= 2 and second_foreground is not None else 66,
            parent=lambda hwnd: {67: 68, 68: 66}.get(hwnd, 0),
            user=SimpleNamespace(IsWindow=lambda hwnd: True, IsWindowVisible=lambda hwnd: state['visible']))
        owner = SimpleNamespace(probe=probe, windows={20: None}, dialogs={}, _app=lambda: None,
                                _record=lambda *args: None)
        bound = BoundDocumentWindow(owner, 'A', None, parent)
        bound.picker_purpose = 'save'
        original_write=bound.set_filename
        def write(*args):
            state['writing']=True
            return original_write(*args)
        bound.set_filename=write
        bound.click_dialog_button = lambda *args, **kw: state.update(visible=False)
        def thread_process(hwnd, pointer): pointer._obj.value = 321; return 99
        def class_name(hwnd, buffer, length): buffer.value = '#32770'; return len(buffer.value)
        user = SimpleNamespace(GetWindowThreadProcessId=thread_process, GetClassNameW=class_name,
            IsWindow=lambda hwnd: True, IsWindowVisible=lambda hwnd: state['visible'], IsWindowEnabled=lambda hwnd: True)
        modules = {'pywinauto': SimpleNamespace(Desktop=lambda **kw: desktop),
            'pywinauto.controls': SimpleNamespace(), 'pywinauto.controls.hwndwrapper': SimpleNamespace(
                InvalidWindowHandle=type('InvalidWindowHandle', (Exception,), {}))}
        session = driver.Session.__new__(driver.Session); session.proc = SimpleNamespace(pid=321)
        if folder is not None: session.folder=folder
        self.preflight=preflight;self.clock=clock;self.state=state
        session._record_picker_readiness_failure=lambda *args:None
        with patch.dict(sys.modules, modules), patch.object(driver.ctypes, 'windll', SimpleNamespace(user32=user), create=True), \
                patch.object(driver,'time',SimpleNamespace(monotonic=lambda:clock[0],sleep=pause)):
            self.events=events
            try:
                if pdf:
                    session.mode='native';session.page=object()
                    with patch('print_focus.WindowsFocusProbe',return_value=probe), patch.object(driver,'menu') as menu:
                        session.export_pdf(ROOT/'owned-target.pdf',cancel=True)
                        menu.assert_called_once_with(session.page,'file:export-pdf')
                else:
                    session.native_dialog(ROOT/'owned-target.hwpx', owner_scope=bound, cancel=cancel)
            except AssertionError as error:
                error.input_events = [event for event in events if isinstance(event, tuple) and event[0] == 'filename']
                raise
        return events

    def test_owned_save_covered_edit_records_only_the_failed_hit_role(self):
        cases = [(68, None, 1), (20, None, 0)]
        for key, value in dict(hwnd=69, pid=300, tid=110, cls='other', root=65,
                               enabled=1, visible=False, owners=[21]).items():
            cases.append((69, {key: value}, 0))
        for hit, cover, role in cases:
            with self.subTest(hit=hit, cover=cover), tempfile.TemporaryDirectory() as temp:
                cancel = hit != 20
                folder = Path(temp)
                with self.assertRaisesRegex(RuntimeError, '^Unexpected window covers the filename control$'):
                    self.picker(preparing_hits=(hit,), cancel=cancel, folder=folder, cover=cover)
                self.assertEqual(self.preflight, [(60, 20)])
                self.assertTrue(self.state['visible'])
                self.assertFalse(self.state['writing'])
                self.assertIsNone(self.state['typed'])
                path = folder/'native-picker-hit.numeric.json'
                self.assertTrue(path.is_file())
                data = path.read_bytes()
                self.assertLessEqual(len(data), 256)
                record = json.loads(data.decode('ascii'))
                self.assertTrue(all(type(n) is int for n in record.values()))
                self.assertEqual(record, dict(schemaVersion=1, diagnosticOnly=1, sourceQualified=0,
                    acceptanceEligible=0, scopedSave=1, cancelRequested=int(cancel), hitRoleCode=role))

    def test_owned_save_hit_record_never_replaces_or_masks_the_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            path = folder/'native-picker-hit.numeric.json'
            path.write_bytes(b'previous')
            with self.assertRaisesRegex(RuntimeError, '^Unexpected window covers the filename control$'):
                self.picker(preparing_hits=(68,), folder=folder)
            self.assertEqual(path.read_bytes(), b'previous')
            self.assertFalse(self.state['writing'])
            self.assertTrue(self.state['visible'])

    def test_owned_save_hit_record_rejects_linked_output_ancestor(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)/'session'
            folder.mkdir()
            with patch.object(Path, 'is_symlink', lambda p: p == folder.parent), \
                    self.assertRaisesRegex(RuntimeError, '^Unexpected window covers the filename control$'):
                self.picker(preparing_hits=(68,), folder=folder)
            self.assertFalse(any(folder.iterdir()))
            self.assertFalse(self.state['writing'])

    def test_owned_save_hit_record_excludes_pdf_other_errors_and_success(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with self.assertRaisesRegex(RuntimeError, 'Unexpected window covers'):
                self.picker(preparing_hits=(68,), pdf=True, folder=folder)
            with self.assertRaisesRegex(RuntimeError, 'foreground'):
                self.picker(preparing_hits=(67, 68), drift='foreground', folder=folder)
            self.picker(preparing_hits=(66, 67, 67), folder=folder)
            self.assertEqual(self.preflight, [(60, 20)]*3)
            self.assertFalse(any(folder.iterdir()))

    def test_pdf_export_waits_for_the_same_exposed_edit_even_when_cancelling(self):
        events=self.picker(pdf=True,preparing_hits=(67,66,67,67))
        self.assertEqual(self.preflight,[(60,20)]*4)
        self.assertEqual(events,[('filename',str(ROOT/'owned-target.pdf'))])
        self.assertFalse(self.state['visible'])

    def test_pdf_export_never_writes_after_route_or_focus_change(self):
        for drift in ('child','combo','dialog','hidden','foreground','foreign'):
            with self.subTest(drift=drift), self.assertRaises(RuntimeError):
                self.picker(pdf=True,preparing_hits=(67,20) if drift=='foreign' else (),drift=drift)
            self.assertIsNone(self.state['typed'])

    def test_pdf_export_never_retries_an_uncertain_write(self):
        with self.assertRaisesRegex(OSError,'Uncertain native write'):
            self.picker(pdf=True,drift='write')
        self.assertEqual(self.preflight,[(60,20)]*2)
        self.assertEqual(self.events,[('filename',str(ROOT/'owned-target.pdf'))])

    def test_filename_write_follows_two_matching_control_observations_once(self):
        events = self.picker()
        self.assertEqual(events, ['child-read', 'hit-read', 'child-read', 'hit-read',
                                 ('filename', str(ROOT/'owned-target.hwpx'))])

    def test_owned_save_waits_only_for_the_bound_dialog_to_expose_its_edit(self):
        events=self.picker(preparing_hits=(66,66,67))
        self.assertEqual(self.preflight,[(60,20)]*4)
        self.assertAlmostEqual(self.clock[0],0.3)
        self.assertEqual(events,['child-read','hit-read','child-read','hit-read',
                                 ('filename',str(ROOT/'owned-target.hwpx'))])

    def test_first_exposed_hit_cannot_authorize_a_transient_edit(self):
        for drift, hits in (('hidden',(67,)), ('foreground',(67,)), (None,(67,20))):
            with self.subTest(drift=drift), self.assertRaises(RuntimeError):
                self.picker(preparing_hits=hits,drift=drift)
            self.assertFalse(self.state['writing'])
            self.assertIsNone(self.state['typed'])

    def test_dialog_cover_or_layout_move_restarts_stability_before_both_final_reads(self):
        for hits, drift, expected in (((67,66,67,67),None,[60,60,60,60]),
                                      ((67,67,67),'layout',[60,61,61])):
            with self.subTest(drift=drift):
                events=self.picker(preparing_hits=hits,drift=drift,bounds=[10,10,110,30])
                self.assertEqual(self.preflight,[(x,20) for x in expected])
                self.assertEqual(self.points[-2:],[(expected[-1],20)]*2)
                self.assertEqual(events,['child-read','hit-read','child-read','hit-read',
                                         ('filename',str(ROOT/'owned-target.hwpx'))])

    def test_save_readiness_and_both_final_checks_share_the_visible_edit_center(self):
        self.picker(bounds=[-120,10,80,30])
        self.assertEqual(self.points,[(40,20)]*4)
        with self.assertRaises(RuntimeError):self.picker(bounds=[-120,10,-10,30])
        self.assertEqual(self.points,[])
        self.assertFalse(self.state['writing'])

    def test_foreign_hit_or_changed_route_during_readiness_never_retries_input(self):
        for kind in ('child','combo','foreground','dialog','foreign'):
            with self.subTest(kind=kind):
                with self.assertRaises(RuntimeError):
                    self.picker(preparing_hits=(66,20 if kind=='foreign' else 67),drift=kind)
                self.assertFalse(self.state['writing'])
                self.assertIsNone(self.state['typed'])
                self.assertAlmostEqual(self.clock[0],0.1)

    def test_permanent_dialog_hit_stops_inside_original_filename_budget(self):
        with self.assertRaises(AssertionError):self.picker(drift='timeout')
        self.assertFalse(self.state['writing'])
        self.assertIsNone(self.state['typed'])
        self.assertLessEqual(self.clock[0],20.1)
        self.assertGreaterEqual(self.clock[0],20)

    def test_second_filename_child_identity_change_sends_no_input(self):
        for key, value in [('hwnd', 69), ('root', 20), ('pid', 999), ('tid', 100),
                           ('cls', 'OtherEdit'), ('owners', [21]), ('visible', False), ('enabled', False)]:
            with self.subTest(key=key):
                with self.assertRaises(AssertionError) as caught: self.picker(second_child={key: value})
                self.assertEqual(caught.exception.input_events, [])

    def test_second_filename_screen_bounds_hit_or_foreground_change_sends_no_input(self):
        for change in ({'second_bounds': [11, 10, 111, 30]}, {'second_hit': 20}, {'second_foreground': 20}):
            with self.subTest(change=change):
                with self.assertRaises(AssertionError) as caught: self.picker(**change)
                self.assertEqual(caught.exception.input_events, [])

class UnsavedChoiceBoundaryTests(unittest.TestCase):
    def choose(self, *, choice='저장', control_id=0, labels=('저장','저장 안 함','취소'),
               prompt='창 B 문서.hwpx의 변경 내용을 저장할까요?', title='저장 확인', definition=None,
               locale_code=1, new_document=False):
        from native_document_windows import BoundDocumentWindow
        events = []; state = {'visible': True}
        native={66:{**editor(66),'pid':321,'tid':99,'cls':'#32770','owners':[20]}}
        buttons=[]
        for index,label in enumerate(labels):
            hwnd=67+index;native[hwnd]={**native[66],'hwnd':hwnd,'root':66,'cls':'Button'}
            buttons.append(SimpleNamespace(handle=hwnd,window_text=lambda label=label:label,
                control_id=lambda:control_id,is_visible=lambda:True,is_enabled=lambda:True,
                process_id=lambda:321,class_name=lambda:'Button'))
        dialog = SimpleNamespace(handle=66, class_name=lambda: '#32770', window_text=lambda: title,
                                 is_visible=lambda: state['visible'], is_enabled=lambda: True,
                                 descendants=lambda **kw:buttons,process_id=lambda:321)
        owner = SimpleNamespace(session=SimpleNamespace(proc=SimpleNamespace(pid=321)),
            desktop=SimpleNamespace(windows=lambda **kw: [dialog]),
            probe=SimpleNamespace(window=lambda hwnd:copy.deepcopy(native[hwnd]),
                                 user=SimpleNamespace(IsWindow=lambda hwnd: True,
                                                      IsWindowVisible=lambda hwnd: state['visible'])))
        page = SimpleNamespace(evaluate=lambda expression: locale_code, wait_for_timeout=lambda milliseconds: None)
        bound = BoundDocumentWindow(owner, 'B', page, editor(20))
        bound.bind_dialog = lambda dialog:copy.deepcopy(native[66])
        bound._prompt_text = lambda dialog: prompt
        def click(dialog, button, **expected):
            events.append(expected); state['visible'] = False
        bound.click_dialog_button = click
        bound.finish_dialog = lambda hwnd: None
        def once(check, **kw):
            if not check(): raise AssertionError('Read-only condition is not ready')
        from native_document_policy import unsaved_dialog_action
        override = patch('native_document_windows.unsaved_dialog_action', return_value=definition) if definition is not None else nullcontext()
        with patch('driver.until', once), override:
            try: bound.choose_unsaved(choice, None if new_document else '창 B 문서.hwpx', new_document=new_document)
            except AssertionError as error:
                error.input_events = events.copy()
                raise
        return events

    def test_source_known_yes_no_cancel_ids_and_exact_document_prompt_are_requested(self):
        for choice, control_id in (('저장', 1004), ('저장 안 함', 1008), ('취소', 1001)):
            with self.subTest(choice=choice):
                events = self.choose(choice=choice, control_id=0)
                self.assertEqual(events, [{'expected_source_logical_id': control_id, 'expected_label': choice,
                    'expected_title': '저장 확인', 'expected_prompt': '창 B 문서.hwpx의 변경 내용을 저장할까요?'}])

    def test_english_full_owned_configuration_keeps_the_same_logical_actions(self):
        labels = ('Save', 'Discard', 'Cancel')
        for choice, label, logical_id in (('저장', 'Save', 1004), ('저장 안 함', 'Discard', 1008), ('취소', 'Cancel', 1001)):
            events = self.choose(choice=choice, locale_code=2, labels=labels,
                                 title='Confirm save', prompt='Save changes to 창 B 문서.hwpx?')
            self.assertEqual(events, [{'expected_source_logical_id': logical_id, 'expected_label': label,
                'expected_title': 'Confirm save', 'expected_prompt': 'Save changes to 창 B 문서.hwpx?'}])
        events = self.choose(choice='저장', locale_code=2, labels=labels, title='Confirm save',
                             prompt='Save changes to New Document.hwp?', new_document=True)
        self.assertEqual(events[0]['expected_prompt'], 'Save changes to New Document.hwp?')

    def test_unknown_locale_or_mixed_source_labels_send_no_input(self):
        for options in ({'locale_code': 0}, {'locale_code': 3},
                        {'locale_code': 2, 'labels': ('Save', '저장 안 함', 'Cancel'),
                         'title': 'Confirm save', 'prompt': 'Save changes to 창 B 문서.hwpx?'},
                        {'locale_code': 2, 'labels': ('Save', 'Discard', 'Cancel'),
                         'title': 'Confirm save', 'prompt': 'Save changes to another.hwpx?'}):
            with self.subTest(code=options['locale_code']), self.assertRaises((AssertionError, ValueError)) as caught:
                self.choose(**options)
            self.assertEqual(getattr(caught.exception, 'input_events', []), [])

    def test_observed_gwl_id_is_not_falsely_used_as_the_taskdialog_return_id(self):
        for observed in (0,1,2,1000,1001,1008):
            with self.subTest(observedGwlId=observed):
                self.assertEqual(self.choose(control_id=observed)[0]['expected_source_logical_id'],1004)

    def test_wrong_logical_definition_is_rejected_independently_of_the_selected_native_id(self):
        from native_document_policy import unsaved_dialog_action
        expected=unsaved_dialog_action('저장','창 B 문서.hwpx')
        for key,value in [('sourceDefinedLogicalId',1008),('label','저장 안 함')]:
            with self.subTest(field=key):
                with self.assertRaises(AssertionError) as caught:self.choose(definition={**expected,key:value})
                self.assertEqual(caught.exception.input_events,[])

    def test_missing_duplicate_or_foreign_full_button_configuration_sends_no_input(self):
        for labels in (('저장','취소'),('저장','저장','취소'),('저장','저장 안 함','삭제'),
                       ('저장','저장 안 함','취소','기타')):
            with self.subTest(labels=labels):
                with self.assertRaises(AssertionError) as caught:self.choose(labels=labels)
                self.assertEqual(caught.exception.input_events, [])

    def test_initial_wrong_document_prefix_suffix_extra_prompt_or_title_sends_no_input(self):
        for prompt in ('다른 창 B 문서.hwpx의 변경 내용을 저장할까요?',
                       '창 B 문서.hwpx.bak의 변경 내용을 저장할까요?',
                       '창 A 문서.hwpx의 변경 내용을 저장할까요?',
                       '창 B 문서.hwpx의 변경 내용을 저장할까요?\n다른 문서도 저장합니다.'):
            with self.subTest(prompt=prompt):
                with self.assertRaises(AssertionError) as caught: self.choose(prompt=prompt)
                self.assertEqual(caught.exception.input_events, [])
        with self.assertRaises(AssertionError) as caught: self.choose(title='다른 저장 확인')
        self.assertEqual(caught.exception.input_events, [])

class TaskDialogPhysicalBoundaryTests(unittest.TestCase):
    def exercise(self,change=None,*,picker=False,gwl=0,logical=1004):
        from native_document_windows import BoundDocumentWindow,OwnedDocumentWindows
        state={'round':0,'birthChecks':0};events=[];records=[]
        parent={**editor(20),'pid':321,'tid':99,'enabled':False}
        dialog_row={**editor(66),'pid':321,'tid':99,'cls':'#32770','owners':[20]}
        native={20:parent,66:dialog_row,**{hwnd:{**dialog_row,'hwnd':hwnd,'root':66,'cls':'Button'} for hwnd in (67,68,69)}}
        def window(hwnd):
            if hwnd==66:state['round']+=1
            row=copy.deepcopy(native[hwnd])
            if state['round']>=3:
                if hwnd==66 and change=='owner':row['owners']=[30]
                if hwnd==67:
                    for key,value in [('hwnd',70),('pid',999),('tid',100),('root',20),('owners',[30]),('cls','Other')]:
                        if change==key:row[key]=value
                if hwnd==68 and change=='other-thread':row['tid']=100
            return row
        def verify_process(pid,expected):
            state['birthChecks']+=1
            self.assertEqual((pid,expected['creation']),(321,1))
            if state['birthChecks']>=3 and change=='birth':raise AssertionError('Original held process generation changed')
        owner=OwnedDocumentWindows.__new__(OwnedDocumentWindows)
        owner.session=SimpleNamespace(proc=SimpleNamespace(pid=321));owner.processes={321:{'creation':1}}
        owner.fatal_error=None;owner.windows={20:None};owner.dialogs={};owner._record=lambda op,row:records.append((op,row))
        owner.probe=SimpleNamespace(verify_process=verify_process,window=window,
            hit=lambda point:20 if state['round']>=3 and change=='hit' else 67,
            parent=lambda hwnd:{67:66,66:20}.get(hwnd,0),
            foreground=lambda:20 if state['round']>=3 and change=='foreground' else 66)
        buttons=[]
        for index,label in enumerate(('Save' if picker else '저장','저장 안 함','취소')):
            hwnd=67+index
            def label_read(label=label):return '기타' if state['round']>=3 and change=='configuration' and label=='저장 안 함' else label
            def rectangle():return SimpleNamespace(left=11 if state['round']>=3 and change=='rect' else 10,top=10,right=110,bottom=30)
            buttons.append(SimpleNamespace(handle=hwnd,process_id=lambda:321,class_name=lambda:'Button',
                window_text=label_read,is_visible=lambda hwnd=hwnd:not(state['round']>=3 and change=='hidden' and hwnd==68),
                is_enabled=lambda:True,control_id=lambda:1 if state['round']>=3 and change=='gwl' else gwl,rectangle=rectangle))
        dialog=SimpleNamespace(handle=66,process_id=lambda:321,class_name=lambda:'#32770',
            descendants=lambda **kwargs:buttons,set_focus=lambda:events.append('owned-focus'),
            window_text=lambda:'다른 창' if state['round']>=3 and change=='title' else 'Save As' if picker else '저장 확인')
        bound=BoundDocumentWindow(owner,'B',None,parent);bound.picker_purpose='save' if picker else None
        bound._prompt_text=lambda unused:'다른 문서' if state['round']>=3 and change=='prompt' else 'owned.hwpx의 변경 내용을 저장할까요?'
        arguments={'expected_control_id':1} if picker else {'expected_source_logical_id':logical,
            'expected_label':'저장','expected_title':'저장 확인','expected_prompt':'owned.hwpx의 변경 내용을 저장할까요?'}
        with patch.dict(sys.modules,{'pywinauto':SimpleNamespace(mouse=SimpleNamespace(click=lambda **kwargs:events.append('input')))}):
            try:bound.click_dialog_button(dialog,buttons[0],**arguments)
            except AssertionError as error:
                error.input_events=[event for event in events if event=='input'];raise
        return events,records[-1][1]

    def test_physical_action_double_checks_full_triplet_and_records_raw_gwl_separately(self):
        events,row=self.exercise()
        self.assertEqual(events,['owned-focus','input'])
        self.assertEqual((row['controlId'],row['sourceDefinedLogicalId']),(0,1004))
        self.assertIs(row['semantics']['logicalCommandObserved'],False)
        self.assertEqual(len(row['semantics']['configuration']),3)
        self.assertEqual([item['controlId'] for item in row['semantics']['configuration']],[0,0,0])
        self.assertNotIn('nButtonID',row)

    def test_stale_foreign_configuration_target_geometry_or_generation_sends_no_input(self):
        for change in ('hwnd','pid','tid','root','owners','cls','owner','other-thread','configuration',
                       'hidden','birth','hit','foreground','rect','title','prompt','gwl'):
            with self.subTest(change=change):
                with self.assertRaises(AssertionError) as caught:self.exercise(change)
                self.assertEqual(caught.exception.input_events,[])

    def test_request_cannot_redefine_actual_label_to_a_different_source_logical_action(self):
        with self.assertRaises(AssertionError) as caught:self.exercise(logical=1008)
        self.assertEqual(caught.exception.input_events,[])

    def test_filename_picker_keeps_native_id_comparison_and_original_record_shape(self):
        events,row=self.exercise(picker=True,gwl=1)
        self.assertEqual(events,['owned-focus','input'])
        self.assertEqual(set(row),{'pageKey','dialog','button','controlId','buttonBounds','point','hit','ancestors','foreground','semantics'})
        self.assertEqual(row['controlId'],1)
        with self.assertRaises(AssertionError) as caught:self.exercise(picker=True,gwl=2)
        self.assertEqual(caught.exception.input_events,[])


class DocumentCloseWaitTests(unittest.TestCase):
    def run_wait(self, *, closed=False, native_alive=False, event_seconds=0,
                 event_error=None, close_event=True, initial_seconds=0):
        from native_document_windows import BoundDocumentWindow
        state = {'now': 0.0, 'closed': closed, 'eventCalls': 0, 'nativeReads': 0}
        def is_closed():
            state['now'] += initial_seconds if state['eventCalls'] == 0 else 0
            return state['closed']
        def wait(event, *, timeout):
            state['eventCalls'] += 1
            self.assertEqual(event, 'close')
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 30000)
            state['now'] += event_seconds
            if event_error is not None: raise event_error
            state['closed'] = close_event
        def native(hwnd):
            self.assertEqual(hwnd, 20)
            state['nativeReads'] += 1
            return native_alive
        page = SimpleNamespace(is_closed=is_closed, wait_for_event=wait)
        owner = SimpleNamespace(probe=SimpleNamespace(user=SimpleNamespace(IsWindow=native)))
        bound = BoundDocumentWindow(owner, 'B', page, editor(20))
        def sleep(seconds): state['now'] += seconds
        self.state = state
        with patch('time.monotonic', lambda: state['now']), patch('time.sleep', sleep):
            bound.wait_closed()
        return state

    def test_close_event_is_dispatched_before_native_retirement_is_accepted(self):
        from native_document_windows import BoundDocumentWindow
        state = {'now': 0.0, 'closed': False, 'nativeReads': 0}
        def wait(event, *, timeout):
            self.assertEqual(event, 'close')
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 30000)
            state['now'] += 7
            state['closed'] = True
        def native(hwnd):
            self.assertEqual(hwnd, 20)
            state['nativeReads'] += 1
            return state['nativeReads'] < 3
        page = SimpleNamespace(is_closed=lambda: state['closed'], wait_for_event=wait)
        owner = SimpleNamespace(probe=SimpleNamespace(user=SimpleNamespace(IsWindow=native)))
        bound = BoundDocumentWindow(owner, 'B', page, editor(20))
        def sleep(seconds): state['now'] += seconds
        with patch('time.monotonic', lambda: state['now']), patch('time.sleep', sleep):
            bound.wait_closed()
        self.assertTrue(state['closed'])
        self.assertGreaterEqual(state['nativeReads'], 3)
        self.assertLessEqual(state['now'], 30)

    def test_already_closed_page_still_requires_the_original_hwnd_to_retire(self):
        state = self.run_wait(closed=True)
        self.assertEqual(state['eventCalls'], 0)
        self.assertEqual(state['nativeReads'], 1)
        with self.assertRaises(AssertionError): self.run_wait(closed=True, native_alive=True)
        self.assertEqual(self.state['eventCalls'], 0)

    def test_close_event_does_not_qualify_a_surviving_or_reused_hwnd(self):
        with self.assertRaises(AssertionError): self.run_wait(native_alive=True, event_seconds=7)
        self.assertTrue(self.state['closed'])
        self.assertLess(self.state['now'], 30.11)

    def test_event_wait_and_native_wait_share_the_original_budget(self):
        with self.assertRaises(AssertionError): self.run_wait(event_seconds=30)
        self.assertEqual(self.state['eventCalls'], 1)
        self.assertEqual(self.state['nativeReads'], 0)
        with self.assertRaises(AssertionError): self.run_wait(event_seconds=31)
        self.assertEqual(self.state['nativeReads'], 0)

    def test_expired_budget_never_becomes_an_unlimited_zero_event_timeout(self):
        with self.assertRaises(AssertionError): self.run_wait(initial_seconds=30)
        self.assertEqual(self.state['eventCalls'], 0)
        self.assertEqual(self.state['nativeReads'], 0)

    def test_missing_close_state_and_event_errors_still_fail(self):
        with self.assertRaises(AssertionError): self.run_wait(close_event=False)
        self.assertFalse(self.state['closed'])
        error = TimeoutError('Synthetic event timeout')
        with self.assertRaises(TimeoutError) as caught: self.run_wait(event_error=error)
        self.assertIs(caught.exception, error)
        self.assertEqual(self.state['nativeReads'], 0)


class UnsavedFailureObservationTests(unittest.TestCase):
    def exercise(self, kinds, *, method=None, writer_fault=False):
        from native_document_windows import BoundDocumentWindow
        primary=AssertionError('SYNTHETIC_PRIVATE_PRIMARY')
        events=[];records=[];state={'kind':None,'closed':False,'waits':0}
        def read(name, value=None):
            events.append(name)
            if state['kind']==name+'-api':raise OSError('SYNTHETIC_PRIVATE_API')
            return value
        native={66:{**editor(66),'pid':321,'tid':99,'cls':'#32770','owners':[20]}}
        buttons=[]
        for index,label in enumerate(('저장','저장 안 함','취소')):
            hwnd=67+index;native[hwnd]={**native[66],'hwnd':hwnd,'root':66,'cls':'Button'}
            buttons.append(SimpleNamespace(handle=hwnd,is_visible=lambda:read('button-visible',True),
                is_enabled=lambda:read('button-enabled',True),
                window_text=lambda label=label:read('button-label','기타' if state['kind']=='wrong-config' and label=='저장' else label),
                control_id=lambda:read('id',0)))
        def children(**unused):
            read('buttons')
            return [] if state['kind']=='no-button' else [*buttons,buttons[-1]] if state['kind']=='many-buttons' else buttons
        dialog=SimpleNamespace(handle=66,class_name=lambda:read('class','#32770'),
            is_visible=lambda:read('visible',True),is_enabled=lambda:read('enabled',True),
            window_text=lambda:read('title','SYNTHETIC_PRIVATE_TITLE' if state['kind']=='wrong-title' else '저장 확인'),
            descendants=children)
        def windows(**unused):
            read('enumeration')
            return [] if state['kind']=='no-window' else [dialog,dialog] if state['kind']=='many-windows' else [dialog]
        def bind(unused):
            read('bind')
            if state['kind']=='bind-reject':raise AssertionError('SYNTHETIC_PRIVATE_BIND')
            return copy.deepcopy(native[66])
        def prompt(unused):
            return read('prompt','SYNTHETIC_PRIVATE_PROMPT' if state['kind']=='wrong-prompt' else 'owned.hwpx의 변경 내용을 저장할까요?')
        def record(operation,row):
            if writer_fault:raise KeyboardInterrupt()
            records.append((operation,dict(row)))
        def click(*args,**kwargs):events.append('input');state['closed']=True
        owner=SimpleNamespace(session=SimpleNamespace(proc=SimpleNamespace(pid=321)),
            desktop=SimpleNamespace(windows=windows),_record=record,
            probe=SimpleNamespace(window=lambda hwnd:read('native',copy.deepcopy(native[hwnd])),
                user=SimpleNamespace(IsWindow=lambda hwnd:not state['closed'],
                IsWindowVisible=lambda hwnd:not state['closed'])))
        bound=SimpleNamespace(owner=owner,bind_dialog=bind,_prompt_text=prompt,click_dialog_button=click,
            finish_dialog=lambda hwnd:events.append('finish'),
            page=SimpleNamespace(wait_for_timeout=lambda milliseconds:events.append('pump'), evaluate=lambda expression:1))
        def until(check,*,timeout,pump):
            events.append(('timeout',timeout));state['waits']+=1
            if state['waits']==1:
                for kind in kinds:
                    state['kind']=kind
                    try:
                        if check():return True
                    except (OSError,ValueError,AssertionError):pass
                raise primary
            if check():return True
            raise primary
        error=None
        with patch('driver.until',until):
            try:(method or BoundDocumentWindow.choose_unsaved)(bound,'취소','owned.hwpx')
            except BaseException as caught:error=caught
        return SimpleNamespace(error=error,primary=primary,records=records,events=events)

    def row(self,result):
        import json
        self.assertIs(result.error,result.primary)
        self.assertEqual(len(result.records),1)
        operation,row=result.records[0]
        self.assertEqual(operation,'unsaved-dialog-failure-numeric')
        self.assertEqual(set(row),{'schemaVersion','diagnosticOnly','acceptanceEligible','readCount',
            'stageCode','stageOutcomeKnown','stagePassed','rowCountKnown','rowCount',
            'selectedButtonCountKnown','selectedButtonCount','expectedControlId',
            'observationAtomic','consecutiveFailureEvidence'})
        self.assertTrue(all(type(value)is int for value in row.values()))
        self.assertEqual((row['schemaVersion'],row['diagnosticOnly'],row['acceptanceEligible']),(1,1,0))
        self.assertEqual((row['observationAtomic'],row['consecutiveFailureEvidence']),(0,0))
        self.assertNotIn('PRIVATE',json.dumps(row));self.assertNotIn('owned.hwpx',json.dumps(row))
        self.assertNotIn('input',result.events)
        return row

    def test_every_existing_failure_stage_has_only_current_numeric_facts(self):
        cases=(('enumeration-api',1,0),('no-window',2,1),('many-windows',2,1),('bind-reject',3,0),
            ('title-api',4,0),('wrong-title',4,1),('prompt-api',5,0),('wrong-prompt',5,1),
            ('buttons-api',6,0),('no-button',7,1),('many-buttons',7,1),('id-api',8,0),('native-api',8,0),('wrong-config',8,1))
        for kind,stage,known in cases:
            with self.subTest(kind=kind):
                row=self.row(self.exercise([kind]))
                self.assertEqual((row['stageCode'],row['stageOutcomeKnown'],row['stagePassed']),(stage,known,0))
                self.assertEqual(row['readCount'],1);self.assertEqual(row['expectedControlId'],1001)
                self.assertEqual(row['rowCountKnown'],int(stage>=2))
                self.assertEqual(row['selectedButtonCountKnown'],int(stage>=7))

    def test_a_later_attempt_resets_counts_and_does_not_claim_a_failure_history(self):
        row=self.row(self.exercise(['wrong-config','enumeration-api']))
        self.assertEqual((row['readCount'],row['stageCode'],row['rowCountKnown'],row['rowCount'],
            row['selectedButtonCountKnown'],row['selectedButtonCount']),(2,1,0,0,0,0))

    def test_success_has_original_two_waits_and_one_click_and_no_failure_record(self):
        result=self.exercise(['wrong-config','valid'])
        self.assertIsNone(result.error);self.assertEqual(result.records,[])
        self.assertEqual(result.events.count(('timeout',20)),2);self.assertEqual(result.events.count('input'),1)
        self.assertEqual(result.events[-1],'finish')

    def test_writer_failure_cannot_replace_the_original_error_or_send_input(self):
        result=self.exercise(['wrong-config'],writer_fault=True)
        self.assertIs(result.error,result.primary);self.assertEqual(result.records,[])
        self.assertNotIn('input',result.events)

    def test_original_preselection_guards_stay_exact_and_logical_id_assumption_is_corrected(self):
        import hashlib,json,textwrap
        from native_document_policy import unsaved_dialog_action
        raw=(ROOT/'tests/fixtures/native-unsaved-failure-inverse-20261210.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'ba5a7e0727dcf905fbf625095c18aceb94c3792eb609b2d248475f3267b91af3')
        source=''.join(json.loads(raw)['hunks'][0]['beforeLines'])
        def legacy_action(choice,name):
            row=unsaved_dialog_action(choice,name)
            return {'controlId':row['sourceDefinedLogicalId'],**{key:value for key,value in row.items() if key!='sourceDefinedLogicalId'}}
        namespace={'unsaved_dialog_action':legacy_action}
        exec(compile(textwrap.dedent(source),'<fixed-original-unsaved>','exec'),namespace)
        for kinds in (['no-window'],['many-windows'],['bind-reject'],['wrong-title'],['wrong-prompt'],
                ['no-button'],['title-api'],['prompt-api']):
            with self.subTest(kinds=kinds):
                previous=self.exercise(kinds,method=namespace['choose_unsaved'])
                current=self.exercise(kinds)
                self.assertEqual(current.events,previous.events)
                self.assertEqual(current.error is None,previous.error is None)
        previous=self.exercise(['valid'],method=namespace['choose_unsaved'])
        current=self.exercise(['valid'])
        self.assertIs(previous.error,previous.primary)
        self.assertNotIn('input',previous.events)
        self.assertIsNone(current.error)
        self.assertEqual(current.events.count('input'),1)

if __name__ == '__main__': unittest.main()


class UnsavedLocaleDefinitionTests(unittest.TestCase):
    def test_source_defined_english_actions_keep_ids_and_exact_document_prompt(self):
        from native_document_policy import unsaved_dialog_action
        for choice, label, logical_id in (('저장', 'Save', 1004), ('저장 안 함', 'Discard', 1008), ('취소', 'Cancel', 1001)):
            self.assertEqual(unsaved_dialog_action(choice, 'source.hwpx', locale_code=2),
                {'sourceDefinedLogicalId': logical_id, 'label': label, 'title': 'Confirm save',
                 'promptText': 'Save changes to source.hwpx?'})
        for code in (0, True, 'en', None, 3):
            with self.subTest(code=code), self.assertRaises(AssertionError):
                unsaved_dialog_action('취소', 'source.hwpx', locale_code=code)

    def test_english_and_korean_definitions_match_the_pinned_public_catalogues(self):
        import hashlib,json,re
        from native_document_policy import unsaved_dialog_action
        from test_supported_selector_locale import SOURCE
        for code, locale in ((1, 'ko'), (2, 'en')):
            raw=(ROOT/f'tests/fixtures/rhwp-0.9.2-locale-{locale}.ts').read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), SOURCE['files'][locale]['sha256'])
            hop=(ROOT/f'tests/fixtures/hop-0.5.6-locale-{locale}.ts').read_bytes()
            self.assertEqual(hashlib.sha256(hop).hexdigest(), {'ko':'e604175926ca41a61d66d9ffc5d0953fff827e445159dfd0dcfc0daa137000b3','en':'3f98594a777a569e6995581ffdc8963820f5cb2874975050cec6383affa0c0dc'}[locale])
            def text(data,key):
                matches=re.findall(r'^\s*"'+re.escape(key)+r'": ("(?:[^"\\]|\\.)*"),?$', data.decode(), re.M)
                self.assertEqual(len(matches),1);return json.loads(matches[0])
            for choice,key in (('저장','command.file.save.label'),('저장 안 함','dialog.unsavedChanges.discardBtn.text')):
                actual=unsaved_dialog_action(choice,'source.hwpx',locale_code=code)
                self.assertEqual(actual['label'],text(raw,key))
                self.assertEqual(actual['title'],text(raw,'dialog.unsavedChanges.title'))
                self.assertEqual(actual['promptText'],text(hop,'hop.save.confirmPrompt').replace('{name}','source.hwpx'))
            self.assertEqual(unsaved_dialog_action('취소','source.hwpx',locale_code=code)['label'],text(hop,'hop.common.cancel'))


if __name__=='__main__':unittest.main()
