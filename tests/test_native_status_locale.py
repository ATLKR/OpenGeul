"""Public native status observations; no browser, app launch or document input."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'e2e'))
import driver

CATALOGUE_SHA = {
    'ko': 'e604175926ca41a61d66d9ffc5d0953fff827e445159dfd0dcfc0daa137000b3',
    'en': '3f98594a777a569e6995581ffdc8963820f5cb2874975050cec6383affa0c0dc',
}
NODE_PROBE = r"""
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
let nodes = [];
const document = {documentElement: null, title: '', querySelectorAll(selector) {
  if (selector !== '#sb-message') throw new Error('Unexpected public selector');
  return nodes;
}};
const context = vm.createContext({document});
const probe = vm.runInContext(input.expression, context);
const results = input.states.map(state => {
  document.documentElement = state.root === false ? null : {lang: state.locale};
  document.title = state.title || '';
  nodes = state.statuses.map(textContent => ({textContent}));
  const value = typeof probe === 'function' ? probe(input.arg) :
    vm.runInContext(input.expression, context);
  if (typeof value !== 'boolean') throw new Error('Status observation must be boolean');
  return value;
});
process.stdout.write(JSON.stringify(results));
"""


def catalogue():
    values = {}
    for locale, expected_hash in CATALOGUE_SHA.items():
        raw = (ROOT / f'tests/fixtures/hop-0.5.6-locale-{locale}.ts').read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise AssertionError('Pinned upstream catalogue changed')
        values[locale] = {}
        for key in ('chooseFile', 'saved', 'exportedPdf'):
            matches = re.findall(r'^\s*"hop\.status\.' + key + r'": ("(?:[^"\\]|\\.)*"),?$',
                                 raw.decode(), re.M)
            if len(matches) != 1:
                raise AssertionError('Pinned catalogue key differs')
            values[locale][key] = json.loads(matches[0])
    return values


def evaluate(expression, states, arg=None):
    node = shutil.which('node')
    if node is None:
        raise AssertionError('Node is required for actual JavaScript predicate tests')
    result = subprocess.run([node, '-e', NODE_PROBE], input=json.dumps({
        'expression': expression, 'states': states, 'arg': arg}), text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
        env={'PATH': '/usr/bin:/bin'})
    if result.returncode != 0:
        raise AssertionError('JavaScript public DOM predicate failed')
    return json.loads(result.stdout)


class Page:
    def __init__(self, locale, status, *, dirty=False):
        self.state = {'locale': locale, 'statuses': [status], 'title': '• synthetic' if dirty else 'synthetic'}
        self.waits = []
        self.handles = []

    def wait_for_function(self, expression, *, arg=None, timeout=None):
        self.waits.append((expression, arg, timeout))
        if evaluate(expression, [self.state], arg) != [True]:
            raise AssertionError('Synthetic public DOM condition is not satisfied')
        handle = Handle()
        self.handles.append(handle)
        return handle

    def locator(self, selector):
        if selector != '#sb-message':
            raise AssertionError('Unexpected public selector')
        return SimpleNamespace(selector=selector)


class Handle:
    def __init__(self): self.disposed = 0
    def dispose(self): self.disposed += 1
    def json_value(self): raise AssertionError('No status value RPC is permitted')


class NativeStatusLocaleTests(unittest.TestCase):
    def helper(self):
        function = getattr(driver, 'wait_native_status', None)
        self.assertTrue(callable(function), 'Missing public native status observer')
        return function

    def predicate(self):
        page = SimpleNamespace(wait_for_function=lambda expression, **kwargs:
                               (calls.append((expression, kwargs)), Handle())[1])
        calls = []
        self.helper()(page, 'saved', timeout=30000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], {'arg': 'saved', 'timeout': 30000})
        return calls[0][0]

    def test_success_disposes_the_exact_wait_handle_without_reading_its_value(self):
        handle = Handle()
        page = SimpleNamespace(wait_for_function=lambda *args, **kwargs: handle)
        self.helper()(page, 'saved', timeout=30000)
        self.assertEqual(handle.disposed, 1)

    def test_wait_failure_preserves_the_original_error_without_handle_cleanup(self):
        original = RuntimeError('Synthetic original wait failure')
        def wait(*args, **kwargs): raise original
        with self.assertRaises(RuntimeError) as captured:
            self.helper()(SimpleNamespace(wait_for_function=wait), 'saved', timeout=30000)
        self.assertIs(captured.exception, original)

    def test_real_js_accepts_only_each_exact_pinned_locale_and_status(self):
        predicate = self.predicate()
        for key in ('chooseFile', 'saved', 'exportedPdf'):
            for locale, messages in catalogue().items():
                text = messages[key]
                states = [{'locale': locale, 'statuses': [text]}]
                states += [{'locale': locale, 'statuses': [wrong]} for wrong in
                           ('prefix ' + text, text + ' suffix', text + ' ', ' ' + text, text + '\t',
                            catalogue()['en' if locale == 'ko' else 'ko'][key], '', None)]
                states += [{'locale': wrong, 'statuses': [text]} for wrong in
                           ('', 'EN', 'KO', 'en-US', 'ko-KR', ' en', 'ko ', '__proto__', None)]
                states += [{'locale': locale, 'statuses': []},
                           {'locale': locale, 'statuses': [text, text]},
                           {'locale': locale, 'statuses': [text], 'root': False}]
                self.assertEqual(evaluate(predicate, states, key), [True] + [False] * (len(states) - 1))

    def test_same_js_predicate_reobserves_locale_and_status_during_startup_transition(self):
        messages = catalogue()
        states = [{'locale': '', 'statuses': [messages['en']['chooseFile']]},
                  {'locale': 'ko', 'statuses': [messages['en']['chooseFile']]},
                  {'locale': 'en', 'statuses': [messages['en']['chooseFile']]},
                  {'locale': 'en', 'statuses': [messages['ko']['chooseFile']]},
                  {'locale': 'ko', 'statuses': [messages['ko']['chooseFile']]}]
        self.assertEqual(evaluate(self.predicate(), states, 'chooseFile'), [False, False, True, False, True])

    def test_unknown_status_keys_are_rejected_before_any_page_observation(self):
        page = SimpleNamespace(wait_for_function=lambda *args, **kwargs: self.fail('Unexpected page observation'))
        for key in ('unknown', '__proto__', None, True):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.helper()(page, key, timeout=30000)
        self.assertEqual(evaluate(self.predicate(), [{'locale': 'en', 'statuses': ['Saved']}], 'unknown'), [False])

    def test_real_native_save_and_save_as_keep_dirty_and_actual_file_checks(self):
        for locale in ('ko', 'en'):
            for save_as in (False, True):
                with self.subTest(locale=locale, save_as=save_as), tempfile.TemporaryDirectory() as folder:
                    source, output = Path(folder) / 'source.hwpx', Path(folder) / 'output.hwpx'
                    target = output if save_as else source
                    target.touch()
                    session = driver.Session.__new__(driver.Session)
                    session.mode = 'native'; session.page = Page(locale, catalogue()[locale]['saved'])
                    dialogs = []; session.native_dialog = dialogs.append
                    with patch.object(driver, 'menu') as menu, patch.object(driver, 'expect',
                            side_effect=AssertionError('Native success must use the public locale observer')), \
                            patch.object(driver, 'until', wraps=driver.until) as until:
                        self.assertEqual(session.save(source, output, save_as=save_as), target)
                    menu.assert_called_once_with(session.page, 'file:save-as' if save_as else 'file:save')
                    self.assertEqual(dialogs, [output] if save_as else [])
                    self.assertEqual([(arg, timeout) for _, arg, timeout in session.page.waits],
                                     [('saved', 30000), (None, 30000)])
                    self.assertEqual(session.page.waits[1][0], '!document.title.startsWith("• ")')
                    self.assertEqual([handle.disposed for handle in session.page.handles], [1, 0])
                    until.assert_called_once()

    def test_real_native_pdf_completion_accepts_the_pinned_effective_locale(self):
        for locale, text in (('en', 'PDF exported'), ('ko', 'PDF 내보내기 완료')):
            with self.subTest(locale=locale):
                page = Page(locale, text)
                page.evaluate = lambda expression, arg: evaluate(expression, [page.state], arg)[0]
                page.locator = lambda selector: SimpleNamespace(inner_text=lambda: text)
                session = driver.Session.__new__(driver.Session)
                session.mode = 'native'; session.page = page; session.dialogs = []
                session.proc = SimpleNamespace(pid=11)
                actions = []; session.native_dialog = lambda target, **kwargs: actions.append((target, kwargs))
                def observe(check, *, timeout, pump):
                    self.assertEqual(timeout, 60)
                    value = check()
                    self.assertEqual(value, {'saved': True, 'viewerOpened': True})
                    return value
                desktop = SimpleNamespace(windows=lambda **kwargs: [])
                with patch.object(driver, 'menu') as menu, patch.object(driver, 'until', side_effect=observe), \
                        patch.dict(sys.modules, {'pywinauto': SimpleNamespace(Desktop=lambda **kwargs: desktop)}):
                    self.assertEqual(session.export_pdf(Path('synthetic.pdf')), {'saved': True, 'viewerOpened': True})
                menu.assert_called_once_with(page, 'file:export-pdf')
                self.assertEqual(actions, [(Path('synthetic.pdf'), {'cancel': False, 'pdf_export': True})])

    def test_dirty_title_still_fails_before_file_validation(self):
        session = driver.Session.__new__(driver.Session)
        session.mode = 'native'; session.page = Page('en', catalogue()['en']['saved'], dirty=True)
        with patch.object(driver, 'menu'), patch.object(driver, 'until') as until, \
                patch.object(driver, 'expect', side_effect=AssertionError('Old language assumption')):
            with self.assertRaisesRegex(AssertionError, 'Synthetic public DOM condition'):
                session.save(Path('synthetic-source.hwpx'), Path('synthetic-output.hwpx'))
        until.assert_not_called()

    def test_missing_file_still_fails_the_original_until_predicate(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'missing.hwpx'
            session = driver.Session.__new__(driver.Session)
            session.mode = 'native'; session.page = Page('en', catalogue()['en']['saved'])
            # Node's timed subprocess wait can also call time.sleep on POSIX.
            # Only the driver's file poll should see the synthetic clock.
            shared_time = driver.time
            with patch.object(driver, 'menu'), patch.object(driver, 'expect',
                    side_effect=AssertionError('Old language assumption')), \
                    patch.object(driver, 'time', spec_set=['monotonic', 'sleep']) as clock:
                self.assertIsNot(driver.time, shared_time)
                clock.monotonic.side_effect = (0., 0., 26.)
                with self.assertRaisesRegex(AssertionError, 'Condition timed out after 25s'):
                    session.save(source, source)
            self.assertFalse(source.is_file())
            clock.sleep.assert_called_once_with(.1)

    def test_cancel_keeps_the_exact_original_korean_status_and_skips_success_checks(self):
        session = driver.Session.__new__(driver.Session)
        session.mode = 'native'; session.page = Page('en', '다른 이름으로 저장 취소')
        dialogs = []; session.native_dialog = dialogs.append
        with patch.object(driver, 'menu'), patch.object(driver, 'expect') as expect, \
                patch.object(driver, 'wait_native_status', create=True) as status, \
                patch.object(driver, 'until') as until:
            self.assertIsNone(session.save(Path('source.hwpx'), Path('output.hwpx'), save_as=True, cancel=True))
        expect.return_value.to_have_text.assert_called_once_with('다른 이름으로 저장 취소', timeout=30000)
        status.assert_not_called(); until.assert_not_called()
        self.assertEqual(dialogs, [None]); self.assertEqual(session.page.waits, [])

    def test_real_browser_save_keeps_download_and_native_only_operation_guards(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'output.hwpx'
            downloads = []
            download = SimpleNamespace(suggested_filename='synthetic.hwpx',
                                       save_as=lambda name: downloads.append(name))
            class DownloadEvent:
                value = download
                def __enter__(self): return self
                def __exit__(self, *args): return False
            timeouts = []
            page = SimpleNamespace(expect_download=lambda *, timeout: (timeouts.append(timeout) or DownloadEvent()))
            session = driver.Session.__new__(driver.Session)
            session.mode = 'browser'; session.page = page
            with patch.object(driver, 'menu') as menu, \
                    patch.object(driver, 'wait_native_status', create=True) as status:
                self.assertEqual(session.save(Path('source.hwpx'), output), output)
                for options in ({'save_as': True}, {'cancel': True}):
                    with self.assertRaises(ValueError):
                        session.save(Path('source.hwpx'), output, **options)
            menu.assert_called_once_with(page, 'file:save')
            status.assert_not_called()
            self.assertEqual(timeouts, [30000]); self.assertEqual(downloads, [str(output)])

    def test_native_new_document_uses_choose_file_observer_but_browser_keeps_korean_path(self):
        tree = ast.parse((ROOT / 'e2e/driver.py').read_text())
        session = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Session')
        init = next(node for node in session.body if isinstance(node, ast.FunctionDef) and node.name == '__init__')
        branch = next(node for node in ast.walk(init) if isinstance(node, ast.If)
                      and ast.unparse(node.test) == 'fixture is None')
        code = compile(ast.fix_missing_locations(ast.Module(body=[branch], type_ignores=[])), '<real-init-branch>', 'exec')
        for mode in ('native', 'browser'):
            page = Page('en', catalogue()['en']['chooseFile'])
            owner = SimpleNamespace(page=page)
            with patch.object(driver, 'expect') as expect, patch.object(driver, 'menu') as menu:
                exec(code, dict(self=owner, fixture=None, mode=mode, expect=expect, menu=menu,
                               wait_native_status=self.helper()))
            menu.assert_called_once_with(page, 'file:new-doc')
            if mode == 'native':
                self.assertEqual([(arg, timeout) for _, arg, timeout in page.waits], [('chooseFile', 60000)])
                expect.assert_not_called()
            else:
                expect.return_value.to_contain_text.assert_called_once_with('HWP 파일을 선택', timeout=60000)
                self.assertEqual(page.waits, [])

    def test_known_native_save_callers_use_the_same_observer_and_original_dirty_file_guards(self):
        for filename, methods in (
                ('native_document_windows.py', ('save_existing', 'save_first')),
                ('native_clipboard_cases.py', ('_clipboard_save_as',)),
                ('native_ime_cases.py', ('_ime_save_as',))):
            tree = ast.parse((ROOT / 'e2e' / filename).read_text())
            for method in methods:
                node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == method)
                calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
                status = [n for n in calls if isinstance(n.func, ast.Name) and n.func.id == 'wait_native_status']
                self.assertEqual(len(status), 1)
                self.assertEqual(ast.literal_eval(status[0].args[1]), 'saved')
                self.assertEqual([(k.arg, ast.literal_eval(k.value)) for k in status[0].keywords], [('timeout', 30000)])
                dirty = [n for n in calls if isinstance(n.func, ast.Attribute) and n.func.attr == 'wait_for_function']
                self.assertEqual(len(dirty), 1)
                self.assertEqual(ast.literal_eval(dirty[0].args[0]), '!document.title.startsWith("• ")')
                self.assertEqual([(k.arg, ast.literal_eval(k.value)) for k in dirty[0].keywords], [('timeout', 30000)])
                files = [n for n in calls if isinstance(n.func, ast.Name) and n.func.id == 'until'
                         and isinstance(n.args[0], ast.Attribute) and n.args[0].attr == 'is_file']
                self.assertEqual(len(files), 1)
                self.assertLess(status[0].lineno, dirty[0].lineno)
                self.assertLess(dirty[0].lineno, files[0].lineno)

    def test_shared_toolbar_reload_selects_native_observer_only_for_native_mode(self):
        tree = ast.parse((ROOT / 'e2e/test_hop_followups.py').read_text())
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name == 'test_toolbar_label_preference_persists_without_changing_document')
        branch = next((n for n in ast.walk(method) if isinstance(n, ast.If)
                       and ast.unparse(n.test) == "MODE == 'native'"), None)
        self.assertIsNotNone(branch, 'Shared reload needs an explicit native-only status path')
        code = compile(ast.fix_missing_locations(ast.Module(body=[branch], type_ignores=[])), '<real-reload-branch>', 'exec')
        for mode in ('native', 'browser'):
            page = Page('en', catalogue()['en']['chooseFile'])
            with patch.object(driver, 'expect') as expect:
                exec(code, dict(self=SimpleNamespace(page=page), MODE=mode, expect=expect,
                               wait_native_status=self.helper()))
            if mode == 'native':
                self.assertEqual([(arg, timeout) for _, arg, timeout in page.waits], [('chooseFile', 60000)])
                expect.assert_not_called()
            else:
                expect.return_value.to_contain_text.assert_called_once_with('HWP 파일을 선택', timeout=60000)
                self.assertEqual(page.waits, [])

    def test_runtime_locale_code_keeps_the_single_navigator_rpc_and_original_fields(self):
        tree = ast.parse((ROOT / 'e2e/driver.py').read_text())
        session = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Session')
        init = next(n for n in session.body if isinstance(n, ast.FunctionDef) and n.name == '__init__')
        runtime = next(n.value for n in ast.walk(init) if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'runtime' for t in n.targets))
        expression = dict(zip((ast.literal_eval(k) for k in runtime.keys), runtime.values))['navigator']
        self.assertEqual(ast.unparse(expression.func), 'self.page.evaluate')
        self.assertEqual(len(expression.args), 1); self.assertEqual(expression.keywords, [])
        self.assertEqual(sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                             and n.func.attr == 'evaluate' for n in ast.walk(init)), 1)
        probe = r"""
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const values = input.states.map(state => {
  const navigator = Object.freeze({platform: 'SYNTHETIC_PLATFORM', userAgent: 'SYNTHETIC_USER_AGENT'});
  const document = Object.freeze({documentElement: state.root === false ? null : Object.freeze({lang: state.locale})});
  return vm.runInNewContext(input.expression, {document, navigator});
});
process.stdout.write(JSON.stringify(values));
"""
        states = [{'locale': key} for key in ('ko', 'en', 'en-US', 'KO', '', ' ko', '__proto__', None)]
        states.append({'root': False})
        result = subprocess.run([shutil.which('node'), '-e', probe], input=json.dumps({
            'expression': ast.literal_eval(expression.args[0]), 'states': states}), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, env={'PATH': '/usr/bin:/bin'})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), [dict(platform='SYNTHETIC_PLATFORM',
                         userAgent='SYNTHETIC_USER_AGENT', uiLocaleCode=code) for code in (1, 2, 0, 0, 0, 0, 0, 0, 0)])


class ReviewedNativeStatusInverseTests(unittest.TestCase):
    PREIMAGES = {
        'driver.py': '7d68ae42b9cbb53a5377ef79e506bba5f884239e9f83072508b269047c5e2b8b',
        'native_document_windows.py': 'fd07ea26972f2ed5bd2135ba3d261b8a648d057915e6d9320c376aed66bc567c',
        'native_clipboard_cases.py': 'd70fc6ef8f4392f981486c3e9ceb497ed2244f90ce1f777f29187aba5b0254dd',
    }

    def contracts(self):
        import test_clipboard_callback_observation as contracts
        self.assertTrue(callable(getattr(contracts, 'without_reviewed_status_locale', None)))
        return contracts

    def test_exact_current_sources_restore_only_the_fixed_b695_preimages(self):
        contracts = self.contracts()
        for name, expected in self.PREIMAGES.items():
            raw = contracts.without_reviewed_native_pdf_status(name, contracts.without_reviewed_new_document_locale(name, contracts.without_reviewed_error_recent_locale(name, contracts.without_reviewed_filename_point_foreground(name, (ROOT / 'e2e' / name).read_bytes()))))
            restored = contracts.without_reviewed_status_locale(name, raw)
            self.assertEqual(hashlib.sha256(restored).hexdigest(), expected)
            self.assertEqual(contracts.current_reviewed_source(name), restored)
            self.assertNotEqual(raw, restored)

    def test_missing_duplicate_drift_and_other_save_guard_changes_are_rejected(self):
        contracts = self.contracts()
        for name in self.PREIMAGES:
            raw = contracts.without_reviewed_native_pdf_status(name, contracts.without_reviewed_new_document_locale(name, contracts.without_reviewed_error_recent_locale(name, contracts.without_reviewed_filename_point_foreground(name, (ROOT / 'e2e' / name).read_bytes()))))
            before = contracts.without_reviewed_status_locale(name, raw)
            after_hunk = ''.join(contracts.NATIVE_STATUS_LOCALE_INVERSE[name]['hunks'][0]['afterLines']).encode()
            changed_guard = raw.replace(b'startsWith', b'endsWith', 1)
            self.assertNotEqual(changed_guard, raw)
            for changed in (before, raw + after_hunk, raw + b'\n# synthetic drift\n', changed_guard):
                with self.subTest(file=name), self.assertRaises(ValueError):
                    contracts.without_reviewed_status_locale(name, changed)

    def test_forged_postimage_pin_still_requires_literal_hunks_and_original_preimage(self):
        contracts = self.contracts()
        raw = contracts.without_reviewed_native_pdf_status('driver.py', contracts.without_reviewed_new_document_locale('driver.py', contracts.without_reviewed_error_recent_locale('driver.py', (ROOT / 'e2e/driver.py').read_bytes())))
        rows = copy.deepcopy(contracts.NATIVE_STATUS_LOCALE_INVERSE)
        rows['driver.py']['hunks'][0]['afterLines'][0] += '# synthetic hunk drift'
        with patch.object(contracts, 'NATIVE_STATUS_LOCALE_INVERSE', rows):
            with self.assertRaisesRegex(ValueError, 'Reviewed native status hunk differs'):
                contracts.without_reviewed_status_locale('driver.py', raw)
        changed = raw.replace(b'self._clipboard_callback_sink=None', b'self._clipboard_callback_sink=False', 1)
        self.assertNotEqual(changed, raw)
        rows = copy.deepcopy(contracts.NATIVE_STATUS_LOCALE_INVERSE)
        rows['driver.py'].update(afterBytes=len(changed), afterSha256=hashlib.sha256(changed).hexdigest())
        with patch.object(contracts, 'NATIVE_STATUS_LOCALE_INVERSE', rows):
            with self.assertRaisesRegex(ValueError, 'Reviewed native status original bytes differ'):
                contracts.without_reviewed_status_locale('driver.py', changed)

    def test_original_cdp_mutator_runs_after_locale_normalization_without_the_new_front_gate(self):
        contracts = self.contracts()
        raw = contracts.current_reviewed_source('driver.py')
        changed = raw.replace(b'connect_over_cdp(endpoint,no_defaults=True)',
                              b'connect_over_cdp(endpoint,no_defaults=False)', 1)
        self.assertNotEqual(changed, raw)
        with patch.object(contracts, 'without_reviewed_status_locale',
                          side_effect=AssertionError('Original mutations must bypass the new current-source gate')):
            with self.assertRaisesRegex(ValueError, 'Unreviewed native CDP context'):
                contracts.without_reviewed_native_cdp_defaults('driver.py', changed)

class ReviewedNativePdfStatusInverseTests(unittest.TestCase):
    def helper(self):
        import test_clipboard_callback_observation as contracts
        helper = getattr(contracts, 'without_reviewed_native_pdf_status', None)
        self.assertTrue(callable(helper), 'Missing exact native PDF status inverse')
        return contracts, helper

    def test_exact_pdf_status_hunks_restore_the_fixed_565_driver(self):
        contracts, helper = self.helper()
        raw = contracts.without_reviewed_new_document_locale('driver.py', contracts.without_reviewed_error_recent_locale('driver.py', (ROOT / 'e2e/driver.py').read_bytes()))
        prior = helper('driver.py', raw)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
                         'a3beb5200f74beddc48f67406637ce4f0782c0c9f62227207ced9ba8d07c4666')
        self.assertNotEqual(raw, prior)
        self.assertEqual(helper('driver.py', prior), prior)
        self.assertEqual(contracts.current_reviewed_source('driver.py'),
                         contracts.without_reviewed_status_locale('driver.py', prior))

    def test_pdf_status_missing_duplicate_drift_and_other_guard_changes_are_rejected(self):
        contracts, helper = self.helper()
        raw = contracts.without_reviewed_new_document_locale('driver.py', contracts.without_reviewed_error_recent_locale('driver.py', (ROOT / 'e2e/driver.py').read_bytes()))
        for changed in (raw.replace(b"exportedPdf: 'PDF exported'", b"exportedPdf: 'Exporting PDF...'", 1),
                        raw + b'\n', raw + b"# exportedPdf\n",
                        raw.replace(b'startsWith', b'endsWith', 1)):
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                helper('driver.py', changed)

    def test_forged_pdf_postimage_pin_still_requires_literal_hunks_and_original_sha(self):
        contracts, helper = self.helper()
        raw = contracts.without_reviewed_new_document_locale('driver.py', contracts.without_reviewed_error_recent_locale('driver.py', (ROOT / 'e2e/driver.py').read_bytes()))
        row = copy.deepcopy(contracts.NATIVE_PDF_STATUS_INVERSE)
        row['hunks'][0]['afterLines'][0] += '# synthetic hunk drift'
        with patch.object(contracts, 'NATIVE_PDF_STATUS_INVERSE', row):
            with self.assertRaisesRegex(ValueError, 'Reviewed native PDF status hunk differs'):
                helper('driver.py', raw)
        duplicated = raw + ''.join(contracts.NATIVE_PDF_STATUS_INVERSE['hunks'][0]['afterLines']).encode()
        row = copy.deepcopy(contracts.NATIVE_PDF_STATUS_INVERSE)
        row.update(afterBytes=len(duplicated), afterSha256=hashlib.sha256(duplicated).hexdigest())
        with patch.object(contracts, 'NATIVE_PDF_STATUS_INVERSE', row):
            with self.assertRaisesRegex(ValueError, 'Reviewed native PDF status hunk differs'):
                helper('driver.py', duplicated)
        changed = raw.replace(b'startsWith', b'endsWith', 1)
        row = copy.deepcopy(contracts.NATIVE_PDF_STATUS_INVERSE)
        row.update(afterBytes=len(changed), afterSha256=hashlib.sha256(changed).hexdigest())
        with patch.object(contracts, 'NATIVE_PDF_STATUS_INVERSE', row):
            with self.assertRaisesRegex(ValueError, 'Reviewed native PDF status original bytes differ'):
                helper('driver.py', changed)


class NativeNewDocumentLocaleTests(unittest.TestCase):
    def test_fixed_public_text_uses_only_exact_locale_and_closed_keys(self):
        helper = getattr(driver, 'native_public_text', None)
        self.assertTrue(callable(helper), 'Missing closed public native text observer')
        expected = {'newDocumentName': ('새 문서.hwp', 'New Document.hwp'),
                    'textboxKeepRatio': ('비율 유지', 'Keep ratio'),
                    'about': ('제품 정보', 'About'), 'replaceAll': ('모두 바꾸기', 'Replace All')}
        for key, pair in expected.items():
            for code, text in enumerate(pair, 1):
                page = SimpleNamespace(evaluate=lambda expression: code)
                self.assertEqual(helper(page, key), text)
        for code in (0, True, 'en', None, 3):
            with self.subTest(code=code), self.assertRaises(ValueError):
                helper(SimpleNamespace(evaluate=lambda expression: code), 'newDocumentName')
        page = SimpleNamespace(evaluate=lambda expression: self.fail('Unknown key must not observe the page'))
        with self.assertRaises(ValueError): helper(page, '__proto__')

    def test_explicit_new_document_uses_public_source_name_without_aliasing_open_files(self):
        helper = getattr(driver, 'wait_native_loaded', None)
        self.assertTrue(callable(helper), 'Missing explicit native loaded observer')
        for locale, text in (('ko', '새 문서.hwp — 1페이지'), ('en', 'New Document.hwp — Pages: 1')):
            page = Page(locale, text)
            helper(page, None, new_document=True, timeout=60000)
            self.assertEqual(page.waits[0][1], {'name': None, 'newDocument': True})
            self.assertEqual(page.waits[0][2], 60000)
            self.assertEqual(page.handles[0].disposed, 1)
            with self.assertRaises(AssertionError): helper(Page(locale, text), 'other.hwpx', timeout=60000)
        for locale, text in (('en', '새 문서.hwp — 1페이지'), ('ko', 'New Document.hwp — Pages: 1'),
                             ('en-US', 'New Document.hwp — Pages: 1'), ('', 'New Document.hwp — Pages: 1'),
                             ('en', 'error New Document.hwp'), ('en', 'New Document.hwp — Pages: 0')):
            with self.subTest(locale=locale), self.assertRaises(AssertionError):
                helper(Page(locale, text), None, new_document=True, timeout=60000)
        page = SimpleNamespace(wait_for_function=lambda *a, **k: self.fail('Invalid contract must not observe'))
        for name, new in ((None, False), ('새 문서.hwp', True), ('', False), ('a.hwpx', 1)):
            with self.subTest(new=new), self.assertRaises(ValueError):
                helper(page, name, new_document=new, timeout=60000)

    def test_new_document_wait_keeps_duplicate_missing_and_explicit_file_guards(self):
        helper = driver.wait_native_loaded
        for statuses in ([], ['New Document.hwp — Pages: 1'] * 2):
            page = Page('en', ''); page.state['statuses'] = statuses
            with self.assertRaises(AssertionError): helper(page, None, new_document=True, timeout=60000)
        with self.assertRaises(AssertionError):
            helper(Page('en', 'New Document.hwp — Pages: 1'), '새 문서.hwp', timeout=60000)
        page = Page('ko', 'New Document.hwp — 1페이지')
        helper(page, 'New Document.hwp', timeout=60000)
        self.assertEqual(page.waits[0][1], {'name': 'New Document.hwp', 'newDocument': False})

    def test_loaded_observers_keep_editor_readiness_after_the_original_sixty_second_wait(self):
        from native_document_windows import BoundDocumentWindow
        for bound in (False, True):
            page = Page('en', 'New Document.hwp — Pages: 1'); calls = []
            page.locator = lambda selector: SimpleNamespace(wait_for=lambda **kwargs: calls.append((selector, kwargs)))
            owner = SimpleNamespace(page=page, mode='native')
            expectation = SimpleNamespace(to_have_css=lambda *args, **kwargs: calls.append((args, kwargs)))
            with patch.object(driver, 'expect', return_value=expectation), \
                    patch('playwright.sync_api.expect', return_value=expectation):
                (BoundDocumentWindow.wait_loaded if bound else driver.Session.wait_loaded)(owner, None, new_document=True)
            self.assertEqual(page.waits[0][2], 60000)
            self.assertEqual(calls, [(('pointer-events', 'auto'), {'timeout': 60000}),
                                    ('textarea[aria-label="문서 편집 입력"]', {'state': 'attached'})])

    def test_all_owned_new_document_callers_use_the_explicit_contract(self):
        for filename, count in (('native_document_lifecycle_cases.py', 3), ('native_ime_cases.py', 3)):
            tree = ast.parse((ROOT / 'e2e' / filename).read_text())
            calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                     and isinstance(node.func, ast.Attribute) and node.func.attr == 'wait_loaded']
            self.assertEqual(len(calls), count)
            for call in calls:
                self.assertIsNone(ast.literal_eval(call.args[0]))
                self.assertEqual([(key.arg, ast.literal_eval(key.value)) for key in call.keywords], [('new_document', True)])


class ReviewedNewDocumentLocaleInverseTests(unittest.TestCase):
    PREIMAGES = {'driver.py': 'f0efd9d7986bfaef54ab226be93f0951ee8d7114ae4fc4bbfc7cd28cfeaa89db', 'native_document_windows.py': '0dcd8a04684bb6231d3b4236fd1737a4e9089631e81bcaa13e8a4ac5142a123c', 'advanced_edit_cases.py': '20bf190ac3009372c4f68441fda6b8b2df106358a5b7280170fadcd10f7e8d5c', 'test_editor.py': '50f5ed6aee257c394c96da97de7b4c016c032b4a639f3cee26a6dfac91e25fa8', 'test_supported_features.py': 'db339393d18e610a7a9456d9b76702b6868384f87f1442c1a5e61f9d7cf898ae'}
    def helper(self):
        import test_clipboard_callback_observation as contracts
        helper = getattr(contracts, 'without_reviewed_new_document_locale', None)
        self.assertTrue(callable(helper), 'Missing exact new-document locale inverse')
        return contracts, helper

    def test_exact_current_locale_hunks_restore_only_the_fixed_e65_preimages(self):
        contracts, helper = self.helper()
        for name, expected in self.PREIMAGES.items():
            raw = contracts.without_reviewed_error_recent_locale(name, contracts.without_reviewed_filename_point_foreground(name, (ROOT / 'e2e' / name).read_bytes()))
            prior = helper(name, raw)
            self.assertEqual(hashlib.sha256(prior).hexdigest(), expected)
            self.assertNotEqual(prior, raw)
            self.assertEqual(helper(name, prior), prior)
            with self.assertRaises(ValueError): helper(name, raw + b'\n')

    def test_postimage_forgery_cannot_bypass_literal_hunk_or_other_original_guards(self):
        contracts, helper = self.helper()
        raw = contracts.without_reviewed_error_recent_locale('driver.py', (ROOT / 'e2e/driver.py').read_bytes())
        rows = copy.deepcopy(contracts.NATIVE_NEW_DOCUMENT_LOCALE_INVERSE)
        rows['driver.py']['hunks'][0]['afterLines'][0] += '# synthetic hunk drift'
        with patch.object(contracts, 'NATIVE_NEW_DOCUMENT_LOCALE_INVERSE', rows):
            with self.assertRaisesRegex(ValueError, 'Reviewed new-document locale hunk differs'):
                helper('driver.py', raw)
        changed = raw.replace(b'startsWith', b'endsWith', 1)
        rows = copy.deepcopy(contracts.NATIVE_NEW_DOCUMENT_LOCALE_INVERSE)
        rows['driver.py'].update(afterBytes=len(changed), afterSha256=hashlib.sha256(changed).hexdigest())
        with patch.object(contracts, 'NATIVE_NEW_DOCUMENT_LOCALE_INVERSE', rows):
            with self.assertRaisesRegex(ValueError, 'Reviewed new-document locale original bytes differ'):
                helper('driver.py', changed)


class NativeFailureLocaleTests(unittest.TestCase):
    def observe(self, text, *, code=2, purpose='drop', modal=False):
        from types import ModuleType
        session = driver.Session.__new__(driver.Session)
        session.mode='native';session.proc=SimpleNamespace(pid=202);session.dialogs=[]
        reads=[]
        session.page=SimpleNamespace(evaluate=lambda expression:(reads.append('locale') or code),
            locator=lambda selector:SimpleNamespace(inner_text=lambda:text), wait_for_timeout=lambda milliseconds:None)
        desktop=SimpleNamespace(windows=lambda **kwargs: [SimpleNamespace(is_visible=lambda:True)] if modal else [])
        module=ModuleType('pywinauto');module.Desktop=lambda **kwargs:desktop
        def once(check, *, timeout, pump):
            self.assertEqual(timeout,30);return check()
        with patch.dict(sys.modules,{'pywinauto':module}), patch.object(driver,'until',side_effect=once), \
                patch('native_controls.dismiss_error_dialog', return_value='source-known synthetic modal') as dismiss:
            value=session.wait_open_failure(purpose=purpose, **({'locale_code':code} if purpose=='open' else {}))
        return value,reads,dismiss

    def test_source_defined_open_and_drop_status_prefixes_accept_both_locales(self):
        for code, opening, dropping in ((1,'파일 열기 실패: ','파일 로드 실패: '),
                                       (2,'Open file failed: ','Failed to load the file: ')):
            for purpose,prefix in (('open',opening),('drop',dropping)):
                with self.subTest(code=code,purpose=purpose):
                    text=prefix+'synthetic'
                    value,reads,dismiss=self.observe(text,code=code,purpose=purpose,modal=purpose=='open')
                    self.assertEqual(value,text)
                    if purpose=='open':
                        dismiss.assert_called_once_with(202,locale_code=code,purpose='open');self.assertEqual(reads,[])
                    else:dismiss.assert_not_called()
        for code,text in ((2,'파일 로드 실패: synthetic'),(1,'Failed to load the file: synthetic'),
                          (2,'prefix Failed to load the file: synthetic'),(2,'Failed to load the file')):
            self.assertFalse(self.observe(text,code=code)[0])

    def test_drop_never_dismisses_an_unexpected_modal_or_unknown_language(self):
        with self.assertRaises(RuntimeError):self.observe('Failed to load the file: synthetic',modal=True)
        self.assertFalse(self.observe('Failed to load the file: synthetic',code=0)[0])
        self.assertFalse(self.observe('Open file failed: synthetic',purpose='open',modal=False)[0])
        with self.assertRaises(ValueError):self.observe('synthetic',purpose='unknown')
        with self.assertRaises(ValueError):self.observe('synthetic',purpose='open',code=0)

    def test_repeated_matching_modal_during_status_wait_never_sends_a_second_confirmation(self):
        from types import ModuleType
        session=driver.Session.__new__(driver.Session)
        session.mode='native';session.proc=SimpleNamespace(pid=202);session.dialogs=[]
        session.page=SimpleNamespace(locator=lambda selector:SimpleNamespace(inner_text=lambda:'Loading file...'),
            evaluate=lambda expression:self.fail('No DOM RPC during open-error modal'), wait_for_timeout=lambda milliseconds:None)
        module=ModuleType('pywinauto');module.Desktop=lambda **kwargs:SimpleNamespace(
            windows=lambda **kwargs:[SimpleNamespace(is_visible=lambda:True)])
        def two_polls(check, *, timeout, pump):
            self.assertEqual(timeout,30);self.assertFalse(check());return check()
        caught=None
        with patch.dict(sys.modules,{'pywinauto':module}),patch.object(driver,'until',side_effect=two_polls), \
                patch('native_controls.dismiss_error_dialog',return_value='source-known synthetic modal') as dismiss:
            try:session.wait_open_failure(purpose='open',locale_code=2)
            except RuntimeError as error:caught=error
        self.assertEqual(dismiss.call_count,1)
        self.assertIsNotNone(caught)

    def test_failed_confirmation_attempt_is_not_repeated_or_replaced(self):
        from types import ModuleType
        session=driver.Session.__new__(driver.Session)
        session.mode='native';session.proc=SimpleNamespace(pid=202);session.dialogs=[]
        session.page=SimpleNamespace(wait_for_timeout=lambda milliseconds:None)
        module=ModuleType('pywinauto');module.Desktop=lambda **kwargs:SimpleNamespace(
            windows=lambda **kwargs:[SimpleNamespace(is_visible=lambda:True)])
        original=AssertionError('Synthetic original confirmation failure');observed=[]
        def two_polls(check, *, timeout, pump):
            try:check()
            except AssertionError as error:observed.append(error)
            return check()
        with patch.dict(sys.modules,{'pywinauto':module}),patch.object(driver,'until',side_effect=two_polls), \
                patch('native_controls.dismiss_error_dialog',side_effect=original) as dismiss:
            self.assertFalse(session.wait_open_failure(purpose='open',locale_code=2))
        self.assertEqual(dismiss.call_count,1);self.assertEqual(len(observed),1)
        self.assertIs(observed[0],original)

    def test_real_until_cannot_heal_an_unexpected_or_repeated_native_modal(self):
        from types import ModuleType
        for purpose in ('open','drop'):
            with self.subTest(purpose=purpose):
                session=driver.Session.__new__(driver.Session)
                session.mode='native';session.proc=SimpleNamespace(pid=202);session.dialogs=[]
                statuses=iter(['Loading file...','Open file failed: synthetic'] if purpose=='open' else ['Failed to load the file: synthetic'])
                session.page=SimpleNamespace(evaluate=lambda expression:2,wait_for_timeout=lambda milliseconds:None,
                    locator=lambda selector:SimpleNamespace(inner_text=lambda:next(statuses)))
                modal=[SimpleNamespace(is_visible=lambda:True)]
                windows=SimpleNamespace(windows=__import__('unittest.mock',fromlist=['Mock']).Mock(
                    side_effect=[modal,modal,[]] if purpose=='open' else [modal,[]]))
                module=ModuleType('pywinauto');module.Desktop=lambda **kwargs:windows
                with patch.dict(sys.modules,{'pywinauto':module}),patch.object(driver.time,'monotonic',side_effect=range(10)), \
                        patch('native_controls.dismiss_error_dialog',return_value='source-known synthetic modal') as dismiss:
                    with self.assertRaises(RuntimeError):
                        session.wait_open_failure(purpose=purpose,**({'locale_code':2} if purpose=='open' else {}))
                self.assertEqual(dismiss.call_count,1 if purpose=='open' else 0)
                self.assertEqual(windows.windows.call_count,2 if purpose=='open' else 1)


class NativeFailureCatalogueTests(unittest.TestCase):
    def test_all_error_and_recent_keys_match_the_fixed_public_hop_catalogue(self):
        helper=driver.native_public_text_for_locale
        for code,locale in ((1,'ko'),(2,'en')):
            raw=(ROOT/f'tests/fixtures/hop-0.5.6-locale-{locale}.ts').read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(),CATALOGUE_SHA[locale])
            def text(key):
                found=re.findall(r'^\s*"'+re.escape(key)+r'": ("(?:[^"\\]|\\.)*"),?$',raw.decode(),re.M)
                self.assertEqual(len(found),1);return json.loads(found[0])
            action=text('hop.action.openFile')
            expected={'openFailurePrefix':text('hop.status.actionFailed').replace('{action}',action).split('{message}')[0],
                'openErrorAlertPrefix':text('hop.status.actionFailedAlert').replace('{action}',action).split('{message}')[0],
                'dropFailurePrefix':text('hop.status.fileLoadFailed').split('{error}')[0],
                'noRecent':text('hop.status.noRecent'),'noRecentAlert':text('hop.status.noRecentAlert'),
                'cancel':text('hop.common.cancel')}
            for key,value in expected.items():self.assertEqual(helper(code,key),value)
        for code in (0,True,None,'en',3):
            with self.subTest(code=code),self.assertRaises(ValueError):helper(code,'noRecent')
        with self.assertRaises(ValueError):helper(2,'unknown')

class ReviewedNativeErrorRecentInverseTests(unittest.TestCase):
    PREIMAGES = {'driver.py': 'a3fb7ef0e93252625a5e8000c9545f10e826d22855f2c468d43d9ad62bdc071f', 'native_controls.py': '61c484a862b80c13bfbbf6b830c8b812c51914e464ac3c879d49580cb739466a', 'test_editor.py': '962bf44fd48d2ce47a2807ae45f8ad3607c7b2c2a898f1b714902275552d8783', 'test_supported_features.py': 'f3772e1946df6a78c1882ad7548cdede012b0757297fc484bd9173a59b6d7ef8'}
    def test_current_hunks_restore_only_the_fixed_core_preimages(self):
        import test_clipboard_callback_observation as contracts
        for name,expected in self.PREIMAGES.items():
            raw=(ROOT/'e2e'/name).read_bytes()
            before=contracts.without_reviewed_error_recent_locale(name,raw)
            self.assertEqual(hashlib.sha256(before).hexdigest(),expected)
            self.assertNotEqual(before,raw)
            self.assertEqual(contracts.without_reviewed_error_recent_locale(name,before),before)
            for damaged in (raw+b'\n', raw+''.join(contracts.NATIVE_ERROR_RECENT_LOCALE_INVERSE[name]['hunks'][0]['afterLines']).encode()):
                with self.assertRaises(ValueError):contracts.without_reviewed_error_recent_locale(name,damaged)

    def test_save_edit_readiness_restores_only_original_filename_wait(self):
        import test_clipboard_callback_observation as contracts
        raw=(ROOT/'e2e/driver.py').read_bytes()
        old=contracts.without_owned_save_edit_readiness(raw)
        self.assertEqual(hashlib.sha256(old).hexdigest(),'0eb111e342b5093ea5354d104d8ceab6cd04720106f8ba79933fde3b8ce720e4')
        for variant in (old,raw.replace(b'pdf_export=True',b'pdf_export=False',1),
                        raw.replace(b"row['tid']!=bound_thread",b"False",1),
                        raw.replace(b'if hit!=child:',b'if False:',1),
                        raw.replace(b'if scoped_save:self._record_picker_hit_failure',b'if True:self._record_picker_hit_failure',1),
                        raw.replace(b'hitRoleCode=int(matched)',b'hitRoleCode=int(True)',1),
                        raw.replace(b'native-picker-hit.numeric.json',b'native-picker-hit.numeric.JSON',1),
                        raw.replace(b'ready_for_input,timeout=20',b'ready_for_input,timeout=21',1),
                        raw.replace(b'if hit==row:return False',b'if hit==row:return edit',1),raw+b'\n'):
            with self.assertRaises(ValueError):contracts.without_owned_save_edit_readiness(variant)

    def test_forged_postimage_still_cannot_change_literal_hunks_or_original_guards(self):
        import test_clipboard_callback_observation as contracts
        raw=contracts.without_owned_save_edit_readiness((ROOT/'e2e/driver.py').read_bytes())
        rows=copy.deepcopy(contracts.NATIVE_ERROR_RECENT_LOCALE_INVERSE)
        rows['driver.py']['hunks'][0]['afterLines'][0]+='# synthetic hunk drift'
        with patch.object(contracts,'NATIVE_ERROR_RECENT_LOCALE_INVERSE',rows):
            with self.assertRaisesRegex(ValueError,'Reviewed native error/recent locale hunk differs'):
                contracts.without_reviewed_error_recent_locale('driver.py',raw)
        changed=raw.replace(b'startsWith',b'endsWith',1)
        rows=copy.deepcopy(contracts.NATIVE_ERROR_RECENT_LOCALE_INVERSE)
        rows['driver.py'].update(afterBytes=len(changed),afterSha256=hashlib.sha256(changed).hexdigest())
        with patch.object(contracts,'NATIVE_ERROR_RECENT_LOCALE_INVERSE',rows):
            with self.assertRaisesRegex(ValueError,'Reviewed native error/recent locale original bytes differ'):
                contracts.without_reviewed_error_recent_locale('driver.py',changed)


if __name__ == '__main__':
    unittest.main()
