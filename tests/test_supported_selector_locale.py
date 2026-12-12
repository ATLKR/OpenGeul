"""Source-bound selector routing, without launching the editor or proving GUI input.

The two exact public RHWP catalogs use the closed SOURCE schema below. Node runs
the real driver's locale expression; inert public-control boundaries execute only
the three actual selector statements. Whole-file AST preimages keep every other
operation, document oracle and guard unchanged.
"""
import ast
import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'e2e'))
import driver

SOURCE = {
    'schemaVersion': 1,
    'repository': 'https://github.com/edwardkim/rhwp.git',
    'commit': 'c5208776a4d6c53eb228ad240a5253f79934eb19',
    'files': {
        'ko': {'path': 'rhwp-studio/src/i18n/locales/ko.ts', 'bytes': 150014,
               'sha256': 'fd7c86b3daf651abdb76bf45d9b8411e23acd244631c943ad8c143074a81d184',
               'gitBlob': 'a3e7dadfaaec45d47daf55a164a003bfad16918e'},
        'en': {'path': 'rhwp-studio/src/i18n/locales/en.ts', 'bytes': 143992,
               'sha256': '1c76c2f2b4c220616ab56a568245282ab8024561c67724cb624d1582e96fd0bf',
               'gitBlob': '32917e0e10149b6d3d872cab741cb7f04e950903'},
    },
}
KEYS = {
    'textboxKeepRatio': 'dialog.pictureProps.checkboxLabel.label.x2d078e',
    'about': 'command.file.about.label',
    'replaceAll': 'dialog.find.createButton.label.x8e3a35',
}
CASES = {
    'advanced_edit_cases.py': ('test_advanced_textbox_create_edit_history_reopen',
        'textboxKeepRatio', '비율 유지', '42935cae0517b469b97b1f1ac0b3819adae83fabe1b14669db1461bee43ae836'),
    'test_editor.py': ('test_production_startup_has_no_development_bridge',
        'about', '제품 정보', 'ca2e8925e273c2659f3d9c53c8843ca427d7cdb1bdc67c4341272691f9735a90'),
    'test_supported_features.py': ('test_supported_find_replace_and_selected_format',
        'replaceAll', '모두 바꾸기', '34e0bd807e51915287ed0dad9ba28f8b48b335f6940c6199da824ce0a760025b'),
}


def catalogue(locale):
    row = SOURCE['files'][locale]
    raw = (ROOT / f'tests/fixtures/rhwp-0.9.2-locale-{locale}.ts').read_bytes()
    if (len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']
            or hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() != row['gitBlob']):
        raise AssertionError('Pinned public RHWP catalog differs')
    values = {}
    for key in (*KEYS.values(), 'dialog.pictureProps.checkboxLabel.label.x4201be',
                'dialog.find.createButton.label.x51f3cf'):
        matches = re.findall(r'^\s*"' + re.escape(key) + r'": ("(?:[^"\\]|\\.)*"),?$', raw.decode(), re.M)
        if len(matches) != 1:
            raise AssertionError('Pinned public RHWP key differs')
        values[key] = json.loads(matches[0])
    return values


class Page:
    def __init__(self, locale, about='', *, root=True):
        self.locale = locale; self.about = about; self.root = root
        self.observations = 0

    def evaluate(self, expression):
        self.observations += 1
        node = shutil.which('node')
        if node is None:
            raise AssertionError('Node is required for the real locale expression')
        script = """
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const document = Object.freeze({documentElement: input.root ? Object.freeze({lang: input.locale}) : null});
const observation = vm.runInNewContext(input.expression, {document});
const value = typeof observation === 'function' ? observation() : observation;
if (!Number.isInteger(value)) throw new Error('Expected a numeric locale observation');
process.stdout.write(JSON.stringify(value));
"""
        result = subprocess.run([node, '-e', script], input=json.dumps({
            'expression': expression, 'root': self.root, 'locale': self.locale}),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
            env={'PATH': '/usr/bin:/bin'})
        if result.returncode != 0:
            raise AssertionError('Real public locale expression failed')
        return json.loads(result.stdout)

    def locator(self, selector):
        if selector != '[data-cmd="file:about"] .md-label':
            raise AssertionError('About command identity or label scope changed')
        return SimpleNamespace(text=self.about)


class Control:
    def __init__(self, name):
        self.name = name; self.checked = True; self.clicks = 0
    def uncheck(self): self.checked = False
    def click(self): self.clicks += 1


class Scope:
    def __init__(self, kind, controls): self.kind = kind; self.controls = controls
    def one(self, name, exact):
        if exact is not True:
            raise AssertionError('Selector lost exact matching')
        selected = [control for control in self.controls if control.name == name]
        if len(selected) != 1:
            raise AssertionError('Expected exactly the source-defined public control')
        return selected[0]
    def get_by_label(self, name, *, exact):
        if self.kind != 'basic-panel': raise AssertionError('Textbox scope changed')
        return self.one(name, exact)
    def get_by_role(self, role, *, name, exact):
        if self.kind != 'find-dialog' or role != 'button': raise AssertionError('Replace scope changed')
        return self.one(name, exact)


def execute_selector(filename, page, scope=None):
    method_name, key, old, _ = CASES[filename]
    tree = ast.parse((ROOT / 'e2e' / filename).read_text())
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == method_name)
    selector_method = {'textboxKeepRatio': 'get_by_label', 'about': 'to_have_text', 'replaceAll': 'get_by_role'}[key]
    statement = next(n for n in method.body if any(isinstance(c, ast.Call)
        and isinstance(c.func, ast.Attribute) and c.func.attr == selector_method for c in ast.walk(n)))
    body = [statement]
    if key == 'textboxKeepRatio':
        body.append(method.body[method.body.index(statement) + 1])
    def expect(control):
        def to_have_text(wanted):
            if control.text != wanted: raise AssertionError('About label does not match the effective locale')
        return SimpleNamespace(to_have_text=to_have_text)
    namespace = {'self': SimpleNamespace(page=page), 'panel': scope, 'dialog': scope,
                 'expect': expect, 'native_public_text': getattr(driver, 'native_public_text', None)}
    exec(compile(ast.fix_missing_locations(ast.Module(body=body, type_ignores=[])), filename, 'exec'), namespace)


class SupportedSelectorLocaleTests(unittest.TestCase):
    def test_catalog_schema_and_exact_public_sources_match_the_current_lock(self):
        self.assertEqual(set(SOURCE), {'schemaVersion', 'repository', 'commit', 'files'})
        self.assertEqual(SOURCE['schemaVersion'], 1)
        pin = json.loads((ROOT / 'config/upstream.lock.json').read_text())['rhwp']
        self.assertEqual((pin['repository'], pin['commit']), (SOURCE['repository'], SOURCE['commit']))
        for locale in ('ko', 'en'):
            self.assertEqual(set(SOURCE['files'][locale]), {'path', 'bytes', 'sha256', 'gitBlob'})
            catalogue(locale)

    def test_real_three_selector_statements_use_the_exact_source_names_in_both_locales(self):
        for locale in ('ko', 'en'):
            values = catalogue(locale)
            for filename, (_, key, _, _) in CASES.items():
                with self.subTest(locale=locale, key=key):
                    wanted = values[KEYS[key]]
                    page = Page(locale, wanted)
                    target = Control(wanted)
                    wrong = Control(values['dialog.pictureProps.checkboxLabel.label.x4201be'] if key == 'textboxKeepRatio'
                                    else values['dialog.find.createButton.label.x51f3cf'])
                    scope = Scope('basic-panel' if key == 'textboxKeepRatio' else 'find-dialog',
                                  [target, wrong, Control(wanted + ' suffix')])
                    execute_selector(filename, page, scope)
                    self.assertEqual((target.checked, target.clicks),
                                     (False, 0) if key == 'textboxKeepRatio' else (True, int(key == 'replaceAll')))
                    self.assertEqual((wrong.checked, wrong.clicks), (True, 0))

    def test_missing_or_duplicate_exact_control_cannot_select_a_sibling(self):
        for locale in ('ko', 'en'):
            values = catalogue(locale)
            for filename in ('advanced_edit_cases.py', 'test_supported_features.py'):
                key = CASES[filename][1]; wanted = values[KEYS[key]]
                for controls in ([Control(wanted + ' suffix')], [Control(wanted), Control(wanted)]):
                    with self.subTest(locale=locale, key=key, count=len(controls)), self.assertRaises(AssertionError):
                        execute_selector(filename, Page(locale), Scope('basic-panel' if key == 'textboxKeepRatio' else 'find-dialog', controls))
                    self.assertTrue(all(c.checked and c.clicks == 0 for c in controls))

    def test_real_helper_rejects_unknown_locales_and_keys_before_control_input(self):
        helper = getattr(driver, 'native_public_text', None)
        self.assertTrue(callable(helper), 'Missing closed source-bound public text helper')
        for filename, (_, key, _, _) in CASES.items():
            for locale, root in [(value, True) for value in ('', 'EN', 'KO', 'en-US', 'ko-KR', ' en', 'ko ', None, '__proto__')] + [('en', False)]:
                target = Control(CASES[filename][2])
                with self.subTest(key=key, locale=locale, root=root), self.assertRaises(ValueError):
                    execute_selector(filename, Page(locale, target.name, root=root),
                                     Scope('basic-panel' if key == 'textboxKeepRatio' else 'find-dialog', [target]))
                self.assertTrue(target.checked and target.clicks == 0)
        for key in ('unknown', '__proto__', None, True):
            page = Page('en')
            with self.subTest(key=key), self.assertRaises(ValueError): helper(page, key)
            self.assertEqual(page.observations, 0)

    def test_only_the_three_literals_and_driver_imports_change_the_original_ast(self):
        from test_clipboard_callback_observation import without_reviewed_error_recent_locale
        for filename, (_, key, old, expected) in CASES.items():
            tree = ast.parse(without_reviewed_error_recent_locale(filename, (ROOT / 'e2e' / filename).read_bytes()))
            restored = copy.deepcopy(tree)
            calls = [n for n in ast.walk(restored) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name) and n.func.id == 'native_public_text']
            self.assertEqual(len(calls), 1, 'Expected only one source-bound selector change')
            self.assertEqual(ast.unparse(calls[0]), f"native_public_text(self.page, '{key}')")
            class Restore(ast.NodeTransformer):
                def visit_Call(self, node):
                    if isinstance(node.func, ast.Name) and node.func.id == 'native_public_text':
                        return ast.Constant(value=old)
                    return self.generic_visit(node)
                def visit_ImportFrom(self, node):
                    if node.module == 'driver':
                        self_names = [n for n in node.names if n.name == 'native_public_text']
                        if len(self_names) != 1 or self_names[0].asname is not None:
                            raise AssertionError('Expected one unchanged-name driver import')
                        node.names = [n for n in node.names if n.name != 'native_public_text']
                    return node
            restored = Restore().visit(restored)
            self.assertEqual(hashlib.sha256(ast.dump(restored, include_attributes=False).encode()).hexdigest(), expected,
                             'Original scope, physical input, assertions, oracle or guard changed')


if __name__ == '__main__': unittest.main()
