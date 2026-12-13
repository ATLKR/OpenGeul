"""Production UI automation. No app test APIs, IPC mocks or private document corpus."""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from playwright.sync_api import sync_playwright, expect
from lifecycle_observer import LifecycleObserver
from native_controls import filename_control, explorer_window_binding, explorer_item_binding, physical_explorer_selection, require_explorer_selection, acknowledge_information_dialog
from ui_contract import canonical_local_path
from webview_debug import MachineRegistry, ScopedDebugOverride, debug_arguments
from native_architecture import verify_executable, verify_host, verify_process, verify_webview2, require_architecture
from native_clipboard import forward_clipboard_console, forward_clipboard_pageerror


def until(check, timeout=25, *, pump=None):
    deadline=time.monotonic()+timeout
    error=None
    while time.monotonic()<deadline:
        try:
            value=check()
            if value: return value
        except (OSError, ValueError, AssertionError) as exc: error=exc
        (pump(.1) if pump else time.sleep(.1))
    raise AssertionError(f'Condition timed out after {timeout}s; last error: {error}')

def digest(path: Path) -> str: return hashlib.sha256(path.read_bytes()).hexdigest()


NATIVE_STATUS_PREDICATE = """(key) => {
    const locale = document.documentElement?.lang;
    if ((locale !== 'ko' && locale !== 'en') || (key !== 'chooseFile' && key !== 'saved' && key !== 'exportedPdf')) return false;
    const messages = {
        ko: {chooseFile: 'HWP 파일을 선택해주세요.', saved: '저장 완료', exportedPdf: 'PDF 내보내기 완료'},
        en: {chooseFile: 'Choose an HWP file.', saved: 'Saved', exportedPdf: 'PDF exported'}
    };
    const nodes = document.querySelectorAll('#sb-message');
    return nodes.length === 1 && nodes[0].textContent === messages[locale][key];
}"""


def wait_native_status(page, key, *, timeout):
    if type(key) is not str or key not in ('chooseFile', 'saved', 'exportedPdf'):
        raise ValueError('Unknown native public status key')
    # Reobserve the effective locale within the original wait, including startup transitions.
    status_handle = page.wait_for_function(NATIVE_STATUS_PREDICATE, arg=key, timeout=timeout)
    status_handle.dispose()



NATIVE_LOCALE_PREDICATE = "() => document.documentElement?.lang === 'ko' ? 1 : document.documentElement?.lang === 'en' ? 2 : 0"
NATIVE_PUBLIC_TEXT = {
    'newDocumentName': {1: '새 문서.hwp', 2: 'New Document.hwp'},
    'textboxKeepRatio': {1: '비율 유지', 2: 'Keep ratio'},
    'about': {1: '제품 정보', 2: 'About'},
    'replaceAll': {1: '모두 바꾸기', 2: 'Replace All'},
    'openFailurePrefix': {1: '파일 열기 실패: ', 2: 'Open file failed: '},
    'openErrorAlertPrefix': {1: '파일 열기에 실패했습니다:\n', 2: 'Open file failed:\n'},
    'dropFailurePrefix': {1: '파일 로드 실패: ', 2: 'Failed to load the file: '},
    'noRecent': {1: '최근 문서가 없습니다', 2: 'No recent documents'},
    'noRecentAlert': {1: '최근 문서가 없습니다.', 2: 'No recent documents.'},
    'cancel': {1: '취소', 2: 'Cancel'},
}
NATIVE_LOADED_PREDICATE = r"""(request) => {
    const nodes = document.querySelectorAll('#sb-message');
    if (nodes.length !== 1) return false;
    const text = nodes[0].textContent;
    if (!request.newDocument) return typeof text === 'string' && text.includes(request.name);
    const locale = document.documentElement?.lang;
    if (locale === 'ko') return /^새 문서\.hwp — [1-9][0-9]*페이지$/.test(text);
    if (locale === 'en') return /^New Document\.hwp — Pages: [1-9][0-9]*$/.test(text);
    return false;
}"""


def native_locale_code(page):
    code = page.evaluate(NATIVE_LOCALE_PREDICATE)
    if type(code) is not int or code not in (0, 1, 2):
        raise ValueError('Unknown public native locale code')
    return code


def native_public_text(page, key):
    if type(key) is not str or key not in NATIVE_PUBLIC_TEXT:
        raise ValueError('Unknown public native text key')
    return native_public_text_for_locale(native_locale_code(page), key)


def native_public_text_for_locale(code, key):
    if type(key) is not str or key not in NATIVE_PUBLIC_TEXT:
        raise ValueError('Unknown public native text key')
    if type(code) is not int or code not in (1, 2):
        raise ValueError('Unknown public native locale')
    return NATIVE_PUBLIC_TEXT[key][code]


def wait_native_loaded(page, name, *, new_document=False, timeout):
    if (type(new_document) is not bool or type(timeout) is not int or not 0 < timeout <= 60000
            or (name is not None if new_document else type(name) is not str or not 0 < len(name) <= 512)):
        raise ValueError('Invalid explicit native document-load contract')
    handle = page.wait_for_function(NATIVE_LOADED_PREDICATE,
        arg={'name': name, 'newDocument': new_document}, timeout=timeout)
    handle.dispose()

def menu(page, command: str, *, category='file'):
    page.locator(f'[data-menu="{category}"] > .menu-title').click()
    page.locator(f'.md-item[data-cmd="{command}"]').click()

def primary_modifier(page):
    # WebKit on Linux reports a macOS browser identity; use the UI platform, not runner OS.
    mac=page.evaluate("/mac/i.test(navigator.platform) || /mac os/i.test(navigator.userAgent)")
    return 'Meta' if mac else 'Control'

def edit(page, text: str):
    area=page.locator('textarea').first
    area.wait_for(state='attached')
    area.focus()
    page.keyboard.press('Meta+ArrowDown' if primary_modifier(page)=='Meta' else 'Control+End')
    # Committed Unicode input, NOT the Windows OS IME composition engine.
    page.keyboard.insert_text(text)

class Session:
    def __init__(self, mode: str, folder: Path, fixture: Path|None, *, executable: Path|None=None, browser='chromium', url='http://127.0.0.1:7700'):
        self.mode=mode; self.folder=folder; folder.mkdir(parents=True,exist_ok=True)
        self.executable=executable; self.proc=None; self.browser=None; self.context=None; self.page=None
        self.messages=[]; self.requests=[]; self.dialogs=[]; self.errors=[]
        self._clipboard_callback_sink=None
        self.lifecycle=LifecycleObserver(enabled=mode!='native',browser_code={'chromium':1,'firefox':2,'webkit':3}.get(browser,0))
        self.lifecycle.phase(1)
        self.profile=None; self.log=None; self.debug_override=None; self.pw=sync_playwright().start()
        try:
            if mode=='native':
                if os.name != 'nt' or executable is None: raise RuntimeError('Native E2E needs Windows and the production executable')
                architecture=require_architecture(os.environ.get('E2E_ARCHITECTURE','x64'))
                verify_executable(executable,architecture)
                verify_host(architecture)
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
                env=dict(os.environ)
                env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS']=debug_arguments(port)
                self.profile=Path(tempfile.mkdtemp(prefix='opengeul-e2e-profile-'))
                env['WEBVIEW2_USER_DATA_FOLDER']=str(self.profile)
                if ctypes.windll.shell32.IsUserAnAdmin():
                    self.debug_override=ScopedDebugOverride(MachineRegistry(), executable.name, port, str(self.profile),
                        runner=os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted')
                    self.debug_override.__enter__()
                self.log=(folder/'process.log').open('w',encoding='utf-8')
                arguments=[str(executable)] + ([str(fixture)] if fixture else [])
                self.proc=subprocess.Popen(arguments,cwd=executable.parent,env=env,stdout=self.log,stderr=subprocess.STDOUT)
                self.native_architecture=verify_process(self.proc.pid,executable,architecture,handle=int(self.proc._handle))
                endpoint=f'http://127.0.0.1:{port}'
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                def ready():
                    if self.proc.poll() is not None: raise RuntimeError(f'App exited: {self.proc.returncode}')
                    try:
                        with opener.open(endpoint+'/json/version',timeout=1) as response:
                            return bool(json.load(response).get('webSocketDebuggerUrl'))
                    except OSError: return False
                until(ready,60)
                self.browser=self.pw.chromium.connect_over_cdp(endpoint,no_defaults=True)
                self.context=self.browser.contexts[0]
                self.page=next((p for p in self.context.pages if not p.is_closed()),None)
                if self.page is None:
                    self.page=self.context.wait_for_event('page',timeout=30000)
            else:
                self.lifecycle.phase(2)
                self.browser=getattr(self.pw,browser).launch(headless=True)
                self.lifecycle.bind_browser(self.browser);self.lifecycle.phase(3)
                self.context=self.browser.new_context(accept_downloads=True, viewport={'width':1280,'height':900})
                self.lifecycle.bind_context(self.context)
                # Browser jobs cover the public HTML picker/download fallback,
                # not File System Access OS dialogs. Scope it before any page.
                self.context.add_init_script(
                    "Object.defineProperty(window, 'showOpenFilePicker', {value: undefined, configurable: true});"
                    "Object.defineProperty(window, 'showSaveFilePicker', {value: undefined, configurable: true});")
                self.lifecycle.phase(4)
                self.page=self.context.new_page()
                self.lifecycle.bind_page(self.page)
            # Disable resource capture so traces cannot redistribute installed fonts.
            self.lifecycle.phase(5)
            self.context.tracing.start(screenshots=True,snapshots=False,sources=False)
            self.page.set_default_timeout(15000)
            def clipboard_console_handler(message,bound_page=self.page):
                self.messages.append({'type':message.type,'text':message.text})
                forward_clipboard_console(self,bound_page,message)
            def clipboard_pageerror_handler(error,bound_page=self.page):
                self.errors.append(str(error))
                forward_clipboard_pageerror(self,bound_page,error)
            self.page.on('console',clipboard_console_handler)
            self.page.on('pageerror',clipboard_pageerror_handler)
            self.page.on('request',lambda request:self.requests.append(request.url))
            def dialog_handler(dialog):
                self.dialogs.append({'type':dialog.type,'message':dialog.message}); dialog.accept()
            self.dialog_handler=dialog_handler
            self.page.on('dialog',dialog_handler)
            if mode!='native':
                self.lifecycle.phase(6)
                self.page.goto(url,wait_until='domcontentloaded')
                self.lifecycle.phase(7)
                expect(self.page.locator('#sb-message')).to_contain_text('HWP 파일을 선택',timeout=60000)
                if fixture:
                    self.lifecycle.phase(8)
                    self.page.locator('#file-input').set_input_files(str(fixture))
            if fixture is None:
                if mode=='native':
                    wait_native_status(self.page,'chooseFile',timeout=60000)
                else:
                    expect(self.page.locator('#sb-message')).to_contain_text('HWP 파일을 선택',timeout=60000)
                menu(self.page,'file:new-doc')
            self.lifecycle.phase(9)
            if mode == 'native' and fixture is None:
                self.wait_loaded(None, new_document=True)
            else:
                self.wait_loaded(fixture.name if fixture else '새 문서.hwp')
            self.lifecycle.phase(10)
            runtime={'mode':mode,'browser':self.browser.version,
                'executableSha256':digest(executable) if executable else None,'fixtureSha256':digest(fixture) if fixture else None,
                'navigator':self.page.evaluate("({platform:navigator.platform,userAgent:navigator.userAgent,uiLocaleCode:document.documentElement?.lang==='ko'?1:document.documentElement?.lang==='en'?2:0})")}
            if mode=='native':
                runtime['nativeArchitecture']=self.native_architecture
                runtime['webview2Native']=verify_webview2(self.proc.pid,architecture)
            (folder/'runtime.json').write_text(json.dumps(runtime,indent=2),encoding='utf-8')
            self.lifecycle.phase(11)
        except BaseException as error:
            self.lifecycle.failed(error)
            self.close()
            raise

    def wait_loaded(self, name, *, new_document=False):
        if self.mode == 'native':
            wait_native_loaded(self.page, name, new_document=new_document, timeout=60000)
        else:
            if new_document:
                raise ValueError('Explicit native new-document mode requires native UI')
            self.page.wait_for_function('(name) => document.querySelector("#sb-message")?.textContent.includes(name)',arg=name,timeout=60000)
        # The filename is displayed before await canvasView.loadDocument().
        # Wait for observable editing readiness rather than adding an arbitrary delay.
        expect(self.page.locator('#style-bar')).to_have_css('pointer-events','auto',timeout=60000)
        self.page.locator('textarea[aria-label="문서 편집 입력"]').wait_for(state='attached')

    def open_public(self, path: Path):
        """실제 파일 메뉴/선택기로 같은 제품 session의 문서를 교체한다."""
        if self.mode == 'native':
            menu(self.page, 'file:open')
            self.native_dialog(path)
        else:
            with self.page.expect_file_chooser() as event:
                menu(self.page, 'file:open')
            event.value.set_files(str(path))
        self.wait_loaded(path.name)

    def pick_image(self, path: Path):
        with self.page.expect_file_chooser() as event:
            menu(self.page, 'insert:image', category='insert')
        event.value.set_files(str(path))
        # Production canvas cursor is the observable completion of decoding.
        self.page.wait_for_function('getComputedStyle(document.querySelector("#scroll-container")).cursor === "crosshair"')

    def place_image(self, *, dimensions_mm=(40, 20)):
        canvas = self.page.locator('canvas.document-page-canvas').first
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        if not box or min(box['width'], box['height']) <= 0:
            raise AssertionError('No actual production page bounds')
        x, y = box['x'] + box['width']*.35, box['y'] + box['height']*.45
        width, height = box['width']*dimensions_mm[0]/210, box['height']*dimensions_mm[1]/297
        target = {'x': x, 'y': y, 'right': x+width, 'bottom': y+height}
        if y+height >= self.page.evaluate('window.innerHeight'):
            raise AssertionError('Image placement does not fit the observed viewport')
        hit = self.page.evaluate('''(p) => {
          const canvas = document.querySelector('canvas.document-page-canvas');
          return [document.elementFromPoint(p.x, p.y), document.elementFromPoint(p.right, p.bottom)]
            .every(node => node === canvas);
        }''', target)
        if not hit:
            raise AssertionError('Image drag points are covered or miss the actual production page canvas')
        target['publicDomHitMatched'] = True
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        try:
            self.page.mouse.move(x+width, y+height, steps=12)
        finally:
            self.page.mouse.up()
        return target

    def native_keys(self, keys):
        """검증된 native HWND에 실제 Windows keyboard input을 한 번 보낸다."""
        if self.mode != 'native' or os.name != 'nt':
            raise ValueError('OS clipboard keyboard needs actual Windows native UI')
        from pywinauto import Desktop, keyboard
        from print_focus import WindowsFocusProbe, _bind_native_print_processes
        runtime = json.loads((self.folder/'runtime.json').read_text())
        windows = [w for w in Desktop(backend='win32').windows(process=self.proc.pid)
                   if w.is_visible() and w.is_enabled() and w.class_name() in ('Tauri Window', 'Chrome_WidgetWin_1')]
        if len(windows) != 1:
            raise AssertionError('Expected exactly one owned native editor input window')
        window = windows[0]
        probe = WindowsFocusProbe()
        try:
            processes, _ = _bind_native_print_processes(probe, self.proc.pid, self.proc.pid, runtime, int(self.proc._handle))
            initial = probe.window(window.handle)
            if initial['root'] != window.handle or initial['pid'] != self.proc.pid:
                raise AssertionError('Native keyboard HWND is not the owned editor')
            window.set_focus()
            for pid, record in processes.items():
                probe.verify_process(pid, record)
            if probe.foreground() != window.handle or probe.window(window.handle) != initial:
                raise AssertionError('Native editor lost ownership/focus before keyboard input')
            keyboard.send_keys(keys, pause=.02, vk_packet=False)
        finally:
            probe.close()

    def os_clipboard_text(self):
        if self.mode != 'native' or os.name != 'nt':
            raise ValueError('Actual OS clipboard read requires Windows native UI')
        user, kernel = ctypes.WinDLL('user32', use_last_error=True), ctypes.WinDLL('kernel32', use_last_error=True)
        from ctypes import wintypes
        user.OpenClipboard.argtypes = [wintypes.HWND]; user.OpenClipboard.restype = wintypes.BOOL
        user.GetClipboardData.argtypes = [wintypes.UINT]; user.GetClipboardData.restype = wintypes.HANDLE
        kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]; kernel.GlobalLock.restype = ctypes.c_void_p
        kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        if not user.OpenClipboard(None):
            raise AssertionError('Actual Windows clipboard could not be opened')
        try:
            handle = user.GetClipboardData(13)  # CF_UNICODETEXT; no synthetic ClipboardEvent.
            if not handle:
                raise AssertionError('Windows clipboard has no copied Unicode text')
            address = kernel.GlobalLock(handle)
            if not address:
                raise AssertionError('Actual Windows clipboard text could not be read')
            try:
                return ctypes.wstring_at(address)
            finally:
                kernel.GlobalUnlock(handle)
        finally:
            user.CloseClipboard()

    def export_pdf(self, target: Path, *, cancel=False):
        if self.mode != 'native':
            raise ValueError('GUI PDF export is a native desktop feature')
        menu(self.page, 'file:export-pdf')
        self.native_dialog(target, cancel=cancel, pdf_export=True)
        if cancel:
            # Closing the picker is cancellation input completion. Only the
            # caller's subsequent actual save/export success proves lock release.
            return None
        # Viewer failure is a separate native predicate. A written PDF still has
        # to pass the independent PDFium/raster oracle in the caller.
        from pywinauto import Desktop
        def completed():
            if self.page.evaluate(NATIVE_STATUS_PREDICATE, arg='exportedPdf'):
                return {'saved': True, 'viewerOpened': True}
            message = self.page.locator('#sb-message').inner_text()
            if '파일은 저장됐지만 OS 기본 앱으로 열 수 없습니다' in message:
                # The production command reports this rejected native invocation
                # through status + a real JS alert; Session records/accepts it.
                alerts = [row for row in self.dialogs if row['type'] == 'alert'
                          and '파일은 저장됐지만 OS 기본 앱으로 열 수 없습니다' in row['message']]
                if alerts and target.is_file():
                    return {'saved': True, 'viewerOpened': False, 'viewerError': message}
            dialogs = [w for w in Desktop(backend='win32').windows(process=self.proc.pid, class_name='#32770') if w.is_visible()]
            if dialogs:
                from native_controls import bind_dialog
                dialog = bind_dialog(Desktop(backend='win32'), self.proc.pid)
                accessible = Desktop(backend='uia').window(handle=dialog.handle)
                detail = '\n'.join(c.window_text() for c in accessible.descendants(control_type='Text') if c.window_text())
                if '파일은 저장됐지만 OS 기본 앱으로 열 수 없습니다' not in detail:
                    raise AssertionError('GUI PDF export failed: '+detail)
                if not target.is_file():
                    raise AssertionError('Viewer failure did not leave a real saved PDF')
                buttons = [c for c in dialog.descendants(class_name='Button') if c.is_visible() and c.is_enabled()
                           and c.window_text().replace('&', '').strip() in ('OK', '확인')]
                if len(buttons) != 1:
                    raise AssertionError('Expected one owned PDF viewer-error confirmation')
                dialog.set_focus(); buttons[0].click_input(); dialog.wait_not('visible', timeout=20)
                return {'saved': True, 'viewerOpened': False, 'viewerError': detail}
            return False
        return until(completed, timeout=60, pump=lambda n: self.page.wait_for_timeout(n*1000))

    def wait_open_failure(self, *, purpose='drop', locale_code=None):
        """Observe one closed file-error purpose, preserving the existing owned input."""
        if self.mode != 'native':
            raise ValueError('Native file-drop failure observation requires native UI')
        if type(purpose) is not str or purpose not in ('open', 'drop'):
            raise ValueError('Unknown native file-error purpose')
        if locale_code is not None and (type(locale_code) is not int or locale_code not in (1, 2)):
            raise ValueError('Unknown pre-input native file-error locale')
        if purpose == 'open' and locale_code is None:
            raise ValueError('Native open-error needs its pre-input locale context')
        from pywinauto import Desktop
        modal_attempted = modal_dismissed = False
        def failed():
            nonlocal modal_attempted, modal_dismissed
            if modal_attempted and not modal_dismissed:
                return False  # Keep the original failed attempt as until's last error.
            dialogs = [w for w in Desktop(backend='win32').windows(process=self.proc.pid, class_name='#32770') if w.is_visible()]
            if dialogs:
                if purpose != 'open':
                    raise RuntimeError('Unexpected native modal in the source no-alert drop path')
                from native_controls import dismiss_error_dialog
                if modal_attempted:
                    raise RuntimeError('Repeated native error modal after its original confirmation')
                modal_attempted = True
                message = dismiss_error_dialog(self.proc.pid, locale_code=locale_code, purpose=purpose)
                self.dialogs.append({'type': 'native-error', 'message': message})
                modal_dismissed = True
            code = locale_code if locale_code is not None else native_locale_code(self.page)
            if code == 0 or purpose == 'open' and not modal_dismissed:
                return False
            prefix = native_public_text_for_locale(code, 'openFailurePrefix' if purpose == 'open' else 'dropFailurePrefix')
            status = self.page.locator('#sb-message').inner_text()
            return status if status.startswith(prefix) else False
        return until(failed, timeout=30, pump=lambda n: self.page.wait_for_timeout(n*1000))

    def explorer_drop(self, path: Path):
        """소유 Explorer window의 실제 항목을 물리적으로 제품 HWND에 끌어놓는다."""
        if self.mode != 'native' or os.name != 'nt' or not path.is_file():
            raise ValueError('Explorer drag/drop needs an actual owned Windows file')
        from pywinauto import Desktop, mouse
        from print_focus import WindowsFocusProbe, _bind_native_print_processes
        path = canonical_local_path(path)
        owned_folder = canonical_local_path(path.parent)
        diagnostic = {'stage': 'explorer-folder', 'actualPhysicalDrag': False}
        shell_script = '''$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$shell = New-Object -ComObject Shell.Application
$rows = @($shell.Windows() | ForEach-Object {
  try { [pscustomobject]@{ hwnd=[long]$_.HWND; path=$_.Document.Folder.Self.Path;
    selected=@($_.Document.SelectedItems() | ForEach-Object { $_.Path }) } } catch {}
})
ConvertTo-Json -InputObject $rows -Depth 4 -Compress'''
        def shell_windows():
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', shell_script],
                                    capture_output=True, text=True, encoding='utf-8-sig', timeout=15)
            if result.returncode:
                raise AssertionError('Cannot observe actual Explorer folder ownership')
            rows = json.loads(result.stdout or '[]')
            return rows if isinstance(rows, list) else [rows]
        def owned_folder_row(row):
            if not isinstance(row, dict) or type(row.get('hwnd')) is not int or row['hwnd'] <= 0:
                return False
            try:
                return canonical_local_path(row.get('path')) == owned_folder
            except (ValueError, OSError):
                return False
        before = {row['hwnd'] for row in shell_windows() if isinstance(row, dict) and type(row.get('hwnd')) is int}
        # A fresh owned folder prevents accidental selection of a preexisting window.
        if any(owned_folder_row(row) for row in shell_windows()):
            raise AssertionError('Owned DnD fixture folder is already open in Explorer')
        subprocess.Popen(['explorer.exe', '/n,', str(path.parent)])
        owned = None
        explorer_pid = explorer_record = explorer_window = None
        probe = WindowsFocusProbe()
        try:
            def observed():
                rows = [row for row in shell_windows() if row['hwnd'] not in before
                        and owned_folder_row(row)]
                if len(rows) > 1:
                    raise AssertionError('Ambiguous owned Explorer window')
                return rows[0] if rows else False
            owned = until(observed)
            explorer = Desktop(backend='uia').window(handle=owned['hwnd']).wrapper_object()
            explorer_native = Desktop(backend='win32').window(handle=owned['hwnd']).wrapper_object()
            if explorer.handle != owned['hwnd'] or explorer_native.handle != owned['hwnd']:
                raise AssertionError('Owned Explorer HWND changed before binding')
            actual = probe.process.inspect(explorer.process_id())
            if Path(actual['imagePath']).name.lower() != 'explorer.exe':
                raise AssertionError('DnD folder is not an actual Explorer process')
            architecture = self.native_architecture['architecture']
            explorer_proof = verify_process(explorer.process_id(), Path(actual['imagePath']), architecture)
            probe.architecture = architecture
            explorer_record = probe.bind_process(explorer.process_id(), explorer_proof)
            explorer_pid = explorer.process_id()
            explorer_window = explorer_window_binding(probe, owned['hwnd'], explorer_pid, explorer_record,
                                                      diagnostic=diagnostic)
            runtime = json.loads((self.folder/'runtime.json').read_text())
            app_windows = [w for w in Desktop(backend='win32').windows(process=self.proc.pid)
                           if w.is_visible() and w.class_name() in ('Tauri Window', 'Chrome_WidgetWin_1')]
            if len(app_windows) != 1:
                raise AssertionError('DnD target must be one owned native editor window')
            app = app_windows[0]
            processes, bind = _bind_native_print_processes(probe, self.proc.pid, self.proc.pid, runtime, int(self.proc._handle))
            app.set_focus()
            box = self.page.locator('#editor-area').bounding_box()
            ratio = self.page.evaluate('window.devicePixelRatio')
            if not box or not isinstance(ratio, (int, float)) or ratio <= 0:
                raise AssertionError('No observed production editor drop bounds')
            origin = app.client_to_screen((0, 0))
            target = (round(origin[0]+(box['x']+box['width']*.5)*ratio),
                      round(origin[1]+(box['y']+box['height']*.55)*ratio))
            # Move only the newly owned window away from the target point.
            explorer_native.move_window(x=0, y=0, width=max(350, target[0]-40), height=max(300, target[1]-40))
            explorer_native.set_focus()
            from uia_snapshot import snapshot_descendants
            items = [item for item in snapshot_descendants(explorer, control_type='ListItem') if item.is_visible()
                     and item.window_text() in (path.name, path.stem)]
            if len(items) != 1:
                raise AssertionError('Owned Explorer file is not exactly one visible native item')
            item = items[0]
            selection = physical_explorer_selection(probe, owned['hwnd'], explorer.process_id(), explorer_record,
                item, lambda point: mouse.click(coords=point), viewport=explorer_native,
                window_expected=explorer_window, diagnostic=diagnostic)
            # Selection is asynchronous shell state: observe it without another
            # physical click, retargeting the HWND, or substituting UIA Select.
            selected = until(lambda: require_explorer_selection(observed(), path, owned['hwnd'], diagnostic=diagnostic),
                             pump=lambda n: self.page.wait_for_timeout(n*1000))
            start = tuple(selection['point'])
            source_window = probe.window(probe.hit(start))
            target_window = probe.window(probe.hit(target))
            bind(target_window['pid'])
            if source_window['root'] != explorer.handle or source_window['pid'] != explorer.process_id() or target_window['root'] != app.handle:
                raise AssertionError('Real DnD input points do not hit owned Explorer/editor HWNDs')
            probe.verify_process(explorer.process_id(), explorer_record)
            for pid, record in processes.items():
                probe.verify_process(pid, record)
            explorer_item_binding(probe, owned['hwnd'], explorer.process_id(), explorer_record,
                                  item, viewport=explorer_native, expected=selection, diagnostic=diagnostic)
            require_explorer_selection(observed(), path, owned['hwnd'], diagnostic=diagnostic)
            if probe.foreground() != explorer.handle or probe.window(probe.hit(start)) != source_window or probe.window(probe.hit(target)) != target_window:
                raise AssertionError('Owned drag/drop bindings changed before actual input')
            diagnostic['dragInputAttempted'] = True
            mouse.press(coords=start)
            try:
                for index in range(1, 21):
                    mouse.move(coords=(round(start[0]+(target[0]-start[0])*index/20),
                                       round(start[1]+(target[1]-start[1])*index/20)))
            finally:
                mouse.release(coords=target)
            diagnostic['actualPhysicalDrag'] = True
            record = {'explorerHwnd': explorer.handle, 'explorerPid': explorer.process_id(),
                      'folder': str(path.parent.resolve()), 'selectedPath': str(path.resolve()),
                      'rawSelectedPath': selected['selected'][0], 'selectionBinding': selection,
                      'appHwnd': app.handle, 'appPid': self.proc.pid, 'editorBounds': box,
                      'devicePixelRatio': ratio, 'sourcePoint': start, 'dropPoint': target,
                      'actualPhysicalDrag': True}
            (self.folder/f'explorer-drop-{path.stem}.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
            return record
        except Exception:
            # Save bounded ownership/point/readback facts before cleanup. Do not
            # record another window's private paths or replace the original error.
            if owned:
                readback = {}
                try:
                    require_explorer_selection(observed(), path, owned['hwnd'], diagnostic=readback)
                except Exception:
                    pass
                for key in ('selectedCount', 'selected', 'folderMatched'):
                    if key in readback: diagnostic[key] = readback[key]
            self._record_explorer_failure(diagnostic)
            raise
        finally:
            try:
                if owned:
                    rows = [row for row in shell_windows() if row['hwnd'] == owned['hwnd']
                            and owned_folder_row(row)]
                    if len(rows) != 1:
                        raise AssertionError('Owned Explorer path/window changed before cleanup')
                    if explorer_window is None:
                        raise AssertionError('Explorer cleanup has no verified original window binding')
                    explorer_window_binding(probe, owned['hwnd'], explorer_pid, explorer_record,
                                            expected=explorer_window, diagnostic=diagnostic)
                    # Close this window only; Explorer may share a system process.
                    Desktop(backend='win32').window(handle=owned['hwnd']).close()
            except Exception:
                diagnostic['cleanupRejected'] = True
                self._record_explorer_failure(diagnostic)
                raise
            finally:
                probe.close()

    def _record_explorer_failure(self, diagnostic):
        try:
            data = json.dumps(diagnostic, ensure_ascii=True, separators=(',', ':')).encode('ascii')
            if len(data) > 16*1024:
                diagnostic = dict(diagnostic)
                diagnostic['selected'] = [
                    {key: value for key, value in row.items() if key != 'raw'}
                    for row in diagnostic.get('selected', [])[:4]]
                diagnostic['rawOwnedPathsOmittedForSize'] = True
                data = json.dumps(diagnostic, ensure_ascii=True, separators=(',', ':')).encode('ascii')
            if len(data) <= 16*1024:
                (self.folder/'native-explorer-ownership.json').write_bytes(data)
        except Exception:
            pass

    def acknowledge_native_information(self, message, *, operation=None, locale_code=None):
        """Physically acknowledge an exact informational dialog of this native PID."""
        if self.mode != 'native' or os.name != 'nt':
            raise ValueError('Actual Windows information dialog is required')
        information_options = {'operation': operation}
        if operation == 'file:open-recent-empty':
            # Bind locale before triggering a native/JS alert; no DOM RPC while it is open.
            native_public_text_for_locale(locale_code, 'noRecentAlert')
            information_options['locale_code'] = locale_code
        elif locale_code is not None:
            raise ValueError('Unknown locale context for native information operation')
        from pywinauto import Desktop, mouse
        from print_focus import WindowsFocusProbe, _bind_native_print_processes
        probe = WindowsFocusProbe()
        try:
            runtime = json.loads((self.folder/'runtime.json').read_text())
            records, _ = _bind_native_print_processes(probe, self.proc.pid, self.proc.pid,
                                                       runtime, int(self.proc._handle))
            spec = Desktop(backend='win32').window(class_name='#32770', process=self.proc.pid)
            spec.wait('visible', timeout=20)
            dialog = spec.wrapper_object(); hwnd = dialog.handle
            accessible = Desktop(backend='uia').window(handle=hwnd).wrapper_object()
            dialog.set_focus()
            record = acknowledge_information_dialog(probe, dialog, accessible, self.proc.pid,
                records[self.proc.pid], message, lambda point: mouse.click(coords=point), **information_options)
            def closed():
                probe.verify_process(self.proc.pid, records[self.proc.pid])
                if not probe.user.IsWindow(hwnd): return True
                current = probe.window(hwnd)
                if any(current[key] != record['window'][key] for key in ('hwnd', 'root', 'pid', 'tid', 'cls', 'owners')):
                    raise RuntimeError('Native information HWND identity changed before closure')
                return not current['visible']
            until(closed, timeout=20)
            record['actualPhysicalConfirmation'] = True
            record['sameOwnedDialogClosed'] = True
            index = getattr(self, '_native_information_index', 0)+1
            self._native_information_index = index
            (self.folder/f'native-information-{index}.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
            return record
        except Exception as error:
            self._record_information_button_failure(error)
            raise
        finally:
            probe.close()

    def _record_information_button_failure(self, error):
        """Persist the first closed numeric inventory; never dialog/exception text."""
        try:
            from native_controls import information_button_failure
            value=information_button_failure(error)
            if value is None:return
            data=json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('ascii')
            if len(data)>32*1024:return
            target=self.folder/'native-information-buttons-failure.json'
            for part in (target,*target.parents):
                if part.is_symlink() or getattr(part,'is_junction',lambda:False)():return
                if part.exists() and getattr(part.stat(),'st_file_attributes',0)&0x400:return
            with target.open('xb') as stream:stream.write(data)
        except Exception:pass  # Keep the primary failure, including a failed write.

    def native_dialog(self, target: Path|None, *, cancel=False, owner_scope=None, pdf_export=False):
        from pywinauto import Desktop
        from pywinauto.controls.hwndwrapper import InvalidWindowHandle
        if pdf_export and (owner_scope is not None or target is None):
            raise ValueError('PDF export requires its own filename dialog')
        # UIA can omit these shell dialogs on hosted desktops. Pin the exact HWND:
        # an invalid-file open can replace the file picker immediately with another
        # #32770 error dialog, and a dynamic WindowSpecification would mistake that
        # replacement for the original picker still being visible.
        spec=Desktop(backend='win32').window(class_name='#32770',process=self.proc.pid)
        spec.wait('visible',timeout=20)
        dialog=spec.wrapper_object();hwnd=dialog.handle
        if dialog.process_id()!=self.proc.pid or dialog.class_name()!='#32770':
            raise AssertionError('Native dialog ownership changed before binding')
        if owner_scope is not None:
            owner_scope.bind_dialog(dialog)
        if target is not None:
            # Visibility can precede shell control creation; keep this exact HWND.
            try:
                user32=ctypes.windll.user32
                def identity():
                    pid=ctypes.c_uint32();name=ctypes.create_unicode_buffer(256)
                    thread=user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
                    if (dialog.handle!=hwnd or not user32.IsWindow(hwnd)
                            or not user32.IsWindowVisible(hwnd) or not user32.IsWindowEnabled(hwnd)
                            or not thread or pid.value!=self.proc.pid
                            or not user32.GetClassNameW(hwnd,name,len(name)) or name.value!='#32770'):
                        raise RuntimeError('Native filename dialog ownership changed')
                    if owner_scope is not None:
                        owner_scope.bind_dialog(dialog)
                    return thread
                bound_thread=identity()
                def filename_ready():
                    if identity()!=bound_thread:
                        raise RuntimeError('Native filename dialog thread changed')
                    try:
                        controls=dialog.descendants()
                    except InvalidWindowHandle as exc:
                        # pywinauto 0.6.9 stores this HWND only in its fixed message.
                        match=re.fullmatch(r'Handle ([1-9][0-9]*) is not a vaild window handle',str(exc))
                        if (not match or int(match[1])==hwnd or user32.IsWindow(int(match[1]))):
                            raise
                        try:
                            unchanged=identity()==bound_thread
                        except RuntimeError:
                            raise exc
                        if not unchanged:
                            raise
                        return False
                    if identity()!=bound_thread:
                        raise RuntimeError('Native filename dialog thread changed')
                    selected=filename_control(controls)
                    if identity()!=bound_thread:
                        raise RuntimeError('Native filename dialog thread changed')
                    return selected
                # BEGIN OWNED_SAVE_EDIT_READINESS
                # Visible shell children can precede the dialog's first layout.
                # Wait only while this same foreground dialog covers its own Edit.
                scoped_save=owner_scope is not None and owner_scope.picker_purpose=='save'
                if pdf_export:
                    # PDF uses the session picker without a document Save As scope.
                    from print_focus import WindowsFocusProbe
                    pdf_probe=WindowsFocusProbe()
                pinned=None
                exposed=None
                def ready_for_input():
                    nonlocal pinned, exposed
                    if not (scoped_save or pdf_export):return filename_ready()
                    if scoped_save and owner_scope.picker_purpose!='save':
                        raise RuntimeError('Bound filename purpose changed')
                    from native_document_policy import require_filename_control
                    try:
                        edit=filename_ready()
                    except (AssertionError,OSError,ValueError) as error:
                        if pinned is None:raise
                        raise RuntimeError('Bound filename selection changed') from error
                    if not edit:
                        if pinned is not None:raise RuntimeError('Bound filename selection disappeared')
                        return False
                    try:
                        if pdf_export:
                            probe=pdf_probe
                            row=probe.window(hwnd)
                            if (row['pid']!=self.proc.pid or row['tid']!=bound_thread
                                    or row['cls']!='#32770' or row['root']!=hwnd):
                                raise RuntimeError('PDF filename dialog identity changed')
                        else:
                            probe=owner_scope.owner.probe
                            row=owner_scope.bind_dialog(dialog)
                        child=probe.window(edit.handle)
                        parent=edit.parent().handle
                        combo=probe.window(parent)
                        require_filename_control(child,combo,row)
                        if (child['hwnd']!=edit.handle or combo['hwnd']!=parent
                                or probe.parent(edit.handle)!=parent or row['hwnd']!=hwnd):
                            raise RuntimeError('Bound filename route differs')
                        current=(row,child,combo)
                        if pinned is not None and current!=pinned:
                            raise RuntimeError('Bound filename route changed')
                        pinned=current
                        rect=edit.rectangle()
                        client=dialog.client_rect()
                        left,top=dialog.client_to_screen((client.left,client.top))
                        right,bottom=dialog.client_to_screen((client.right,client.bottom))
                        # Use the same visible intersection as both final reads.
                        bounds=(rect.left,rect.top,rect.right,rect.bottom,left,top,right,bottom)
                        if any(type(n)is not int or not -2**31<=n<2**31 for n in bounds):
                            raise RuntimeError('Invalid bound filename coordinates')
                        x0,y0=max(rect.left,left),max(rect.top,top)
                        x1,y1=min(rect.right,right),min(rect.bottom,bottom)
                        if x1<=x0 or y1<=y0:raise RuntimeError('Bound filename control is not visible')
                        point=((x0+x1)//2,(y0+y1)//2)
                        hit=probe.window(probe.hit(point))
                        if identity()!=bound_thread or probe.foreground()!=hwnd:
                            raise RuntimeError('Bound filename dialog lost ownership or foreground')
                        # A just-created Edit can still disappear during layout.
                        # Require consecutive exposed samples in this same poll
                        # loop before the independent pre-write checks.
                        previous,exposed=exposed,None
                        if hit==row:return False
                        if hit!=child:
                            if scoped_save:self._record_picker_hit_failure(hit,combo,cancel)
                            raise RuntimeError('Unexpected window covers the filename control')
                        exposed=bounds
                        if previous!=exposed:return False
                        return edit
                    except (AssertionError,OSError,ValueError) as error:
                        # until retries those exceptions for initial enumeration only.
                        raise RuntimeError('Bound filename readiness failed') from error
                control=until(ready_for_input,timeout=20)
                # END OWNED_SAVE_EDIT_READINESS
            except Exception:
                self._record_picker_readiness_failure(dialog,hwnd)
                raise
            if owner_scope is not None:
                owner_scope.set_filename(dialog,control,str(target))
            else:
                control.set_edit_text(str(target))
            if identity()!=bound_thread or control.window_text()!=str(target):
                raise AssertionError('Native filename changed before the requested dialog action')
        buttons=[item for item in dialog.descendants(class_name='Button')
                 if item.control_id()==(2 if cancel or target is None else 1)
                 and item.is_visible() and item.is_enabled()]
        if len(buttons)!=1:
            raise AssertionError(f'Expected one native dialog action; found {len(buttons)}')
        if owner_scope is not None:
            owner_scope.click_dialog_button(dialog,buttons[0],expected_control_id=(2 if cancel or target is None else 1))
        else:
            dialog.set_focus();buttons[0].click_input()
        try:
            until(lambda: not ctypes.windll.user32.IsWindow(hwnd)
                  or not ctypes.windll.user32.IsWindowVisible(hwnd),timeout=20)
        except Exception:
            self._record_picker_closure_failure(dialog, hwnd, buttons[0],
                                                 bound_thread if target is not None else None)
            raise
        if owner_scope is not None:
            owner_scope.finish_dialog(hwnd)

    def _record_picker_hit_failure(self, hit, combo, cancel):
        """Classify only the failed sample against its already validated Edit parent."""
        try:
            if type(cancel) is not bool:return
            matched=(type(hit) is dict and type(combo) is dict and hit==combo
                     and all(type(hit[k]) is type(v) for k,v in combo.items())
                     and all(type(h) is int for h in hit['owners']))
            value=dict(schemaVersion=1,diagnosticOnly=1,sourceQualified=0,acceptanceEligible=0,
                       scopedSave=1,cancelRequested=int(cancel),hitRoleCode=int(matched))
            data=json.dumps(value,separators=(',',':')).encode('ascii')
            if len(data)>256:return
            target=self.folder/'native-picker-hit.numeric.json'
            for part in (target,*target.parents):
                if part.is_symlink() or getattr(part,'is_junction',lambda:False)():return
                if part.exists() and getattr(part.stat(),'st_file_attributes',0)&0x400:return
            with target.open('xb') as stream:stream.write(data)
        except Exception:pass  # Preserve the original readiness failure.

    def _record_picker_closure_failure(self, dialog, hwnd, button, expected_thread):
        """Observe a failed exact-HWND closure; never retry input or read filenames."""
        probe = None
        try:
            from print_focus import WindowsFocusProbe
            probe = WindowsFocusProbe()
            value = {'stage': 'native-picker-closure-failure', 'expectedHwnd': hwnd,
                     'expectedPid': self.proc.pid, 'expectedThread': expected_thread,
                     'buttonClickReturned': True, 'foreground': probe.foreground(),
                     'dialogWindow': probe.window(hwnd), 'wrapperHwnd': dialog.handle,
                     'buttonHwnd': button.handle, 'buttonId': button.control_id()}
            rect = button.rectangle()
            bounds = [rect.left, rect.top, rect.right, rect.bottom]
            if (all(type(part) is int for part in bounds)
                    and rect.right > rect.left and rect.bottom > rect.top):
                point = ((rect.left+rect.right)//2, (rect.top+rect.bottom)//2)
                value['buttonBoundsObservedAfterFailure'] = bounds
                value['buttonCenterObservedAfterFailure'] = list(point)
                value['hitAtObservedButtonCenter'] = probe.window(probe.hit(point))
            value['buttonWindow'] = probe.window(button.handle)
            data = json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')
            if len(data) <= 16*1024:
                (self.folder/'native-picker-closure.json').write_bytes(data)
        except Exception:
            # Diagnostics cannot replace the original closure failure.
            pass
        finally:
            if probe is not None:
                try: probe.close()
                except Exception: pass

    def _record_picker_readiness_failure(self, dialog, hwnd):
        """Failure-only control metadata; never read filename or descendant text."""
        try:
            if (dialog.handle!=hwnd or dialog.process_id()!=self.proc.pid
                    or dialog.class_name()!='#32770'):
                return
            title=dialog.window_text()
            value={'hwnd':hwnd,'pid':self.proc.pid,'class':'#32770','title':title[:256],
                   'descendants':[],'titleTruncated':len(title)>256,'descendantsTruncated':False,
                   'classNamesTruncated':False,'sizeTruncated':False,'collectionFailed':False}
            try:
                controls=dialog.descendants()
                value['descendantsTruncated']=len(controls)>64
            except Exception:
                controls=[]
                value['collectionFailed']=True
            for control in controls[:64]:
                try:
                    name=control.class_name();parent=control.parent().class_name()
                    record={'class':name[:64],'parentClass':parent[:64],
                            'controlId':int(control.control_id()),'visible':bool(control.is_visible()),
                            'enabled':bool(control.is_enabled())}
                    value['classNamesTruncated'] |= len(name)>64 or len(parent)>64
                except Exception:
                    value['collectionFailed']=True
                    continue
                value['descendants'].append(record)
                if len(json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('ascii'))>16*1024:
                    value['descendants'].pop()
                    value['descendantsTruncated']=True
                    value['sizeTruncated']=True
                    break
            data=json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('ascii')
            if len(data)<=16*1024:
                (self.folder/'native-picker-readiness.json').write_bytes(data)
        except Exception:
            # Diagnostic collection or writing must not replace the readiness error.
            pass

    def save(self, source: Path, output: Path, *, save_as=False, cancel=False) -> Path|None:
        command='file:save-as' if save_as else 'file:save'
        if self.mode=='native':
            menu(self.page,command)
            if save_as:
                self.native_dialog(None if cancel else output)
                if cancel:
                    # The native HWND can disappear before the bridge releases its guard.
                    expect(self.page.locator('#sb-message')).to_have_text('다른 이름으로 저장 취소',timeout=30000)
                    return None
            result=output if save_as else source
            wait_native_status(self.page,'saved',timeout=30000)
            self.page.wait_for_function('!document.title.startsWith("• ")',timeout=30000)
            until(lambda: result.is_file())
            return result
        if save_as or cancel: raise ValueError('Browser suite uses existing-document direct downloads; native suite owns Save As dialogs')
        with self.page.expect_download(timeout=30000) as event:
            menu(self.page,command)
        download=event.value
        if not download.suggested_filename.lower().endswith('.hwpx'):
            raise AssertionError(f'Expected genuine HWPX download, got {download.suggested_filename}')
        download.save_as(str(output))
        return output

    def close(self):
        with self.lifecycle.cleanup_scope():
            # Cleanup must also run when startup, evidence capture or process teardown fails.
            self.lifecycle.cleanup()
            try:
                if self.page:
                    self.lifecycle.phase(14)
                    try:self.page.screenshot(path=str(self.folder/'last-screen.png'),timeout=3000)
                    except Exception:pass
                if self.context:
                    self.lifecycle.phase(15)
                    try:self.context.tracing.stop(path=str(self.folder/'trace.zip'))
                    except Exception:pass
                self.lifecycle.phase(16)
                (self.folder/'events.json').write_text(json.dumps({'console':self.messages[-200:],'requests':self.requests[-300:],
                    'dialogs':self.dialogs,'errors':self.errors},ensure_ascii=False,indent=2),encoding='utf-8')
            finally:
                try:
                    if self.browser:
                        self.lifecycle.phase(17)
                        try:self.browser.close()
                        except Exception:pass
                    self.lifecycle.phase(18)
                    if self.proc and self.proc.poll() is None:
                        try:subprocess.run(['taskkill','/PID',str(self.proc.pid),'/T','/F'],capture_output=True,timeout=20)
                        finally:
                            if self.proc.poll() is None:self.proc.kill()
                            self.proc.wait(timeout=10)
                finally:
                    try:
                        if self.log:self.log.close()
                        self.lifecycle.phase(19)
                        try:self.pw.stop()
                        except Exception:pass
                    finally:
                        try:
                            if self.debug_override:self.debug_override.close()
                        finally:
                            try:
                                if self.profile:shutil.rmtree(self.profile,ignore_errors=True)
                            finally:self.lifecycle.finish(self.folder/'lifecycle.json')
