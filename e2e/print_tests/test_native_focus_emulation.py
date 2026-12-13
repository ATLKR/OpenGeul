"""Synthetic page/CDP boundaries; no browser, Windows input or environment reads."""
import ast
import contextlib
import io
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

E2E = Path(__file__).resolve().parents[1]


class Poison(Exception):
    reads = []

    def __str__(self):
        type(self).reads.append('str')
        raise AssertionError()

    def __repr__(self):
        type(self).reads.append('repr')
        raise AssertionError()

    def __getattribute__(self, name):
        if name in ('args', '__dict__'):
            type(self).reads.append(name)
            raise AssertionError()
        return BaseException.__getattribute__(self, name)


class NoEnvironment:
    def __getattribute__(self, name):
        raise AssertionError('Environment access forbidden')


def fixture(*, attach_error=None, send_error=None, detach_error=None, prepare_error=None):
    events = []

    class Page:
        def __init__(self, name): self.name = name
        def set_default_timeout(self, value): pass
        def on(self, *arguments): pass
        def locator(self, selector): return self
        def wait_for(self, **options): pass
        def wait_for_timeout(self, seconds): raise AssertionError('Unexpected event pump')

    first, second = Page('first'), Page('second')

    class Cdp:
        def __init__(self, page): self.page = page
        def send(self, command, parameters):
            events.append(('send', self.page, command, parameters.copy()))
            if send_error is not None: raise send_error
            events.append(('ack', self.page))
            return {}
        def detach(self):
            events.append(('detach', self.page))
            if detach_error is not None: raise detach_error

    class Context:
        def new_cdp_session(self, page):
            events.append(('attach', page))
            if page not in (first, second): raise AssertionError('Unexpected target')
            if attach_error is not None: raise attach_error
            return Cdp(page)
        def expect_page(self, *, timeout):
            if timeout != 30000: raise AssertionError('Changed page budget')
            return contextlib.nullcontext(types.SimpleNamespace(value=second))

    class Window:
        def __init__(self, owner, key, page, row):
            self.owner, self.key, self.page, self.row = owner, key, page, row
        def prepare(self):
            events.append(('prepare', self.page))
            if prepare_error is not None: raise prepare_error
        def menu(self, command): events.append(('menu', command))

    def choose(before, rows, pid):
        if pid != 123: raise AssertionError('Changed process binding')
        return 2 if before else 1

    tree = ast.parse((E2E/'native_document_windows.py').read_bytes())
    owned = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'OwnedDocumentWindows')
    owned.body = [node for node in owned.body if isinstance(node, ast.FunctionDef) and node.name in ('_bind', 'first', 'new')]
    namespace = {'BoundDocumentWindow': Window, 'choose_editor_hwnd': choose}
    exec(compile(ast.Module(body=[owned], type_ignores=[]), '<synthetic-owned-bind>', 'exec'), namespace)
    owner = namespace['OwnedDocumentWindows']()
    owner.pages, owner.windows = {}, {}
    owner.session = types.SimpleNamespace(context=Context(), page=first, proc=types.SimpleNamespace(pid=123),
        messages=[], errors=[], requests=[])
    owner.runtime = {'nativeArchitecture': {'architecture': 'x64'}}
    owner._unexpected_web_dialog = lambda key: lambda dialog: None
    roots = iter(([{'hwnd': 1}], [{'hwnd': 1}], [{'hwnd': 1}, {'hwnd': 2}]))
    owner._roots = lambda: next(roots)

    driver = types.ModuleType('driver')
    def until(predicate, *, timeout, pump):
        if timeout != 30 or not predicate(): raise AssertionError('Changed native root wait')
    driver.until = until
    playwright = types.ModuleType('playwright.sync_api')
    playwright.expect = lambda locator: types.SimpleNamespace(to_be_visible=lambda **unused: None)
    architecture = types.ModuleType('native_architecture')
    def verify(pid, kind):
        if (pid, kind) != (123, 'x64'): raise AssertionError('Changed WebView identity')
        return {'synthetic': True}
    architecture.verify_webview2 = verify
    modules = {'driver': driver, 'playwright.sync_api': playwright, 'native_architecture': architecture}
    return types.SimpleNamespace(owner=owner, first=first, second=second, events=events, modules=modules)


class NativeFocusEmulationTests(unittest.TestCase):
    def setUp(self): Poison.reads = []

    def call(self, value, action):
        output = io.StringIO()
        with mock.patch.object(os, 'environ', NoEnvironment()), mock.patch.dict(sys.modules, value.modules), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try: result, error = action(), None
            except BaseException as caught: result, error = None, caught
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(Poison.reads, [])
        return result, error

    def test_initial_and_new_page_each_ack_and_detach_before_their_first_prepare(self):
        value = fixture()
        first, error = self.call(value, value.owner.first)
        self.assertIsNone(error)
        second, error = self.call(value, lambda: value.owner.new(first))
        self.assertIsNone(error)
        expected = []
        for page in (value.first, value.second):
            if page is value.second: expected.append(('menu', 'file:new-window'))
            expected.extend((('attach', page), ('send', page, 'Emulation.setFocusEmulationEnabled', {'enabled': False}),
                             ('ack', page), ('detach', page), ('prepare', page)))
        self.assertEqual(value.events, expected)
        self.assertIs(value.owner.pages['A'], value.first)
        self.assertIs(value.owner.pages['B'], value.second)
        self.assertIs(value.owner.windows[2], second)

    def test_duplicate_key_or_hwnd_rejects_before_any_cdp_action(self):
        for existing_key, existing_hwnd in (('A', 99), ('other', 1)):
            with self.subTest(existing_key=existing_key):
                value = fixture()
                value.owner.pages[existing_key] = value.second
                value.owner.windows[existing_hwnd] = object()
                _, error = self.call(value, lambda: value.owner._bind('A', value.first, {'hwnd': 1}))
                self.assertIsInstance(error, AssertionError)
                self.assertEqual(value.events, [])
                self.assertEqual(len(value.owner.pages), 1)

    def test_session_creation_failure_performs_no_input_or_mapping(self):
        primary = Poison('synthetic-private-detail')
        value = fixture(attach_error=primary)
        _, error = self.call(value, lambda: value.owner._bind('A', value.first, {'hwnd': 1}))
        self.assertIs(error, primary)
        self.assertEqual(value.events, [('attach', value.first)])
        self.assertEqual((value.owner.pages, value.owner.windows), ({}, {}))

    def test_send_failure_detaches_once_and_keeps_primary_even_if_detach_fails(self):
        for cleanup in (None, KeyboardInterrupt()):
            with self.subTest(cleanup=cleanup is not None):
                Poison.reads = []
                primary = Poison('synthetic-private-detail')
                value = fixture(send_error=primary, detach_error=cleanup)
                _, error = self.call(value, lambda: value.owner._bind('A', value.first, {'hwnd': 1}))
                self.assertIs(error, primary)
                self.assertEqual(value.events, [('attach', value.first),
                    ('send', value.first, 'Emulation.setFocusEmulationEnabled', {'enabled': False}), ('detach', value.first)])
                self.assertEqual((value.owner.pages, value.owner.windows), ({}, {}))

    def test_detach_failure_after_ack_stops_before_input_and_mapping(self):
        primary = Poison('synthetic-private-detail')
        value = fixture(detach_error=primary)
        _, error = self.call(value, lambda: value.owner._bind('A', value.first, {'hwnd': 1}))
        self.assertIs(error, primary)
        self.assertEqual(value.events, [('attach', value.first),
            ('send', value.first, 'Emulation.setFocusEmulationEnabled', {'enabled': False}),
            ('ack', value.first), ('detach', value.first)])
        self.assertEqual((value.owner.pages, value.owner.windows), ({}, {}))

    def test_existing_prepare_failure_keeps_primary_after_single_cdp_cleanup(self):
        primary = Poison('synthetic-private-detail')
        value = fixture(prepare_error=primary)
        _, error = self.call(value, lambda: value.owner._bind('A', value.first, {'hwnd': 1}))
        self.assertIs(error, primary)
        self.assertEqual([row[0] for row in value.events], ['attach', 'send', 'ack', 'detach', 'prepare'])
        self.assertIs(value.owner.pages['A'], value.first)


if __name__ == '__main__': unittest.main()
