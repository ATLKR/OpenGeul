"""Draft actual Windows page/HWND boundary for document preservation UI cases.

Requires the small opt-in driver.native_dialog(owner_scope=...) patch supplied
with this draft. No product bridge, engine method, synthetic close or IPC input.
Native success must come from a future actual full Windows run.
Activation clicks change the caret: this helper covers committed text, not a
pending selection, drag, clipboard read or live IME-composition preservation.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from native_clipboard import forward_clipboard_console, forward_clipboard_pageerror

from native_document_policy import (EDITOR_CLASSES, IDENTITY, choose_editor_hwnd,
    require_editor, require_hit, require_focus_map, require_owned_dialog,
    double_checked_action, require_dialog_action, require_filename_control, unsaved_dialog_action)

class OwnedDocumentWindows:
    def __init__(self, session):
        if session.mode != 'native' or os.name != 'nt' or session.proc.poll() is not None:
            raise AssertionError('Actual running Windows native editor is required')
        from pywinauto import Desktop
        from print_focus import WindowsFocusProbe, _bind_native_print_processes
        self.session = session
        self.desktop = Desktop(backend='win32')
        self.probe = WindowsFocusProbe()
        self.runtime = json.loads((session.folder/'runtime.json').read_text(encoding='utf-8'))
        self.pages = {}; self.windows = {}; self.dialogs = {}; self.records = []; self.fatal_error = None
        self.processes, self.bind_process = _bind_native_print_processes(
            self.probe, session.proc.pid, session.proc.pid, self.runtime, int(session.proc._handle))
        original_handler = getattr(session, 'dialog_handler', None)
        if not callable(original_handler):
            self.probe.close()
            raise AssertionError('Opt-in unexpected-dialog boundary is missing from the driver')
        session.page.remove_listener('dialog', original_handler)
        session.page.on('dialog', self._unexpected_web_dialog('initial'))

    def _unexpected_web_dialog(self, key):
        def unexpected(dialog):
            self.fatal_error = RuntimeError('Unexpected web dialog in an owned native document window')
            self.session.dialogs.append({'type': dialog.type, 'message': dialog.message, 'pageKey': key})
            try:
                dialog.dismiss()
            finally:
                raise self.fatal_error
        return unexpected

    def close(self):
        self.write_evidence()
        self.probe.close()

    def write_evidence(self):
        if len(self.records) > 200:
            raise AssertionError('Owned document input evidence exceeds its bound')
        (self.session.folder/'native-document-ownership.json').write_text(json.dumps({
            'formatVersion': 1, 'kind': 'actual-native-input-observations',
            'sourceQualified': False, 'productTelemetry': False,
            'appPid': self.session.proc.pid, 'records': self.records,
        }, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

    def _record(self, operation, record):
        if len(self.records) >= 200:
            raise AssertionError('Owned document input evidence exceeds its bound')
        self.records.append({'operation': operation, **record})
        self.write_evidence()

    def _app(self):
        if self.fatal_error is not None:
            raise self.fatal_error
        self.probe.verify_process(self.session.proc.pid, self.processes[self.session.proc.pid])

    def _roots(self):
        self._app()
        values = []
        for window in self.desktop.windows(process=self.session.proc.pid):
            if window.is_visible() and window.class_name() in EDITOR_CLASSES:
                values.append(self.probe.window(window.handle))
        if len(values) > 32:
            raise AssertionError('Actual native editor root inventory exceeds its bound')
        return values

    def _focus_rows(self):
        live = [page for page in self.session.context.pages if not page.is_closed()]
        owned = [page for page in self.pages.values() if not page.is_closed()]
        if len(live) != len(owned) or any(page not in owned for page in live):
            raise AssertionError('An unbound live document page exists in this native session')
        return [{'pageKey': key, 'focused': page.evaluate('document.hasFocus()')}
                for key, page in self.pages.items() if not page.is_closed()]

    def first(self, key='A'):
        if self.pages:
            raise AssertionError('The first page/HWND mapping is already held')
        rows = self._roots()
        hwnd = choose_editor_hwnd([], rows, self.session.proc.pid)
        return self._bind(key, self.session.page, next(row for row in rows if row['hwnd'] == hwnd))

    def _bind(self, key, page, row):
        if key in self.pages or row['hwnd'] in self.windows:
            raise AssertionError('Page/HWND mapping is duplicate')
        # CDP defaults emulate every page as focused; native ownership needs actual focus.
        cdp = self.session.context.new_cdp_session(page)
        try:
            cdp.send('Emulation.setFocusEmulationEnabled', {'enabled': False})
        except BaseException:
            try: cdp.detach()
            except BaseException: pass
            raise
        cdp.detach()
        self.pages[key] = page
        window = BoundDocumentWindow(self, key, page, row)
        self.windows[row['hwnd']] = window
        window.prepare()
        return window

    def new(self, parent, key='B'):
        from driver import until
        from playwright.sync_api import expect
        before = self._roots()
        with self.session.context.expect_page(timeout=30000) as event:
            parent.menu('file:new-window')
        page = event.value
        page.set_default_timeout(15000)
        def clipboard_console_handler(message,bound_page=page):
            self.session.messages.append({'type': message.type, 'text': message.text, 'pageKey': key})
            forward_clipboard_console(self.session,bound_page,message)
        def clipboard_pageerror_handler(error,bound_page=page):
            self.session.errors.append(f'{key}: {error}')
            forward_clipboard_pageerror(self.session,bound_page,error)
        page.on('console', clipboard_console_handler)
        page.on('pageerror', clipboard_pageerror_handler)
        page.on('request', lambda request: self.session.requests.append(request.url))
        # Unexpected web alert/confirm is a failure, never auto-consented.
        page.on('dialog', self._unexpected_web_dialog(key))
        expect(page.locator('#studio-root')).to_be_visible(timeout=30000)
        page.locator('textarea[aria-label="문서 편집 입력"]').wait_for(state='attached')
        observed = {}
        def one_new():
            rows = self._roots()
            hwnd = choose_editor_hwnd(before, rows, self.session.proc.pid)
            observed['row'] = next(row for row in rows if row['hwnd'] == hwnd)
            return True
        until(one_new, timeout=30, pump=lambda seconds: parent.page.wait_for_timeout(seconds*1000))
        # New WebView processes are inspected from current actual process state.
        from native_architecture import verify_webview2
        self.runtime['webview2Native'] = verify_webview2(
            self.session.proc.pid, self.runtime['nativeArchitecture']['architecture'])
        return self._bind(key, page, observed['row'])

class BoundDocumentWindow:
    def __init__(self, owner, key, page, record):
        self.owner = owner; self.key = key; self.page = page; self.bound = record.copy()
        self.hwnd = record['hwnd']
        self.picker_purpose = None

    def _editor(self, *, modal=False):
        self.owner._app()
        actual = self.owner.probe.window(self.hwnd)
        if modal:
            if ({key: actual[key] for key in IDENTITY} != {key: self.bound[key] for key in IDENTITY}
                    or not actual['visible']):
                raise AssertionError('Modal parent editor identity changed')
            return actual
        return require_editor(actual, self.bound)

    def _bind_pid(self, pid):
        from print_focus import _bind_native_print_processes
        processes, bind = _bind_native_print_processes(self.owner.probe, pid,
            self.owner.session.proc.pid, self.owner.runtime, int(self.owner.session.proc._handle))
        self.owner.processes.update(processes)
        return processes

    def _point_observation(self):
        window = self._editor()
        wrapper = self.owner.desktop.window(handle=self.hwnd).wrapper_object()
        box = self.page.locator('#editor-area').bounding_box()
        viewport = self.page.evaluate('({width: innerWidth, height: innerHeight, ratio: devicePixelRatio})')
        if (not box or any(type(viewport.get(key)) not in (float, int) for key in ('width', 'height', 'ratio'))
                or viewport['ratio'] <= 0 or min(box['width'], box['height']) <= 0):
            raise AssertionError('Actual editor page has no usable physical input bounds')
        css = (box['x']+box['width']/2, box['y']+box['height']/2)
        if not (0 < css[0] < viewport['width'] and 0 < css[1] < viewport['height']):
            raise AssertionError('Actual editor input point is outside its viewport')
        origin = wrapper.client_to_screen((0, 0))
        point = (round(origin[0]+css[0]*viewport['ratio']), round(origin[1]+css[1]*viewport['ratio']))
        hit = self.owner.probe.window(self.owner.probe.hit(point))
        processes = self._bind_pid(hit['pid'])
        for pid, record in processes.items(): self.owner.probe.verify_process(pid, record)
        require_hit(hit, window, processes)
        if self.owner.probe.foreground() != self.hwnd:
            raise AssertionError('Native editor input point is not in the exact foreground HWND')
        return {'pageKey': self.key, 'window': window, 'point': list(point), 'hit': hit,
                'foreground': self.hwnd, 'processes': list(processes.values())}

    def prepare(self):
        """One explicitly owned activation/click, then public read-only focus mapping."""
        from driver import until
        from pywinauto import mouse
        self._editor()
        self.owner.desktop.window(handle=self.hwnd).wrapper_object().set_focus()
        record = double_checked_action(self._point_observation,
            lambda observed: mouse.click(coords=tuple(observed['point'])))
        self.owner._record('editor-physical-focus-click', record)
        focus_rows = None
        focus_read_count = 0
        focus_evaluation_completed = False
        focus_native = [None, None]

        def native_snapshot():
            try:
                from native_focus_snapshot import snapshot
                return snapshot(self, focus_deadline)
            except BaseException:
                return None

        def focus_ready():
            nonlocal focus_rows, focus_read_count, focus_evaluation_completed
            focus_read_count += 1
            focus_rows = None
            focus_evaluation_completed = False
            focus_native[:] = [None, None]  # Never attach an earlier attempt's OS reads.
            focus_native[0] = native_snapshot()
            try:
                focus_rows = self.owner._focus_rows()
            finally:
                focus_native[1] = native_snapshot()
            focus_evaluation_completed = True
            return require_focus_map(self.key, focus_rows)

        import time
        focus_deadline = time.monotonic() + 10
        try:
            until(focus_ready, timeout=10,
                  pump=lambda seconds: self.page.wait_for_timeout(seconds*1000))
        except BaseException:
            try:
                from native_document_policy import focus_map_failure_observation
                self.owner._record('focus-map-failure-numeric', focus_map_failure_observation(
                    self.key, focus_rows, focus_read_count, focus_evaluation_completed))
            except BaseException:
                pass
            try:
                from native_focus_snapshot import failure_observation
                numeric = failure_observation(*focus_native, focus_read_count, focus_evaluation_completed)
                if numeric is not None:
                    self.owner._record('focus-map-native-around-dom-numeric', numeric)
            except BaseException:
                pass
            raise
        return self._ready()

    def _ready(self):
        window = self._editor()
        if self.page.is_closed() or self.owner.probe.foreground() != self.hwnd:
            raise AssertionError('Native page/HWND lost ownership before document input')
        focus = require_focus_map(self.key, self.owner._focus_rows())
        return {'pageKey': self.key, 'window': window, 'foreground': self.hwnd, 'focus': focus}

    def menu(self, command):
        from driver import menu
        self.prepare()
        record = double_checked_action(self._ready, lambda observed: menu(self.page, command))
        self.owner._record(command, record)

    def edit(self, text):
        from driver import edit
        self.prepare()
        record = double_checked_action(self._ready, lambda observed: edit(self.page, text))
        self.owner._record('public-textarea-committed-input', {**record, 'characters': len(text)})

    def request_close(self):
        from pywinauto import keyboard
        self.prepare()
        record = double_checked_action(self._ready,
            lambda observed: keyboard.send_keys('%{F4}', pause=.02, vk_packet=False))
        self.owner._record('native-Alt-F4-on-exact-editor', record)

    def wait_loaded(self, name, *, new_document=False):
        from playwright.sync_api import expect
        from driver import wait_native_loaded
        wait_native_loaded(self.page, name, new_document=new_document, timeout=60000)
        expect(self.page.locator('#style-bar')).to_have_css('pointer-events', 'auto', timeout=60000)
        self.page.locator('textarea[aria-label="문서 편집 입력"]').wait_for(state='attached')

    def open(self, path):
        self.menu('file:open')
        self.picker(path, purpose='open')
        self.wait_loaded(path.name)

    def picker(self, target, *, cancel=False, purpose='save'):
        # Existing vetted filename controls/readiness path remains authoritative.
        if target is not None and not Path(target).resolve().is_relative_to(self.owner.session.folder.parent.resolve()):
            raise AssertionError('Document picker target is outside this owned UI case')
        if purpose not in ('open', 'save') or self.picker_purpose is not None:
            raise AssertionError('Native document picker purpose is invalid or already pending')
        self.picker_purpose = purpose
        try:
            self.owner.session.native_dialog(target, cancel=cancel, owner_scope=self)
        finally:
            self.picker_purpose = None

    def _dialog_live(self, dialog):
        parent = self._editor(modal=True)
        row = self.owner.probe.window(dialog.handle)
        require_owned_dialog(row, parent, set(self.owner.windows))
        if dialog.process_id() != parent['pid'] or dialog.class_name() != '#32770':
            raise AssertionError('Dialog wrapper no longer belongs to the exact editor')
        if self.picker_purpose is not None:
            titles = {'open': ('Open', '열기'), 'save': ('Save As', '다른 이름으로 저장', 'Save', '저장')}
            if dialog.window_text() not in titles[self.picker_purpose]:
                raise AssertionError('Owned dialog is not the expected Open/Save picker')
        identity = {key: row[key] for key in IDENTITY}
        previous = self.owner.dialogs.get(dialog.handle)
        if previous is not None and previous != identity:
            raise AssertionError('Exact owned dialog HWND/thread identity changed')
        self.owner.dialogs[dialog.handle] = identity
        for hwnd in row['owners']:
            owner = self.owner.probe.window(hwnd)
            if owner['pid'] != parent['pid'] or owner['root'] != hwnd:
                raise AssertionError('Dialog native owner ancestry changed')
        return row

    def bind_dialog(self, dialog):
        return self._dialog_live(dialog)

    def finish_dialog(self, hwnd):
        if self.owner.probe.user.IsWindow(hwnd) and self.owner.probe.user.IsWindowVisible(hwnd):
            raise AssertionError('Exact owned dialog still exists after its action')
        self.owner.dialogs.pop(hwnd, None)
        self.owner._record('native-owned-dialog-ended', {'pageKey': self.key, 'hwnd': hwnd,
                                                        'observedVisible': False})

    def before_filename_input(self, dialog, control, *, _numeric=None):
        try:
            if _numeric is not None: _numeric['stageCode'] = 1
        except BaseException:
            pass
        row = self._dialog_live(dialog)
        child = self.owner.probe.window(control.handle)
        parent = control.parent()
        combo = self.owner.probe.window(parent.handle)
        require_filename_control(child, combo, row, _numeric=_numeric)
        if (control.handle != child['hwnd'] or control.process_id() != row['pid']
                or control.class_name() != 'Edit' or parent.class_name() != 'ComboBox'
                or self.owner.probe.parent(control.handle) != parent.handle):
            raise AssertionError('Native filename wrapper or ComboBox parent changed')
        rect = control.rectangle()
        bounds = [rect.left, rect.top, rect.right, rect.bottom]
        client = dialog.client_rect()
        client_bounds = [client.left, client.top, client.right, client.bottom]
        if (any(type(value) is not int or not -2**31 <= value < 2**31
                for value in (*bounds, *client_bounds))
                or rect.right <= rect.left or rect.bottom <= rect.top
                or client.right <= client.left or client.bottom <= client.top):
            raise AssertionError('Native filename control or picker has no usable actual bounds')
        left, top = dialog.client_to_screen((client.left, client.top))
        right, bottom = dialog.client_to_screen((client.right, client.bottom))
        screen = [left, top, right, bottom]
        if (any(type(value) is not int or not -2**31 <= value < 2**31 for value in screen)
                or right <= left or bottom <= top):
            raise AssertionError('Native filename picker screen bounds are invalid')
        visible = [max(rect.left, left), max(rect.top, top), min(rect.right, right), min(rect.bottom, bottom)]
        if visible[2] <= visible[0] or visible[3] <= visible[1]:
            raise AssertionError('Native filename control has no visible picker client intersection')
        point = ((visible[0]+visible[2])//2, (visible[1]+visible[3])//2)
        hit = self.owner.probe.window(self.owner.probe.hit(point))
        foreground = self.owner.probe.foreground()
        def observed_failure(key, failed):
            try:
                if _numeric is not None and type(failed) is bool:
                    _numeric[key] = int(not failed)
            except BaseException:
                pass
            return failed
        if (observed_failure('hitMatchesChild', hit != child)
                or observed_failure('foregroundMatchesDialog', foreground != row['hwnd'])):
            # BEGIN FILENAME_POINT_FAILURE_HOOK_V1
            try:
                from native_document_policy import filename_point_failure_observation
                point_failure = filename_point_failure_observation(
                    child, hit, row, foreground, bounds, client_bounds, screen, visible, point)
                if point_failure is not None:
                    self.owner._record('filename-point-failure-numeric', point_failure)
            except BaseException:
                pass
            # END FILENAME_POINT_FAILURE_HOOK_V1
            raise AssertionError('Native filename screen point or foreground is outside the exact owned Edit')
        try:
            if _numeric is not None: _numeric['stageCode'] = 7
        except BaseException:
            pass
        return {'pageKey': self.key, 'dialog': row, 'title': dialog.window_text(),
                'purpose': self.picker_purpose, 'filename': child, 'combo': combo,
                'filenameBounds': bounds, 'pickerClientBounds': client_bounds,
                'pickerScreenBounds': screen, 'visibleFilenameBounds': visible,
                'point': list(point), 'hit': hit, 'foreground': foreground}

    def set_filename(self, dialog, control, text):
        if self.picker_purpose not in ('open', 'save'):
            raise AssertionError('Native filename input requires the independently requested picker purpose')
        attempt = 0; numeric = None; input_started = False
        def read():
            nonlocal attempt, numeric
            attempt += 1
            numeric = None
            try: numeric = {'stageCode': 1, 'knownMask': 0, 'passedMask': 0,
                            'hitMatchesChild': -1, 'foregroundMatchesDialog': -1}
            except BaseException: pass
            return self.before_filename_input(dialog, control, _numeric=numeric)
        def write(observed):
            nonlocal input_started
            input_started = True
            return control.set_edit_text(text)
        try:
            record = double_checked_action(read, write)
        except BaseException:
            if not input_started:
                try:
                    from native_document_policy import filename_identity_failure_observation
                    diagnostic = filename_identity_failure_observation(attempt, numeric)
                    if diagnostic is not None:
                        self.owner._record('filename-identity-failure-numeric', diagnostic)
                except BaseException:
                    pass
            raise
        self.owner._record('native-owned-filename-input-once', {**record, 'characters': len(text)})

    def _prompt_text(self, dialog):
        from pywinauto import Desktop
        from uia_snapshot import snapshot_descendants
        return '\n'.join(control.window_text() for control in snapshot_descendants(
            Desktop(backend='uia').window(handle=dialog.handle), control_type='Text') if control.window_text())

    def _button_observation(self, dialog, button, expected, *, _numeric=None):
        def stage(code):
            try:
                if _numeric is not None: _numeric['stageCode'] = code
            except BaseException:
                pass
        def checked(bit, failed):
            try:
                if _numeric is not None:
                    _numeric['knownMask'] |= bit
                    if not failed: _numeric['passedMask'] |= bit
            except BaseException:
                pass
            return failed
        stage(1)
        row = self._dialog_live(dialog)
        stage(2)
        child = self.owner.probe.window(button.handle)
        rect = button.rectangle()
        bounds = [rect.left, rect.top, rect.right, rect.bottom]
        if (button.process_id() != row['pid'] or button.class_name() != 'Button'
                or child['pid'] != row['pid'] or child['root'] != row['hwnd']
                or not child['visible'] or not child['enabled']
                or any(type(value) is not int for value in bounds)
                or rect.right <= rect.left or rect.bottom <= rect.top):
            raise AssertionError('Native dialog action button is not owned and ready')
        point = (round((rect.left+rect.right)/2), round((rect.top+rect.bottom)/2))
        stage(3)
        hit = self.owner.probe.window(self.owner.probe.hit(point))
        parents = []; current = hit['hwnd']
        for _ in range(16):
            if not current or current in parents: break
            parents.append(current)
            if current == row['hwnd']: break
            current = self.owner.probe.parent(current)
        stage(4)
        if (checked(1, hit['pid'] != row['pid']) or checked(2, hit['root'] != row['hwnd'])
                or checked(4, button.handle not in parents) or checked(8, row['hwnd'] not in parents)
                or checked(16, self.owner.probe.foreground() != row['hwnd'])):
            raise AssertionError('Physical dialog button point/foreground is outside the exact owned action')
        stage(5)
        actual = {'label': button.window_text().replace('&', '').strip(),
            'title': dialog.window_text(),
            'promptText': self._prompt_text(dialog) if expected['promptText'] is not None else None,
        }
        if self.picker_purpose is None:
            from native_document_policy import require_unsaved_dialog_action
            ready=[item for item in dialog.descendants(class_name='Button') if item.is_visible() and item.is_enabled()]
            if len(ready)!=3:raise AssertionError('TaskDialog source button configuration changed')
            buttons=[{'window':self.owner.probe.window(item.handle),'wrapperHwnd':item.handle,
                'controlId':item.control_id(),'label':item.window_text().replace('&','').strip()}
                for item in ready]
            semantics=require_unsaved_dialog_action({'dialog':row,'buttons':buttons,
                'selectedHwnd':button.handle,'title':actual['title'],'promptText':actual['promptText']},expected)
        else:
            semantics=require_dialog_action({'controlId':button.control_id(),**actual},expected)
        record = {'pageKey': self.key, 'dialog': row, 'button': child, 'controlId': button.control_id(),
                'buttonBounds': bounds, 'point': list(point), 'hit': hit, 'ancestors': parents,
                'foreground': row['hwnd'], 'semantics': semantics}
        if self.picker_purpose is None:record['sourceDefinedLogicalId']=semantics['sourceDefinedLogicalId']
        stage(6)
        return record

    def click_dialog_button(self, dialog, button, *, expected_control_id=None,expected_source_logical_id=None,
                            expected_label=None, expected_title=None, expected_prompt=None):
        from pywinauto import mouse
        self._dialog_live(dialog)
        label = button.window_text().replace('&', '').strip()
        title = dialog.window_text()
        if self.picker_purpose is not None:
            if expected_source_logical_id is not None:raise AssertionError('Picker input cannot claim TaskDialog command identity')
            labels = {2: ('Cancel', '취소'), 1: {
                'open': ('Open', '열기', '열기(O)'),
                'save': ('Save', '저장', '저장(S)'),
            }[self.picker_purpose]}
            if expected_control_id not in labels or label not in labels[expected_control_id]:
                raise AssertionError('Picker button ID/label does not match the independent requested action')
        elif expected_label is None or expected_title is None or expected_prompt is None:
            raise AssertionError('TaskDialog input requires the selected document/choice semantics')
        expected = {'controlId': expected_control_id, 'label': expected_label or label,
                    'title': expected_title or title, 'promptText': expected_prompt}
        if self.picker_purpose is None:
            if expected_control_id is not None:raise AssertionError('TaskDialog input cannot equate GWL_ID with its command')
            expected['sourceDefinedLogicalId']=expected_source_logical_id;del expected['controlId']
        else:require_dialog_action(expected, expected)
        dialog.set_focus()
        attempt = 0; numeric = None; input_started = False
        def read():
            nonlocal attempt, numeric
            attempt += 1
            numeric = None
            try: numeric = {'stageCode': 1, 'knownMask': 0, 'passedMask': 0}
            except BaseException: pass
            return self._button_observation(dialog, button, expected, _numeric=numeric)
        def click(observed):
            nonlocal input_started
            input_started = True
            mouse.click(coords=tuple(observed['point']))
        try:
            record = double_checked_action(read, click)
        except BaseException:
            if not input_started:
                try:
                    from native_document_policy import dialog_button_point_failure_observation
                    diagnostic = dialog_button_point_failure_observation(attempt, numeric)
                    if diagnostic is not None:
                        self.owner._record('dialog-button-point-failure-numeric', diagnostic)
                except BaseException:
                    pass
            raise
        self.owner._record('native-owned-dialog-button-once', record)

    def choose_unsaved(self, choice, expected_name, *, new_document=False):
        from driver import until, native_locale_code, NATIVE_PUBLIC_TEXT
        if type(new_document) is not bool or (new_document and expected_name is not None):
            raise AssertionError('Invalid explicit unsaved new-document contract')
        expected = unsaved_dialog_action(choice, NATIVE_PUBLIC_TEXT['newDocumentName'][1] if new_document else expected_name)
        observed = {}
        read_count = 0
        diagnostic = None
        def note(**values):
            nonlocal diagnostic
            try:
                if diagnostic is not None: diagnostic.update(values)
            except BaseException:
                diagnostic = None  # Never reuse a partial or previous attempt.
        def ready():
            nonlocal read_count, diagnostic, expected
            read_count = min(read_count + 1, 2147483647)
            diagnostic = None
            locale_code = native_locale_code(self.page)
            if locale_code == 0:
                return False
            document_name = NATIVE_PUBLIC_TEXT['newDocumentName'][locale_code] if new_document else expected_name
            expected = unsaved_dialog_action(choice, document_name, locale_code=locale_code)
            try:
                diagnostic = {'schemaVersion': 1, 'diagnosticOnly': 1, 'acceptanceEligible': 0,
                    'readCount': read_count, 'stageCode': 1, 'stageOutcomeKnown': 0, 'stagePassed': 0,
                    'rowCountKnown': 0, 'rowCount': 0,
                    'selectedButtonCountKnown': 0, 'selectedButtonCount': 0,
                    'expectedControlId': expected['sourceDefinedLogicalId'], 'observationAtomic': 0,
                    'consecutiveFailureEvidence': 0}
            except BaseException:
                pass
            rows = [window for window in self.owner.desktop.windows(process=self.owner.session.proc.pid)
                    if window.class_name() == '#32770' and window.is_visible() and window.is_enabled()]
            note(stageCode=2, rowCountKnown=1, rowCount=len(rows),
                 stageOutcomeKnown=int(len(rows) != 1), stagePassed=0)
            if len(rows) != 1: return False
            dialog = rows[0]
            note(stageCode=3, stageOutcomeKnown=0, stagePassed=0)
            native_dialog = self.bind_dialog(dialog)
            note(stageCode=4)
            if dialog.window_text() != expected['title']:
                note(stageOutcomeKnown=1, stagePassed=0)
                raise AssertionError('Expected the exact product unsaved-changes TaskDialog')
            note(stageCode=5, stageOutcomeKnown=0, stagePassed=0)
            texts = self._prompt_text(dialog)
            if texts != expected['promptText']:
                note(stageOutcomeKnown=1, stagePassed=0)
                raise AssertionError('Unsaved dialog is not asking about this exact owned document')
            note(stageCode=6, stageOutcomeKnown=0, stagePassed=0)
            ready_buttons = [button for button in dialog.descendants(class_name='Button')
                             if button.is_visible() and button.is_enabled()]
            buttons = [button for button in ready_buttons if button.window_text().replace('&', '').strip() == expected['label']]
            note(stageCode=7, selectedButtonCountKnown=1, selectedButtonCount=len(buttons),
                 stageOutcomeKnown=int(len(buttons) != 1), stagePassed=0)
            if len(buttons) != 1: return False
            note(stageCode=8, stageOutcomeKnown=0, stagePassed=0)
            from native_document_policy import require_unsaved_dialog_action
            if len(ready_buttons)!=3:note(stageOutcomeKnown=1,stagePassed=0);raise AssertionError('TaskDialog source button configuration changed')
            configuration=[{'window':self.owner.probe.window(item.handle),'wrapperHwnd':item.handle,
                'controlId':item.control_id(),'label':item.window_text().replace('&','').strip()} for item in ready_buttons]
            try:require_unsaved_dialog_action({'dialog':native_dialog,'buttons':configuration,
                'selectedHwnd':buttons[0].handle,'title':dialog.window_text(),'promptText':texts},expected)
            except AssertionError:note(stageOutcomeKnown=1,stagePassed=0);raise
            note(stageCode=9, stageOutcomeKnown=1, stagePassed=1)
            observed.update(dialog=dialog, button=buttons[0])
            return True
        try:
            until(ready, timeout=20, pump=lambda seconds: self.page.wait_for_timeout(seconds*1000))
        except BaseException:
            try:
                if diagnostic is not None:
                    self.owner._record('unsaved-dialog-failure-numeric', diagnostic)
            except BaseException:
                pass
            raise
        dialog = observed['dialog']; hwnd = dialog.handle
        self.click_dialog_button(dialog, observed['button'], expected_source_logical_id=expected['sourceDefinedLogicalId'],
                                 expected_label=expected['label'], expected_title=expected['title'],
                                 expected_prompt=expected['promptText'])
        until(lambda: not self.owner.probe.user.IsWindow(hwnd)
              or not self.owner.probe.user.IsWindowVisible(hwnd), timeout=20,
              pump=lambda seconds: self.page.wait_for_timeout(seconds*1000))
        self.finish_dialog(hwnd)

    def wait_closed(self):
        import time
        from driver import until
        deadline = time.monotonic() + 30
        def remaining():
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise AssertionError('Owned document close exceeded its original 30-second budget')
            return seconds
        # is_closed() reads Playwright's cached state. A native Alt-F4 close
        # needs the dispatcher to deliver its event; time.sleep cannot do that.
        if not self.page.is_closed():
            self.page.wait_for_event('close', timeout=remaining() * 1000)
        until(lambda: not self.owner.probe.user.IsWindow(self.hwnd) and self.page.is_closed(),
              timeout=remaining())
        remaining()  # A late event or native read cannot qualify after the deadline.

    def save_existing(self, path):
        from driver import until, wait_native_status
        self.menu('file:save')
        wait_native_status(self.page,'saved',timeout=30000)
        self.page.wait_for_function('!document.title.startsWith("• ")', timeout=30000)
        until(path.is_file)
        return path

    def save_first(self, path, *, cancel=False):
        from driver import until, wait_native_status
        self.menu('file:save')
        self.picker(path, cancel=cancel)
        if cancel:
            # Picker disappearance alone is not bridge-lock-release success.
            return None
        wait_native_status(self.page,'saved',timeout=30000)
        self.page.wait_for_function('!document.title.startsWith("• ")', timeout=30000)
        until(path.is_file)
        return path
