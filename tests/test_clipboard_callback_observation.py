"""Pure reference-forwarding contract; no browser, OS clipboard or product run."""
import ast
import copy
import importlib.util
import json
import hashlib
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'e2e/native_clipboard.py'
SPEC = importlib.util.spec_from_file_location('clipboard_observation_under_test', SOURCE)
API = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(API)

OWNER = {'hwnd': 101, 'pid': 11, 'creation': 1234567, 'session': 1, 'sequence': 3}
PACKET_KEYS = {
    'schemaVersion', 'diagnosticOnly', 'acceptanceEligible', 'qualification',
    'transportCode', 'clipboardOwner', 'installKnown', 'installed',
    'pageIdentityKnown', 'pageIdentityMatched', 'cleanupKnown', 'ownReferenceReleased',
    'callbackWindowMsKnown', 'callbackWindowMs', 'dirtyWaitMsKnown', 'dirtyWaitMs',
    'events', 'consoleTypeCounts', 'pageErrorNameCounts', 'overflow', 'optionalErrors',
    'errorOverflow', 'actualEventTimingKnown', 'handlerSuccessKnown', 'noErrorGuarantee',
}


class ProbeFault(RuntimeError):
    def __str__(self): raise AssertionError()
    def __repr__(self): raise AssertionError()


class OriginalTimeout(TimeoutError):
    def __str__(self): raise AssertionError()
    def __repr__(self): raise AssertionError()


class OriginalCancellation(KeyboardInterrupt):
    def __str__(self): raise AssertionError()
    def __repr__(self): raise AssertionError()


class SecondaryExit(SystemExit):
    def __str__(self): raise AssertionError()
    def __repr__(self): raise AssertionError()


class Clock:
    def __init__(self, values=(1, 2, 5, 7)):
        self.values = iter(values)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        value = next(self.values)
        if isinstance(value, BaseException): raise value
        return value


class Page:
    def __init__(self): self.rpc_reads = 0

    def __getattribute__(self, name):
        if name in ('on', 'remove_listener', 'once', 'evaluate', 'context',
                    'is_closed', 'wait_for_timeout', 'expect_event'):
            object.__setattr__(self, 'rpc_reads', object.__getattribute__(self, 'rpc_reads') + 1)
            raise ProbeFault()
        return object.__getattribute__(self, name)


class PoisonOS:
    def __init__(self): self.environment_reads = 0

    @property
    def environ(self):
        self.environment_reads += 1
        raise ProbeFault()


class Session:
    def __init__(self, page, fault=None, slot=None):
        self.page = page
        self.slot = slot
        self.fault = fault

    @property
    def _clipboard_callback_sink(self):
        if self.fault == 'get': raise ProbeFault()
        return self.slot

    @_clipboard_callback_sink.setter
    def _clipboard_callback_sink(self, value):
        action = 'clear' if value is None else 'bind'
        if self.fault == action + '-before': raise ProbeFault()
        self.slot = value
        if self.fault == action + '-after': raise ProbeFault()


class CancellationSession(Session):
    def __init__(self, page, mode, cancellation):
        super().__init__(page)
        self.cancel_mode, self.cancellation = mode, cancellation

    @Session._clipboard_callback_sink.setter
    def _clipboard_callback_sink(self, value):
        if value is None and self.cancel_mode == 'detach-before': raise self.cancellation
        self.slot = value
        if value is None and self.cancel_mode == 'detach-after': raise self.cancellation


class WaitPage(Page):
    def __init__(self, primary):
        super().__init__()
        self.primary, self.wait_calls = primary, 0

    def wait_for_function(self, predicate, *, timeout):
        if predicate != 'document.title.startsWith("• ")' or timeout != 30000:
            raise AssertionError()
        self.wait_calls += 1
        if self.primary is not None: raise self.primary


class Console:
    def __init__(self, value='warning', fault=False):
        self.value, self.fault, self.reads = value, fault, 0
        self.forbidden_reads = 0

    def forbidden(self):
        self.forbidden_reads += 1
        raise ProbeFault()

    @property
    def type(self):
        self.reads += 1
        if self.fault: raise ProbeFault()
        return self.value

    @property
    def text(self): return self.forbidden()
    @property
    def args(self): return self.forbidden()
    @property
    def location(self): return self.forbidden()
    def __str__(self): return self.forbidden()
    def __repr__(self): return self.forbidden()


class PageError:
    def __init__(self, value='TypeError', fault=False):
        self.value, self.fault, self.reads = value, fault, 0
        self.forbidden_reads = 0

    def forbidden(self):
        self.forbidden_reads += 1
        raise ProbeFault()

    @property
    def name(self):
        self.reads += 1
        if self.fault: raise ProbeFault()
        return self.value

    @property
    def message(self): return self.forbidden()
    @property
    def stack(self): return self.forbidden()
    @property
    def args(self): return self.forbidden()
    def __str__(self): return self.forbidden()
    def __repr__(self): return self.forbidden()


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.observation = getattr(API, 'ClipboardCallbackObservation', None)
        self.console = getattr(API, 'forward_clipboard_console', None)
        self.pageerror = getattr(API, 'forward_clipboard_pageerror', None)
        self.assertTrue(all(callable(item) for item in
            (self.observation, self.console, self.pageerror)), 'Required observation API absent')
        self.page = Page()
        self.session = Session(self.page)
        self.clock = Clock()
        self.written = []

    def make(self, **kwargs):
        kwargs.setdefault('enabled', True)
        return self.observation(self.session, self.page, 2, dict(OWNER),
            kwargs.pop('writer', self.written.append),
            clock=kwargs.pop('clock', self.clock), **kwargs)

    def wait(self, sink):
        sink.begin_wait()
        sink.end_wait()

    def closed_packet(self, value):
        self.assertTrue(type(value) is dict and set(value) == PACKET_KEYS)
        self.assertTrue(type(value['schemaVersion']) is int and value['schemaVersion'] == 1)
        self.assertTrue(value['diagnosticOnly'] is True)
        for key in ('acceptanceEligible', 'qualification', 'actualEventTimingKnown',
                    'handlerSuccessKnown', 'noErrorGuarantee'):
            self.assertTrue(value[key] is False)
        self.assertTrue(type(value['transportCode']) is int and value['transportCode'] in (1, 2))
        owner = value['clipboardOwner']
        self.assertTrue(owner is None or type(owner) is dict and set(owner) == set(OWNER)
            and all(type(v) is int for v in owner.values()))
        for known, duration in (('callbackWindowMsKnown', 'callbackWindowMs'),
                                ('dirtyWaitMsKnown', 'dirtyWaitMs')):
            self.assertTrue(type(value[known]) is bool)
            self.assertTrue(type(value[duration]) is int and value[duration] >= 0
                if value[known] else value[duration] is None)
        self.assertTrue(type(value['events']) is list and len(value['events']) <= 8)
        for row in value['events']:
            self.assertTrue(type(row) is list and len(row) == 3
                and type(row[0]) is int and row[0] in (1, 2)
                and type(row[1]) is int and row[1] >= 0 and type(row[2]) is bool)
        for key, length in (('consoleTypeCounts', 20), ('pageErrorNameCounts', 16)):
            self.assertTrue(type(value[key]) is list and len(value[key]) == length
                and all(type(v) is int and v >= 0 for v in value[key]))
        self.assertTrue(type(value['optionalErrors']) is list and len(value['optionalErrors']) <= 4)
        self.assertTrue(all(type(row) is list and len(row) == 2
            and all(type(v) is int for v in row) for row in value['optionalErrors']))
        self.assertTrue(type(value['overflow']) is bool and type(value['errorOverflow']) is bool)
        self.assertTrue(self.page.rpc_reads == 0)

    def test_cached_properties_and_exact_numeric_packet(self):
        with self.make() as sink:
            self.console(self.session, self.page, Console('warning'))
            self.console(self.session, self.page, Console('error'))
            self.pageerror(self.session, self.page, PageError('TypeError'))
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(row['events'] == [[1, 19, True], [1, 8, True], [2, 2, True]])
        self.assertTrue(row['consoleTypeCounts'][19] == row['consoleTypeCounts'][8] == 1)
        self.assertTrue(row['pageErrorNameCounts'][2] == 1 and row['pageErrorNameCounts'][0] == 0)
        self.assertTrue(row['installKnown'] is True and row['installed'] is True
            and row['pageIdentityKnown'] is True and row['pageIdentityMatched'] is True)
        self.assertTrue(row['cleanupKnown'] is True and row['ownReferenceReleased'] is True)
        self.assertTrue(row['callbackWindowMs'] == 6000 and row['dirtyWaitMs'] == 3000)
        self.assertTrue(self.clock.calls == 4 and self.session.slot is None
            and row['optionalErrors'] == [] and len(self.written) == 1 and sink.write_known is True)

    def test_unknown_values_are_codes_without_raw_strings(self):
        with self.make() as sink:
            self.console(self.session, self.page, Console('not-an-allowed-console-type'))
            self.pageerror(self.session, self.page, PageError('not-an-allowed-error-name'))
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(row['events'] == [[1, 0, False], [2, 0, False]])
        self.assertTrue(row['consoleTypeCounts'][0] == row['pageErrorNameCounts'][0] == 1)

    def test_other_page_and_changed_session_do_not_read_properties(self):
        message, error, other = Console(), PageError(), Page()
        with self.make() as sink:
            self.console(self.session, other, message)
            self.pageerror(self.session, other, error)
            self.session.page = other
            self.console(self.session, self.page, message)
            self.pageerror(self.session, self.page, error)
            self.session.page = self.page
            self.wait(sink)
        self.assertTrue(message.reads == error.reads == 0 and sink.packet()['events'] == [])

    def test_event_cap_preserves_bounded_counts(self):
        ninth, late_error = Console(fault=True), PageError(fault=True)
        with self.make() as sink:
            for _ in range(8): self.console(self.session, self.page, Console('error'))
            self.console(self.session, self.page, ninth)
            self.pageerror(self.session, self.page, late_error)
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(len(row['events']) == 8 and row['overflow'] is True
            and row['consoleTypeCounts'][8] == 8 and sum(row['consoleTypeCounts']) == 8
            and sum(row['pageErrorNameCounts']) == 0 and row['optionalErrors'] == [])
        self.assertTrue(ninth.reads == late_error.reads == 0)

    def test_disabled_is_noop_without_clock_or_writer(self):
        foreign = object(); self.session.slot = foreign
        with self.make(enabled=False) as sink: self.wait(sink)
        self.assertTrue(self.clock.calls == 0 and self.written == [] and self.session.slot is foreign)

    def test_constructor_without_enabled_is_noop_before_during_and_after_context(self):
        message, error = Console(), PageError()
        observation = self.observation(self.session, self.page, 2, dict(OWNER),
            self.written.append, clock=self.clock)
        checks = [self.session.slot is None and self.clock.calls == 0 and self.written == []]
        self.console(self.session, self.page, message)
        self.pageerror(self.session, self.page, error)
        with observation as sink:
            self.console(self.session, self.page, message)
            self.pageerror(self.session, self.page, error)
            self.wait(sink)
            checks.append(self.session.slot is None and self.clock.calls == 0 and self.written == [])
        self.console(self.session, self.page, message)
        self.pageerror(self.session, self.page, error)
        checks.append(self.session.slot is None and self.clock.calls == 0 and self.written == []
            and message.reads == error.reads == 0 and self.page.rpc_reads == 0)
        self.assertTrue(all(checks))

    def test_foreign_reference_is_not_overwritten(self):
        foreign = object(); self.session.slot = foreign
        with self.make() as sink: self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(self.session.slot is foreign and row['installed'] is False and len(self.written) == 1)

    def test_foreign_replacement_is_not_cleared(self):
        foreign = object()
        with self.make() as sink:
            self.session.slot = foreign
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(self.session.slot is foreign and row['cleanupKnown'] is False)

    def test_wrong_initial_page_is_not_bound(self):
        self.session.page = Page()
        with self.make() as sink: self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(row['pageIdentityKnown'] is True and row['pageIdentityMatched'] is False
            and row['installed'] is False and self.session.slot is None)

    def test_nonfinite_and_backward_window_clock_are_unknown(self):
        for values in ((float('nan'), 2, 5, 7), (1, 2, 5, float('inf')), (5, 6, 7, 4)):
            with self.make(clock=Clock(values)) as sink: self.wait(sink)
            row = sink.packet(); self.closed_packet(row)
            self.assertTrue(row['callbackWindowMsKnown'] is False and row['callbackWindowMs'] is None)

    def test_backward_wait_clock_is_unknown(self):
        with self.make(clock=Clock((1, 5, 4, 7))) as sink: self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(row['dirtyWaitMsKnown'] is False and row['dirtyWaitMs'] is None)

    def test_clock_exception_is_optional(self):
        with self.make(clock=Clock((ProbeFault(), 2, 5, 7))) as sink: self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(row['callbackWindowMsKnown'] is False and len(row['optionalErrors']) >= 1)

    def test_giant_clock_results_preserve_primary_and_mark_timing_unknown(self):
        giant = 10**1000
        cases = [((1, 2, giant, 7), 2), ((1, 2, 5, giant), 3),
                 ((giant, 2, 5, 7), 0), ((1, giant, 5, 7), 1)]
        for index in range(4):
            values = [1, 2, 5, 7]; values[index] = -giant
            cases.append((tuple(values), index))
        checks = []
        for values, index in cases:
            self.session.slot = None
            original, caught = OriginalTimeout(), None
            observation = self.make(clock=Clock(values))
            try:
                with observation as sink:
                    sink.begin_wait()
                    try: raise original
                    finally: sink.end_wait()
            except BaseException as error:
                caught = error
            row = observation.packet(); self.closed_packet(row)
            known, duration = (('callbackWindowMsKnown', 'callbackWindowMs') if index in (0, 3)
                               else ('dirtyWaitMsKnown', 'dirtyWaitMs'))
            checks.append(caught is original and self.session.slot is None
                and row[known] is False and row[duration] is None and len(row['optionalErrors']) >= 1)
            encoded = json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
            checks.append(len(encoded) <= 8192)
            self.session.slot = None
        self.assertTrue(all(checks))

    def cancellation_case(self, primary, secondary, site):
        self.page = WaitPage(primary)
        self.session = CancellationSession(self.page, site, secondary)
        values = [1, 2, 5, 7]
        if site == 'wait-clock': values[2] = secondary
        if site == 'window-clock': values[3] = secondary
        def writer(_packet):
            if site == 'writer': raise secondary
        observation = self.make(clock=Clock(values), writer=writer)
        fragment = actual_wait_fragment()
        caught = None
        try:
            with observation:
                fragment(self, observation)
        except BaseException as error:
            caught = error
        return caught, observation

    def test_secondary_cancellation_never_replaces_incoming_primary(self):
        checks = []
        for primary_type in (OriginalTimeout, OriginalCancellation):
            for secondary_type in (OriginalCancellation, SecondaryExit):
                for site in ('wait-clock', 'window-clock', 'detach-before', 'detach-after', 'writer'):
                    primary, secondary = primary_type(), secondary_type()
                    caught, observation = self.cancellation_case(primary, secondary, site)
                    checks.append(caught is primary and self.page.wait_calls == 1)
                    if site != 'detach-before': checks.append(self.session.slot is None)
                    if site.startswith('detach-'):
                        checks.append(observation.packet()['cleanupKnown'] is False)
                    if site == 'writer': checks.append(observation.write_known is False)
                    self.session.slot = None
        self.assertTrue(all(checks))

    def test_new_cancellation_without_incoming_primary_propagates(self):
        checks = []
        for secondary_type in (OriginalCancellation, SecondaryExit):
            for site in ('wait-clock', 'window-clock', 'detach-before', 'detach-after', 'writer'):
                secondary = secondary_type()
                caught, _observation = self.cancellation_case(None, secondary, site)
                checks.append(caught is secondary and self.page.wait_calls == 1)
                self.session.slot = None
        self.assertTrue(all(checks))

    def test_reference_registration_faults_are_optional(self):
        for mode in ('bind-before', 'bind-after'):
            self.session.fault = mode
            with self.make(clock=Clock()) as sink:
                self.session.fault = None
                self.wait(sink)
            row = sink.packet(); self.closed_packet(row)
            self.assertTrue(len(row['optionalErrors']) >= 1 and self.session.slot is None)

    def test_reference_cleanup_faults_before_and_after_mutation(self):
        for mode in ('clear-before', 'clear-after'):
            self.session.slot = None
            self.session.fault = None
            with self.make(clock=Clock()) as sink:
                self.wait(sink); self.session.fault = mode
            row = sink.packet(); self.closed_packet(row)
            self.assertTrue(row['cleanupKnown'] is False and len(row['optionalErrors']) >= 1)
            self.assertTrue(self.session.slot is sink if mode == 'clear-before' else self.session.slot is None)
            self.session.fault = None
            late = Console(); self.console(self.session, self.page, late)
            self.assertTrue(late.reads == 0)

    def test_reference_read_fault_is_optional(self):
        self.session.fault = 'get'
        with self.make() as sink:
            self.session.fault = None
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(len(row['optionalErrors']) >= 1)

    def test_callback_getter_faults_are_bounded_without_text_access(self):
        with self.make() as sink:
            for _ in range(12):
                self.console(self.session, self.page, Console(fault=True))
                self.pageerror(self.session, self.page, PageError(fault=True))
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(len(row['optionalErrors']) == 4 and row['errorOverflow'] is True)

    def test_new_calls_do_not_touch_environment_or_forbidden_event_properties(self):
        original_os, poison = API.os, PoisonOS()
        message, error = Console('warning'), PageError('TypeError')
        API.os = poison
        try:
            with self.make() as sink:
                self.console(self.session, self.page, message)
                self.pageerror(self.session, self.page, error)
                self.wait(sink)
                sink.packet()
            row = sink.packet()
        finally:
            API.os = original_os
        self.closed_packet(row)
        self.assertTrue(poison.environment_reads == 0
            and message.forbidden_reads == error.forbidden_reads == 0
            and message.reads == error.reads == 1 and row['optionalErrors'] == [])

    def test_maximum_packet_is_numeric_bounded_and_ascii_serializable(self):
        with self.make() as sink:
            for _ in range(5): self.console(self.session, self.page, Console(fault=True))
            for _ in range(12): self.console(self.session, self.page, Console('error'))
            self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(len(row['events']) == 8 and len(row['optionalErrors']) == 4
            and row['overflow'] is True and row['errorOverflow'] is True)
        counts = row['consoleTypeCounts'] + row['pageErrorNameCounts']
        self.assertTrue(all(type(value) is int and 0 <= value <= 8 for value in counts)
            and sum(counts) <= 8)
        def numeric(value):
            if type(value) is dict:
                return all(type(key) is str and numeric(child) for key, child in value.items())
            if type(value) is list: return all(numeric(child) for child in value)
            return value is None or type(value) in (int, bool)
        self.assertTrue(numeric(row))
        encoded = json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
        self.assertTrue(len(encoded) <= 8192)

    def test_writer_fault_is_optional_and_does_not_self_certify(self):
        def writer(_packet): raise ProbeFault()
        with self.make(writer=writer) as sink: self.wait(sink)
        row = sink.packet(); self.closed_packet(row)
        self.assertTrue(sink.write_known is False and len(row['optionalErrors']) >= 1)

    def test_original_timeout_identity_survives_writer_fault(self):
        original = OriginalTimeout()
        def writer(_packet): raise ProbeFault()
        caught = None
        try:
            with self.make(writer=writer) as sink:
                self.wait(sink); raise original
        except BaseException as error: caught = error
        self.assertTrue(caught is original and self.session.slot is None and sink.write_known is False)

    def test_original_cancellation_identity_survives_optional_faults(self):
        original = OriginalCancellation()
        def writer(_packet): raise ProbeFault()
        caught = None
        try:
            with self.make(writer=writer) as sink:
                self.wait(sink); self.session.fault = 'clear-before'; raise original
        except BaseException as error: caught = error
        self.assertTrue(caught is original and sink.write_known is False)

    def test_retired_sink_does_not_read_late_callback_properties(self):
        with self.make() as sink: self.wait(sink)
        self.session.slot = sink
        message, error = Console(), PageError()
        self.console(self.session, self.page, message)
        self.pageerror(self.session, self.page, error)
        self.assertTrue(message.reads == error.reads == 0)


E2E = ROOT / 'e2e'


# Exact locale-only addendum before the unchanged historical source inverses.
NATIVE_STATUS_LOCALE_INVERSE = {'driver.py': {'beforeBytes': 45011,
               'beforeSha256': '7d68ae42b9cbb53a5377ef79e506bba5f884239e9f83072508b269047c5e2b8b',
               'afterBytes': 46127,
               'afterSha256': 'a3beb5200f74beddc48f67406637ce4f0782c0c9f62227207ced9ba8d07c4666',
               'hunks': [{'afterStart': 32,
                          'beforeLines': ["    raise AssertionError(f'Condition timed out after {timeout}s; "
                                          "last error: {error}')\n",
                                          '\n',
                                          'def digest(path: Path) -> str: return '
                                          'hashlib.sha256(path.read_bytes()).hexdigest()\n',
                                          '\n',
                                          "def menu(page, command: str, *, category='file'):\n",
                                          '    page.locator(f\'[data-menu="{category}"] > '
                                          ".menu-title').click()\n"],
                          'afterLines': ["    raise AssertionError(f'Condition timed out after {timeout}s; "
                                         "last error: {error}')\n",
                                         '\n',
                                         'def digest(path: Path) -> str: return '
                                         'hashlib.sha256(path.read_bytes()).hexdigest()\n',
                                         '\n',
                                         '\n',
                                         'NATIVE_STATUS_PREDICATE = """(key) => {\n',
                                         '    const locale = document.documentElement?.lang;\n',
                                         "    if ((locale !== 'ko' && locale !== 'en') || (key !== "
                                         "'chooseFile' && key !== 'saved')) return false;\n",
                                         '    const messages = {\n',
                                         "        ko: {chooseFile: 'HWP 파일을 선택해주세요.', saved: '저장 완료'},\n",
                                         "        en: {chooseFile: 'Choose an HWP file.', saved: 'Saved'}\n",
                                         '    };\n',
                                         "    const nodes = document.querySelectorAll('#sb-message');\n",
                                         '    return nodes.length === 1 && nodes[0].textContent === '
                                         'messages[locale][key];\n',
                                         '}"""\n',
                                         '\n',
                                         '\n',
                                         'def wait_native_status(page, key, *, timeout):\n',
                                         "    if type(key) is not str or key not in ('chooseFile', "
                                         "'saved'):\n",
                                         "        raise ValueError('Unknown native public status key')\n",
                                         '    # Reobserve the effective locale within the original wait, '
                                         'including startup transitions.\n',
                                         '    status_handle = '
                                         'page.wait_for_function(NATIVE_STATUS_PREDICATE, arg=key, '
                                         'timeout=timeout)\n',
                                         '    status_handle.dispose()\n',
                                         '\n',
                                         '\n',
                                         "def menu(page, command: str, *, category='file'):\n",
                                         '    page.locator(f\'[data-menu="{category}"] > '
                                         ".menu-title').click()\n"]},
                         {'afterStart': 154,
                          'beforeLines': ['                    self.lifecycle.phase(8)\n',
                                          '                    '
                                          "self.page.locator('#file-input').set_input_files(str(fixture))\n",
                                          '            if fixture is None:\n',
                                          '                '
                                          "expect(self.page.locator('#sb-message')).to_contain_text('HWP 파일을 "
                                          "선택',timeout=60000)\n",
                                          "                menu(self.page,'file:new-doc')\n",
                                          '            self.lifecycle.phase(9)\n',
                                          "            self.wait_loaded(fixture.name if fixture else '새 "
                                          "문서.hwp')\n",
                                          '            self.lifecycle.phase(10)\n',
                                          '            '
                                          "runtime={'mode':mode,'browser':self.browser.version,\n",
                                          "                'executableSha256':digest(executable) if "
                                          "executable else None,'fixtureSha256':digest(fixture) if fixture "
                                          'else None,\n',
                                          '                '
                                          "'navigator':self.page.evaluate('({platform:navigator.platform,userAgent:navigator.userAgent})')}\n",
                                          "            if mode=='native':\n",
                                          '                '
                                          "runtime['nativeArchitecture']=self.native_architecture\n",
                                          '                '
                                          "runtime['webview2Native']=verify_webview2(self.proc.pid,architecture)\n"],
                          'afterLines': ['                    self.lifecycle.phase(8)\n',
                                         '                    '
                                         "self.page.locator('#file-input').set_input_files(str(fixture))\n",
                                         '            if fixture is None:\n',
                                         "                if mode=='native':\n",
                                         '                    '
                                         "wait_native_status(self.page,'chooseFile',timeout=60000)\n",
                                         '                else:\n',
                                         '                    '
                                         "expect(self.page.locator('#sb-message')).to_contain_text('HWP 파일을 "
                                         "선택',timeout=60000)\n",
                                         "                menu(self.page,'file:new-doc')\n",
                                         '            self.lifecycle.phase(9)\n',
                                         "            self.wait_loaded(fixture.name if fixture else '새 "
                                         "문서.hwp')\n",
                                         '            self.lifecycle.phase(10)\n',
                                         "            runtime={'mode':mode,'browser':self.browser.version,\n",
                                         "                'executableSha256':digest(executable) if "
                                         "executable else None,'fixtureSha256':digest(fixture) if fixture "
                                         'else None,\n',
                                         '                '
                                         '\'navigator\':self.page.evaluate("({platform:navigator.platform,userAgent:navigator.userAgent,uiLocaleCode:document.documentElement?.lang===\'ko\'?1:document.documentElement?.lang===\'en\'?2:0})")}\n',
                                         "            if mode=='native':\n",
                                         '                '
                                         "runtime['nativeArchitecture']=self.native_architecture\n",
                                         '                '
                                         "runtime['webview2Native']=verify_webview2(self.proc.pid,architecture)\n"]},
                         {'afterStart': 722,
                          'beforeLines': ['                    '
                                          "expect(self.page.locator('#sb-message')).to_have_text('다른 이름으로 저장 "
                                          "취소',timeout=30000)\n",
                                          '                    return None\n',
                                          '            result=output if save_as else source\n',
                                          '            '
                                          "expect(self.page.locator('#sb-message')).to_contain_text('저장 "
                                          "완료',timeout=30000)\n",
                                          '            '
                                          'self.page.wait_for_function(\'!document.title.startsWith("• '
                                          '")\',timeout=30000)\n',
                                          '            until(lambda: result.is_file())\n',
                                          '            return result\n'],
                          'afterLines': ['                    '
                                         "expect(self.page.locator('#sb-message')).to_have_text('다른 이름으로 저장 "
                                         "취소',timeout=30000)\n",
                                         '                    return None\n',
                                         '            result=output if save_as else source\n',
                                         "            wait_native_status(self.page,'saved',timeout=30000)\n",
                                         '            '
                                         'self.page.wait_for_function(\'!document.title.startsWith("• '
                                         '")\',timeout=30000)\n',
                                         '            until(lambda: result.is_file())\n',
                                         '            return result\n']}]},
 'native_document_windows.py': {'beforeBytes': 34455,
                                'beforeSha256': 'fd07ea26972f2ed5bd2135ba3d261b8a648d057915e6d9320c376aed66bc567c',
                                'afterBytes': 34327,
                                'afterSha256': '0dcd8a04684bb6231d3b4236fd1737a4e9089631e81bcaa13e8a4ac5142a123c',
                                'hunks': [{'afterStart': 619,
                                           'beforeLines': ['        remaining()  # A late event or native '
                                                           'read cannot qualify after the deadline.\n',
                                                           '\n',
                                                           '    def save_existing(self, path):\n',
                                                           '        from driver import until\n',
                                                           '        from playwright.sync_api import expect\n',
                                                           "        self.menu('file:save')\n",
                                                           '        '
                                                           "expect(self.page.locator('#sb-message')).to_contain_text('저장 "
                                                           "완료', timeout=30000)\n",
                                                           '        '
                                                           'self.page.wait_for_function(\'!document.title.startsWith("• '
                                                           '")\', timeout=30000)\n',
                                                           '        until(path.is_file)\n',
                                                           '        return path\n',
                                                           '\n',
                                                           '    def save_first(self, path, *, '
                                                           'cancel=False):\n',
                                                           '        from driver import until\n',
                                                           '        from playwright.sync_api import expect\n',
                                                           "        self.menu('file:save')\n",
                                                           '        self.picker(path, cancel=cancel)\n',
                                                           '        if cancel:\n',
                                                           '            # Picker disappearance alone is not '
                                                           'bridge-lock-release success.\n',
                                                           '            return None\n',
                                                           '        '
                                                           "expect(self.page.locator('#sb-message')).to_contain_text('저장 "
                                                           "완료', timeout=30000)\n",
                                                           '        '
                                                           'self.page.wait_for_function(\'!document.title.startsWith("• '
                                                           '")\', timeout=30000)\n',
                                                           '        until(path.is_file)\n',
                                                           '        return path\n'],
                                           'afterLines': ['        remaining()  # A late event or native '
                                                          'read cannot qualify after the deadline.\n',
                                                          '\n',
                                                          '    def save_existing(self, path):\n',
                                                          '        from driver import until, '
                                                          'wait_native_status\n',
                                                          "        self.menu('file:save')\n",
                                                          '        '
                                                          "wait_native_status(self.page,'saved',timeout=30000)\n",
                                                          '        '
                                                          'self.page.wait_for_function(\'!document.title.startsWith("• '
                                                          '")\', timeout=30000)\n',
                                                          '        until(path.is_file)\n',
                                                          '        return path\n',
                                                          '\n',
                                                          '    def save_first(self, path, *, '
                                                          'cancel=False):\n',
                                                          '        from driver import until, '
                                                          'wait_native_status\n',
                                                          "        self.menu('file:save')\n",
                                                          '        self.picker(path, cancel=cancel)\n',
                                                          '        if cancel:\n',
                                                          '            # Picker disappearance alone is not '
                                                          'bridge-lock-release success.\n',
                                                          '            return None\n',
                                                          '        '
                                                          "wait_native_status(self.page,'saved',timeout=30000)\n",
                                                          '        '
                                                          'self.page.wait_for_function(\'!document.title.startsWith("• '
                                                          '")\', timeout=30000)\n',
                                                          '        until(path.is_file)\n',
                                                          '        return path\n']}]},
 'native_clipboard_cases.py': {'beforeBytes': 11778,
                               'beforeSha256': 'd70fc6ef8f4392f981486c3e9ceb497ed2244f90ce1f777f29187aba5b0254dd',
                               'afterBytes': 11714,
                               'afterSha256': 'a0bf25248bfe62a6a231ee90db9f4adac1edb0a3655369a05b7c576208f927de',
                               'hunks': [{'afterStart': 29,
                                          'beforeLines': ['        return keyboard,current,owner\n',
                                                          '\n',
                                                          '    def _clipboard_save_as(self,name,current):\n',
                                                          '        from driver import menu,until\n',
                                                          '        from native_document_policy import '
                                                          'double_checked_action\n',
                                                          '        from playwright.sync_api import expect\n',
                                                          '        target=self.folder/name\n',
                                                          '        '
                                                          "self.assertFalse(target.exists(),'Clipboard Save "
                                                          "As target must be fresh')\n",
                                                          '        # Save As must not activate the canvas, '
                                                          'which would move selection/caret.\n',
                                                          '        '
                                                          'double_checked_action(current._ready,lambda '
                                                          "observed:menu(current.page,'file:save-as'))\n",
                                                          "        current.picker(target,purpose='save')\n",
                                                          '        '
                                                          "expect(current.page.locator('#sb-message')).to_contain_text('저장 "
                                                          "완료',timeout=30000)\n",
                                                          '        '
                                                          'current.page.wait_for_function(\'!document.title.startsWith("• '
                                                          '")\',timeout=30000)\n',
                                                          '        '
                                                          'until(target.is_file);self.document=target\n',
                                                          '        return target\n'],
                                          'afterLines': ['        return keyboard,current,owner\n',
                                                         '\n',
                                                         '    def _clipboard_save_as(self,name,current):\n',
                                                         '        from driver import '
                                                         'menu,until,wait_native_status\n',
                                                         '        from native_document_policy import '
                                                         'double_checked_action\n',
                                                         '        target=self.folder/name\n',
                                                         '        '
                                                         "self.assertFalse(target.exists(),'Clipboard Save "
                                                         "As target must be fresh')\n",
                                                         '        # Save As must not activate the canvas, '
                                                         'which would move selection/caret.\n',
                                                         '        '
                                                         'double_checked_action(current._ready,lambda '
                                                         "observed:menu(current.page,'file:save-as'))\n",
                                                         "        current.picker(target,purpose='save')\n",
                                                         '        '
                                                         "wait_native_status(current.page,'saved',timeout=30000)\n",
                                                         '        '
                                                         'current.page.wait_for_function(\'!document.title.startsWith("• '
                                                         '")\',timeout=30000)\n',
                                                         '        '
                                                         'until(target.is_file);self.document=target\n',
                                                         '        return target\n']}]}}


def without_reviewed_status_locale(name, raw):
    if name not in NATIVE_STATUS_LOCALE_INVERSE:
        return raw
    row = NATIVE_STATUS_LOCALE_INVERSE[name]
    if (type(raw) is not bytes or not 0 < len(raw) <= 1024*1024
            or len(raw) != row['afterBytes'] or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed native status postimage differs')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(row['hunks']):
        start = hunk['afterStart']
        after = [line.encode('utf-8') for line in hunk['afterLines']]
        if raw.count(b''.join(after)) != 1 or lines[start:start+len(after)] != after:
            raise ValueError('Reviewed native status hunk differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed native status original bytes differ')
    return restored



NATIVE_PDF_STATUS_INVERSE = {'beforeBytes': 46127,
 'beforeSha256': 'a3beb5200f74beddc48f67406637ce4f0782c0c9f62227207ced9ba8d07c4666',
 'afterBytes': 46262,
 'afterSha256': 'f0efd9d7986bfaef54ab226be93f0951ee8d7114ae4fc4bbfc7cd28cfeaa89db',
 'hunks': [{'beforeStart': 39,
            'afterStart': 39,
            'beforeLines': ["    if ((locale !== 'ko' && locale !== 'en') || (key !== 'chooseFile' "
                            "&& key !== 'saved')) return false;\n"],
            'afterLines': ["    if ((locale !== 'ko' && locale !== 'en') || (key !== 'chooseFile' "
                           "&& key !== 'saved' && key !== 'exportedPdf')) return false;\n"]},
           {'beforeStart': 41,
            'afterStart': 41,
            'beforeLines': ["        ko: {chooseFile: 'HWP 파일을 선택해주세요.', saved: '저장 완료'},\n",
                            "        en: {chooseFile: 'Choose an HWP file.', saved: 'Saved'}\n"],
            'afterLines': ["        ko: {chooseFile: 'HWP 파일을 선택해주세요.', saved: '저장 완료', "
                           "exportedPdf: 'PDF 내보내기 완료'},\n",
                           "        en: {chooseFile: 'Choose an HWP file.', saved: 'Saved', "
                           "exportedPdf: 'PDF exported'}\n"]},
           {'beforeStart': 50,
            'afterStart': 50,
            'beforeLines': ["    if type(key) is not str or key not in ('chooseFile', 'saved'):\n"],
            'afterLines': ["    if type(key) is not str or key not in ('chooseFile', 'saved', "
                           "'exportedPdf'):\n"]},
           {'beforeStart': 295,
            'afterStart': 295,
            'beforeLines': [],
            'afterLines': ['            if self.page.evaluate(NATIVE_STATUS_PREDICATE, '
                           "arg='exportedPdf'):\n",
                           "                return {'saved': True, 'viewerOpened': True}\n"]},
           {'beforeStart': 295,
            'afterStart': 297,
            'beforeLines': ["            message = self.page.locator('#sb-message').inner_text()\n",
                            "            if 'PDF 내보내기 완료' in message:\n",
                            "                return {'saved': True, 'viewerOpened': True}\n"],
            'afterLines': ['            message = '
                           "self.page.locator('#sb-message').inner_text()\n"]}]}

def without_reviewed_native_pdf_status(name, raw):
    if name != 'driver.py':
        return raw
    row = NATIVE_PDF_STATUS_INVERSE
    if (type(raw) is bytes and len(raw) == row['beforeBytes']
            and hashlib.sha256(raw).hexdigest() == row['beforeSha256']):
        return raw
    if (type(raw) is not bytes or len(raw) != row['afterBytes']
            or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed native PDF status postimage differs')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(row['hunks']):
        start = hunk['afterStart']
        after = [line.encode('utf-8') for line in hunk['afterLines']]
        if raw.count(b''.join(after)) != 1 or lines[start:start+len(after)] != after:
            raise ValueError('Reviewed native PDF status hunk differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed native PDF status original bytes differ')
    return restored


NATIVE_NEW_DOCUMENT_LOCALE_INVERSE = {'driver.py': {'beforeBytes': 46262,
               'beforeSha256': 'f0efd9d7986bfaef54ab226be93f0951ee8d7114ae4fc4bbfc7cd28cfeaa89db',
               'afterBytes': 48642,
               'afterSha256': 'a3fb7ef0e93252625a5e8000c9545f10e826d22855f2c468d43d9ad62bdc071f',
               'hunks': [{'afterStart': 54,
                          'beforeLines': ['    status_handle.dispose()\n',
                                          '\n',
                                          '\n',
                                          "def menu(page, command: str, *, category='file'):\n"],
                          'afterLines': ['    status_handle.dispose()\n',
                                         '\n',
                                         '\n',
                                         '\n',
                                         'NATIVE_LOCALE_PREDICATE = "() => '
                                         "document.documentElement?.lang === 'ko' ? 1 : "
                                         'document.documentElement?.lang === \'en\' ? 2 : 0"\n',
                                         'NATIVE_PUBLIC_TEXT = {\n',
                                         "    'newDocumentName': {1: '새 문서.hwp', 2: 'New "
                                         "Document.hwp'},\n",
                                         "    'textboxKeepRatio': {1: '비율 유지', 2: 'Keep ratio'},\n",
                                         "    'about': {1: '제품 정보', 2: 'About'},\n",
                                         "    'replaceAll': {1: '모두 바꾸기', 2: 'Replace All'},\n",
                                         '}\n',
                                         'NATIVE_LOADED_PREDICATE = r"""(request) => {\n',
                                         "    const nodes = document.querySelectorAll('#sb-message');\n",
                                         '    if (nodes.length !== 1) return false;\n',
                                         '    const text = nodes[0].textContent;\n',
                                         "    if (!request.newDocument) return typeof text === 'string' "
                                         '&& text.includes(request.name);\n',
                                         '    const locale = document.documentElement?.lang;\n',
                                         "    if (locale === 'ko') return /^새 문서\\.hwp — "
                                         '[1-9][0-9]*페이지$/.test(text);\n',
                                         "    if (locale === 'en') return /^New Document\\.hwp — Pages: "
                                         '[1-9][0-9]*$/.test(text);\n',
                                         '    return false;\n',
                                         '}"""\n',
                                         '\n',
                                         '\n',
                                         'def native_locale_code(page):\n',
                                         '    code = page.evaluate(NATIVE_LOCALE_PREDICATE)\n',
                                         '    if type(code) is not int or code not in (0, 1, 2):\n',
                                         "        raise ValueError('Unknown public native locale "
                                         "code')\n",
                                         '    return code\n',
                                         '\n',
                                         '\n',
                                         'def native_public_text(page, key):\n',
                                         '    if type(key) is not str or key not in '
                                         'NATIVE_PUBLIC_TEXT:\n',
                                         "        raise ValueError('Unknown public native text key')\n",
                                         '    code = native_locale_code(page)\n',
                                         '    if code not in (1, 2):\n',
                                         "        raise ValueError('Unknown public native locale')\n",
                                         '    return NATIVE_PUBLIC_TEXT[key][code]\n',
                                         '\n',
                                         '\n',
                                         'def wait_native_loaded(page, name, *, new_document=False, '
                                         'timeout):\n',
                                         '    if (type(new_document) is not bool or type(timeout) is '
                                         'not int or not 0 < timeout <= 60000\n',
                                         '            or (name is not None if new_document else '
                                         'type(name) is not str or not 0 < len(name) <= 512)):\n',
                                         "        raise ValueError('Invalid explicit native "
                                         "document-load contract')\n",
                                         '    handle = '
                                         'page.wait_for_function(NATIVE_LOADED_PREDICATE,\n',
                                         "        arg={'name': name, 'newDocument': new_document}, "
                                         'timeout=timeout)\n',
                                         '    handle.dispose()\n',
                                         '\n',
                                         "def menu(page, command: str, *, category='file'):\n"]},
                         {'afterStart': 205,
                          'beforeLines': ["                menu(self.page,'file:new-doc')\n",
                                          '            self.lifecycle.phase(9)\n',
                                          "            self.wait_loaded(fixture.name if fixture else '새 "
                                          "문서.hwp')\n",
                                          '            self.lifecycle.phase(10)\n',
                                          '            '
                                          "runtime={'mode':mode,'browser':self.browser.version,\n"],
                          'afterLines': ["                menu(self.page,'file:new-doc')\n",
                                         '            self.lifecycle.phase(9)\n',
                                         "            if mode == 'native' and fixture is None:\n",
                                         '                self.wait_loaded(None, new_document=True)\n',
                                         '            else:\n',
                                         '                self.wait_loaded(fixture.name if fixture else '
                                         "'새 문서.hwp')\n",
                                         '            self.lifecycle.phase(10)\n',
                                         '            '
                                         "runtime={'mode':mode,'browser':self.browser.version,\n"]},
                         {'afterStart': 223,
                          'beforeLines': ['            raise\n',
                                          '\n',
                                          '    def wait_loaded(self, name):\n',
                                          "        self.page.wait_for_function('(name) => "
                                          'document.querySelector("#sb-message")?.textContent.includes(name)\',arg=name,timeout=60000)\n',
                                          '        # The filename is displayed before await '
                                          'canvasView.loadDocument().\n',
                                          '        # Wait for observable editing readiness rather than '
                                          'adding an arbitrary delay.\n'],
                          'afterLines': ['            raise\n',
                                         '\n',
                                         '    def wait_loaded(self, name, *, new_document=False):\n',
                                         "        if self.mode == 'native':\n",
                                         '            wait_native_loaded(self.page, name, '
                                         'new_document=new_document, timeout=60000)\n',
                                         '        else:\n',
                                         '            if new_document:\n',
                                         "                raise ValueError('Explicit native "
                                         "new-document mode requires native UI')\n",
                                         "            self.page.wait_for_function('(name) => "
                                         'document.querySelector("#sb-message")?.textContent.includes(name)\',arg=name,timeout=60000)\n',
                                         '        # The filename is displayed before await '
                                         'canvasView.loadDocument().\n',
                                         '        # Wait for observable editing readiness rather than '
                                         'adding an arbitrary delay.\n']}]},
 'native_document_windows.py': {'beforeBytes': 34327,
                                'beforeSha256': '0dcd8a04684bb6231d3b4236fd1737a4e9089631e81bcaa13e8a4ac5142a123c',
                                'afterBytes': 34951,
                                'afterSha256': 'd801783d9030cb70bc9f9323182f3cc23c70f88b1db42a890c67097e0025046d',
                                'hunks': [{'afterStart': 275,
                                           'beforeLines': ['        '
                                                           "self.owner._record('native-Alt-F4-on-exact-editor', "
                                                           'record)\n',
                                                           '\n',
                                                           '    def wait_loaded(self, name):\n',
                                                           '        from playwright.sync_api import '
                                                           'expect\n',
                                                           "        self.page.wait_for_function('(name) "
                                                           '=> '
                                                           'document.querySelector("#sb-message")?.textContent.includes(name)\',\n',
                                                           '                                    '
                                                           'arg=name, timeout=60000)\n',
                                                           '        '
                                                           "expect(self.page.locator('#style-bar')).to_have_css('pointer-events', "
                                                           "'auto', timeout=60000)\n",
                                                           '        '
                                                           'self.page.locator(\'textarea[aria-label="문서 '
                                                           '편집 입력"]\').wait_for(state=\'attached\')\n'],
                                           'afterLines': ['        '
                                                          "self.owner._record('native-Alt-F4-on-exact-editor', "
                                                          'record)\n',
                                                          '\n',
                                                          '    def wait_loaded(self, name, *, '
                                                          'new_document=False):\n',
                                                          '        from playwright.sync_api import '
                                                          'expect\n',
                                                          '        from driver import '
                                                          'wait_native_loaded\n',
                                                          '        wait_native_loaded(self.page, name, '
                                                          'new_document=new_document, timeout=60000)\n',
                                                          '        '
                                                          "expect(self.page.locator('#style-bar')).to_have_css('pointer-events', "
                                                          "'auto', timeout=60000)\n",
                                                          '        '
                                                          'self.page.locator(\'textarea[aria-label="문서 '
                                                          '편집 입력"]\').wait_for(state=\'attached\')\n']},
                                          {'afterStart': 524,
                                           'beforeLines': ['        '
                                                           "self.owner._record('native-owned-dialog-button-once', "
                                                           'record)\n',
                                                           '\n',
                                                           '    def choose_unsaved(self, choice, '
                                                           'expected_name):\n',
                                                           '        from driver import until\n',
                                                           '        expected = '
                                                           'unsaved_dialog_action(choice, '
                                                           'expected_name)\n',
                                                           '        observed = {}\n',
                                                           '        read_count = 0\n'],
                                           'afterLines': ['        '
                                                          "self.owner._record('native-owned-dialog-button-once', "
                                                          'record)\n',
                                                          '\n',
                                                          '    def choose_unsaved(self, choice, '
                                                          'expected_name, *, new_document=False):\n',
                                                          '        from driver import until, '
                                                          'native_locale_code, NATIVE_PUBLIC_TEXT\n',
                                                          '        if type(new_document) is not bool or '
                                                          '(new_document and expected_name is not '
                                                          'None):\n',
                                                          "            raise AssertionError('Invalid "
                                                          "explicit unsaved new-document contract')\n",
                                                          '        expected = '
                                                          'unsaved_dialog_action(choice, '
                                                          "NATIVE_PUBLIC_TEXT['newDocumentName'][1] if "
                                                          'new_document else expected_name)\n',
                                                          '        observed = {}\n',
                                                          '        read_count = 0\n']},
                                          {'afterStart': 539,
                                           'beforeLines': ['                diagnostic = None  # Never '
                                                           'reuse a partial or previous attempt.\n',
                                                           '        def ready():\n',
                                                           '            nonlocal read_count, '
                                                           'diagnostic\n',
                                                           '            read_count = min(read_count + '
                                                           '1, 2147483647)\n',
                                                           '            diagnostic = None\n',
                                                           '            try:\n',
                                                           '                diagnostic = '
                                                           "{'schemaVersion': 1, 'diagnosticOnly': 1, "
                                                           "'acceptanceEligible': 0,\n"],
                                           'afterLines': ['                diagnostic = None  # Never '
                                                          'reuse a partial or previous attempt.\n',
                                                          '        def ready():\n',
                                                          '            nonlocal read_count, diagnostic, '
                                                          'expected\n',
                                                          '            read_count = min(read_count + 1, '
                                                          '2147483647)\n',
                                                          '            diagnostic = None\n',
                                                          '            locale_code = '
                                                          'native_locale_code(self.page)\n',
                                                          '            if locale_code == 0:\n',
                                                          '                return False\n',
                                                          '            document_name = '
                                                          "NATIVE_PUBLIC_TEXT['newDocumentName'][locale_code] "
                                                          'if new_document else expected_name\n',
                                                          '            expected = '
                                                          'unsaved_dialog_action(choice, document_name, '
                                                          'locale_code=locale_code)\n',
                                                          '            try:\n',
                                                          '                diagnostic = '
                                                          "{'schemaVersion': 1, 'diagnosticOnly': 1, "
                                                          "'acceptanceEligible': 0,\n"]},
                                          {'afterStart': 576,
                                           'beforeLines': ['            ready_buttons = [button for '
                                                           'button in '
                                                           "dialog.descendants(class_name='Button')\n",
                                                           '                             if '
                                                           'button.is_visible() and '
                                                           'button.is_enabled()]\n',
                                                           '            buttons = [button for button in '
                                                           'ready_buttons if '
                                                           "button.window_text().replace('&', "
                                                           "'').strip() == choice]\n",
                                                           '            note(stageCode=7, '
                                                           'selectedButtonCountKnown=1, '
                                                           'selectedButtonCount=len(buttons),\n',
                                                           '                 '
                                                           'stageOutcomeKnown=int(len(buttons) != 1), '
                                                           'stagePassed=0)\n'],
                                           'afterLines': ['            ready_buttons = [button for '
                                                          'button in '
                                                          "dialog.descendants(class_name='Button')\n",
                                                          '                             if '
                                                          'button.is_visible() and '
                                                          'button.is_enabled()]\n',
                                                          '            buttons = [button for button in '
                                                          'ready_buttons if '
                                                          "button.window_text().replace('&', "
                                                          "'').strip() == expected['label']]\n",
                                                          '            note(stageCode=7, '
                                                          'selectedButtonCountKnown=1, '
                                                          'selectedButtonCount=len(buttons),\n',
                                                          '                 '
                                                          'stageOutcomeKnown=int(len(buttons) != 1), '
                                                          'stagePassed=0)\n']}]},
 'advanced_edit_cases.py': {'beforeBytes': 37157,
                            'beforeSha256': '20bf190ac3009372c4f68441fda6b8b2df106358a5b7280170fadcd10f7e8d5c',
                            'afterBytes': 37210,
                            'afterSha256': 'b3e2eadedc0a4cc662495dabc494d414e69c71c6029431c10512bbd07dc264a6',
                            'hunks': [{'afterStart': 13,
                                       'beforeLines': ['from contextlib import contextmanager\n',
                                                       'from playwright.sync_api import expect\n',
                                                       'from driver import digest, edit, menu, '
                                                       'primary_modifier\n',
                                                       'from advanced_edit_oracle import '
                                                       '(inspect_advanced_hwpx, assert_grid, '
                                                       'assert_field,\n',
                                                       '    assert_equation, assert_equation_ink, '
                                                       'assert_notes, assert_page, assert_textbox, '
                                                       'require_body, assert_population, '
                                                       'assert_checkpoint, checkpoint_diagnostic)\n'],
                                       'afterLines': ['from contextlib import contextmanager\n',
                                                      'from playwright.sync_api import expect\n',
                                                      'from driver import digest, edit, menu, '
                                                      'primary_modifier, native_public_text\n',
                                                      'from advanced_edit_oracle import '
                                                      '(inspect_advanced_hwpx, assert_grid, '
                                                      'assert_field,\n',
                                                      '    assert_equation, assert_equation_ink, '
                                                      'assert_notes, assert_page, assert_textbox, '
                                                      'require_body, assert_population, '
                                                      'assert_checkpoint, checkpoint_diagnostic)\n']},
                                      {'afterStart': 507,
                                       'beforeLines': ["        self.page.locator('#icon-toolbar "
                                                       'button[data-cmd="format:object-properties"]\').click()\n',
                                                       "        d=self.page.locator('.pp-dialog'); "
                                                       'expect(d).to_be_visible(); '
                                                       "panel=d.locator('.dialog-tab-panel[data-tab=basic]')\n",
                                                       "        ratio=panel.get_by_label('비율 "
                                                       "유지',exact=True); ratio.uncheck()\n",
                                                       '        '
                                                       "panel.locator('input[type=number]').nth(0).fill('45'); "
                                                       "panel.locator('input[type=number]').nth(1).fill('25')\n",
                                                       '        _textbox_preapply(panel,self.folder)\n'],
                                       'afterLines': ["        self.page.locator('#icon-toolbar "
                                                      'button[data-cmd="format:object-properties"]\').click()\n',
                                                      "        d=self.page.locator('.pp-dialog'); "
                                                      'expect(d).to_be_visible(); '
                                                      "panel=d.locator('.dialog-tab-panel[data-tab=basic]')\n",
                                                      '        '
                                                      "ratio=panel.get_by_label(native_public_text(self.page,'textboxKeepRatio'),exact=True); "
                                                      'ratio.uncheck()\n',
                                                      '        '
                                                      "panel.locator('input[type=number]').nth(0).fill('45'); "
                                                      "panel.locator('input[type=number]').nth(1).fill('25')\n",
                                                      '        '
                                                      '_textbox_preapply(panel,self.folder)\n']}]},
 'test_editor.py': {'beforeBytes': 12831,
                    'beforeSha256': '50f5ed6aee257c394c96da97de7b4c016c032b4a639f3cee26a6dfac91e25fa8',
                    'afterBytes': 12873,
                    'afterSha256': '962bf44fd48d2ce47a2807ae45f8ad3607c7b2c2a898f1b714902275552d8783',
                    'hunks': [{'afterStart': 8,
                               'beforeLines': ['import xml.etree.ElementTree as ET\n',
                                               'from playwright.sync_api import expect\n',
                                               'from driver import Session, digest, edit, menu, until, '
                                               'primary_modifier\n',
                                               'from hwpx_oracle import inspect_hwpx\n',
                                               'from native_controls import dismiss_error_dialog\n'],
                               'afterLines': ['import xml.etree.ElementTree as ET\n',
                                              'from playwright.sync_api import expect\n',
                                              'from driver import Session, digest, edit, menu, until, '
                                              'primary_modifier, native_public_text\n',
                                              'from hwpx_oracle import inspect_hwpx\n',
                                              'from native_controls import dismiss_error_dialog\n']},
                              {'afterStart': 50,
                               'beforeLines': ["        for command in ('file:open', 'file:save-as', "
                                               "'file:about'):\n",
                                               '            '
                                               'expect(self.page.locator(f\'.md-item[data-cmd="{command}"]\')).to_be_visible()\n',
                                               '        '
                                               'expect(self.page.locator(\'[data-cmd="file:about"] '
                                               ".md-label')).to_have_text('제품 정보')\n",
                                               "        if MODE == 'browser':\n",
                                               "            for command in ('file:check-update', "
                                               "'file:auto-check-update'):\n"],
                               'afterLines': ["        for command in ('file:open', 'file:save-as', "
                                              "'file:about'):\n",
                                              '            '
                                              'expect(self.page.locator(f\'.md-item[data-cmd="{command}"]\')).to_be_visible()\n',
                                              '        '
                                              'expect(self.page.locator(\'[data-cmd="file:about"] '
                                              ".md-label')).to_have_text(native_public_text(self.page,'about'))\n",
                                              "        if MODE == 'browser':\n",
                                              "            for command in ('file:check-update', "
                                              "'file:auto-check-update'):\n"]}]},
 'test_supported_features.py': {'beforeBytes': 22205,
                                'beforeSha256': 'db339393d18e610a7a9456d9b76702b6868384f87f1442c1a5e61f9d7cf898ae',
                                'afterBytes': 22249,
                                'afterSha256': 'f3772e1946df6a78c1882ad7548cdede012b0757297fc484bd9173a59b6d7ef8',
                                'hunks': [{'afterStart': 12,
                                           'beforeLines': ['import subprocess\n',
                                                           'from playwright.sync_api import expect\n',
                                                           'from driver import Session, digest, edit, '
                                                           'menu, primary_modifier, until\n',
                                                           'from hwpx_oracle import inspect_hwpx\n',
                                                           'from native_architecture import '
                                                           'verify_process\n'],
                                           'afterLines': ['import subprocess\n',
                                                          'from playwright.sync_api import expect\n',
                                                          'from driver import Session, digest, edit, '
                                                          'menu, primary_modifier, until, '
                                                          'native_public_text\n',
                                                          'from hwpx_oracle import inspect_hwpx\n',
                                                          'from native_architecture import '
                                                          'verify_process\n']},
                                          {'afterStart': 107,
                                           'beforeLines': ['        self.assertEqual(inputs.count(), '
                                                           '2)\n',
                                                           "        inputs.nth(0).fill('FIND-OLD'); "
                                                           "inputs.nth(1).fill('FIND-NEW')\n",
                                                           "        dialog.get_by_role('button', "
                                                           "name='모두 바꾸기', exact=True).click()\n",
                                                           '        '
                                                           "dialog.locator('.dialog-close').click()\n",
                                                           '        text = '
                                                           "inspect_hwpx(self.save())['text']\n"],
                                           'afterLines': ['        self.assertEqual(inputs.count(), '
                                                          '2)\n',
                                                          "        inputs.nth(0).fill('FIND-OLD'); "
                                                          "inputs.nth(1).fill('FIND-NEW')\n",
                                                          "        dialog.get_by_role('button', "
                                                          "name=native_public_text(self.page,'replaceAll'), "
                                                          'exact=True).click()\n',
                                                          '        '
                                                          "dialog.locator('.dialog-close').click()\n",
                                                          '        text = '
                                                          "inspect_hwpx(self.save())['text']\n"]}]}}

def without_reviewed_new_document_locale(name, raw):
    if name not in NATIVE_NEW_DOCUMENT_LOCALE_INVERSE:
        return raw
    row = NATIVE_NEW_DOCUMENT_LOCALE_INVERSE[name]
    if (type(raw) is bytes and len(raw) == row['beforeBytes']
            and hashlib.sha256(raw).hexdigest() == row['beforeSha256']):
        return raw
    if (type(raw) is not bytes or len(raw) != row['afterBytes']
            or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed new-document locale postimage differs')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(row['hunks']):
        start = hunk['afterStart']
        after = [line.encode('utf-8') for line in hunk['afterLines']]
        if raw.count(b''.join(after)) != 1 or lines[start:start+len(after)] != after:
            raise ValueError('Reviewed new-document locale hunk differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed new-document locale original bytes differ')
    return restored


NATIVE_ERROR_RECENT_LOCALE_INVERSE = {'driver.py': {'beforeBytes': 48642,
               'beforeSha256': 'a3fb7ef0e93252625a5e8000c9545f10e826d22855f2c468d43d9ad62bdc071f',
               'afterBytes': 51224,
               'afterSha256': '0eb111e342b5093ea5354d104d8ceab6cd04720106f8ba79933fde3b8ce720e4',
               'hunks': [{'afterStart': 62,
                          'beforeLines': ["    'about': {1: '제품 정보', 2: 'About'},\n",
                                          "    'replaceAll': {1: '모두 바꾸기', 2: 'Replace All'},\n",
                                          '}\n',
                                          'NATIVE_LOADED_PREDICATE = r"""(request) => {\n'],
                          'afterLines': ["    'about': {1: '제품 정보', 2: 'About'},\n",
                                         "    'replaceAll': {1: '모두 바꾸기', 2: 'Replace All'},\n",
                                         "    'openFailurePrefix': {1: '파일 열기 실패: ', 2: 'Open file "
                                         "failed: '},\n",
                                         "    'openErrorAlertPrefix': {1: '파일 열기에 실패했습니다:\\n', 2: 'Open "
                                         "file failed:\\n'},\n",
                                         "    'dropFailurePrefix': {1: '파일 로드 실패: ', 2: 'Failed to load "
                                         "the file: '},\n",
                                         "    'noRecent': {1: '최근 문서가 없습니다', 2: 'No recent "
                                         "documents'},\n",
                                         "    'noRecentAlert': {1: '최근 문서가 없습니다.', 2: 'No recent "
                                         "documents.'},\n",
                                         "    'cancel': {1: '취소', 2: 'Cancel'},\n",
                                         '}\n',
                                         'NATIVE_LOADED_PREDICATE = r"""(request) => {\n']},
                         {'afterStart': 91,
                          'beforeLines': ['    if type(key) is not str or key not in '
                                          'NATIVE_PUBLIC_TEXT:\n',
                                          "        raise ValueError('Unknown public native text key')\n",
                                          '    code = native_locale_code(page)\n',
                                          '    if code not in (1, 2):\n',
                                          "        raise ValueError('Unknown public native locale')\n",
                                          '    return NATIVE_PUBLIC_TEXT[key][code]\n'],
                          'afterLines': ['    if type(key) is not str or key not in '
                                         'NATIVE_PUBLIC_TEXT:\n',
                                         "        raise ValueError('Unknown public native text key')\n",
                                         '    return '
                                         'native_public_text_for_locale(native_locale_code(page), '
                                         'key)\n',
                                         '\n',
                                         '\n',
                                         'def native_public_text_for_locale(code, key):\n',
                                         '    if type(key) is not str or key not in '
                                         'NATIVE_PUBLIC_TEXT:\n',
                                         "        raise ValueError('Unknown public native text key')\n",
                                         '    if type(code) is not int or code not in (1, 2):\n',
                                         "        raise ValueError('Unknown public native locale')\n",
                                         '    return NATIVE_PUBLIC_TEXT[key][code]\n']},
                         {'afterStart': 385,
                          'beforeLines': ['        return until(completed, timeout=60, pump=lambda n: '
                                          'self.page.wait_for_timeout(n*1000))\n',
                                          '\n',
                                          '    def wait_open_failure(self):\n',
                                          '        """실제 DnD의 공개 status/native 오류를 관측하고 소유 modal만 '
                                          '닫는다."""\n',
                                          "        if self.mode != 'native':\n",
                                          "            raise ValueError('Native file-drop failure "
                                          "observation requires native UI')\n",
                                          '        from pywinauto import Desktop\n',
                                          '        def failed():\n',
                                          '            dialogs = [w for w in '
                                          "Desktop(backend='win32').windows(process=self.proc.pid, "
                                          "class_name='#32770') if w.is_visible()]\n",
                                          '            if dialogs:\n',
                                          '                from native_controls import '
                                          'dismiss_error_dialog\n',
                                          '                message = '
                                          'dismiss_error_dialog(self.proc.pid)\n',
                                          "                self.dialogs.append({'type': 'native-error', "
                                          "'message': message})\n",
                                          '            status = '
                                          "self.page.locator('#sb-message').inner_text()\n",
                                          "            return status if '파일 열기 실패' in status or '파일 로드 "
                                          "실패' in status else False\n",
                                          '        return until(failed, timeout=30, pump=lambda n: '
                                          'self.page.wait_for_timeout(n*1000))\n',
                                          '\n'],
                          'afterLines': ['        return until(completed, timeout=60, pump=lambda n: '
                                         'self.page.wait_for_timeout(n*1000))\n',
                                         '\n',
                                         "    def wait_open_failure(self, *, purpose='drop', "
                                         'locale_code=None):\n',
                                         '        """Observe one closed file-error purpose, preserving '
                                         'the existing owned input."""\n',
                                         "        if self.mode != 'native':\n",
                                         "            raise ValueError('Native file-drop failure "
                                         "observation requires native UI')\n",
                                         '        if type(purpose) is not str or purpose not in '
                                         "('open', 'drop'):\n",
                                         "            raise ValueError('Unknown native file-error "
                                         "purpose')\n",
                                         '        if locale_code is not None and (type(locale_code) is '
                                         'not int or locale_code not in (1, 2)):\n',
                                         "            raise ValueError('Unknown pre-input native "
                                         "file-error locale')\n",
                                         "        if purpose == 'open' and locale_code is None:\n",
                                         "            raise ValueError('Native open-error needs its "
                                         "pre-input locale context')\n",
                                         '        from pywinauto import Desktop\n',
                                         '        modal_attempted = modal_dismissed = False\n',
                                         '        def failed():\n',
                                         '            nonlocal modal_attempted, modal_dismissed\n',
                                         '            if modal_attempted and not modal_dismissed:\n',
                                         '                return False  # Keep the original failed '
                                         "attempt as until's last error.\n",
                                         '            dialogs = [w for w in '
                                         "Desktop(backend='win32').windows(process=self.proc.pid, "
                                         "class_name='#32770') if w.is_visible()]\n",
                                         '            if dialogs:\n',
                                         "                if purpose != 'open':\n",
                                         "                    raise RuntimeError('Unexpected native "
                                         "modal in the source no-alert drop path')\n",
                                         '                from native_controls import '
                                         'dismiss_error_dialog\n',
                                         '                if modal_attempted:\n',
                                         "                    raise RuntimeError('Repeated native error "
                                         "modal after its original confirmation')\n",
                                         '                modal_attempted = True\n',
                                         '                message = dismiss_error_dialog(self.proc.pid, '
                                         'locale_code=locale_code, purpose=purpose)\n',
                                         "                self.dialogs.append({'type': 'native-error', "
                                         "'message': message})\n",
                                         '                modal_dismissed = True\n',
                                         '            code = locale_code if locale_code is not None '
                                         'else native_locale_code(self.page)\n',
                                         "            if code == 0 or purpose == 'open' and not "
                                         'modal_dismissed:\n',
                                         '                return False\n',
                                         '            prefix = native_public_text_for_locale(code, '
                                         "'openFailurePrefix' if purpose == 'open' else "
                                         "'dropFailurePrefix')\n",
                                         '            status = '
                                         "self.page.locator('#sb-message').inner_text()\n",
                                         '            return status if status.startswith(prefix) else '
                                         'False\n',
                                         '        return until(failed, timeout=30, pump=lambda n: '
                                         'self.page.wait_for_timeout(n*1000))\n',
                                         '\n']},
                         {'afterStart': 590,
                          'beforeLines': ['            pass\n',
                                          '\n',
                                          '    def acknowledge_native_information(self, message, *, '
                                          'operation=None):\n',
                                          '        """Physically acknowledge an exact informational '
                                          'dialog of this native PID."""\n',
                                          "        if self.mode != 'native' or os.name != 'nt':\n",
                                          "            raise ValueError('Actual Windows information "
                                          "dialog is required')\n",
                                          '        from pywinauto import Desktop, mouse\n',
                                          '        from print_focus import WindowsFocusProbe, '
                                          '_bind_native_print_processes\n'],
                          'afterLines': ['            pass\n',
                                         '\n',
                                         '    def acknowledge_native_information(self, message, *, '
                                         'operation=None, locale_code=None):\n',
                                         '        """Physically acknowledge an exact informational '
                                         'dialog of this native PID."""\n',
                                         "        if self.mode != 'native' or os.name != 'nt':\n",
                                         "            raise ValueError('Actual Windows information "
                                         "dialog is required')\n",
                                         "        information_options = {'operation': operation}\n",
                                         "        if operation == 'file:open-recent-empty':\n",
                                         '            # Bind locale before triggering a native/JS '
                                         'alert; no DOM RPC while it is open.\n',
                                         '            native_public_text_for_locale(locale_code, '
                                         "'noRecentAlert')\n",
                                         "            information_options['locale_code'] = "
                                         'locale_code\n',
                                         '        elif locale_code is not None:\n',
                                         "            raise ValueError('Unknown locale context for "
                                         "native information operation')\n",
                                         '        from pywinauto import Desktop, mouse\n',
                                         '        from print_focus import WindowsFocusProbe, '
                                         '_bind_native_print_processes\n']},
                         {'afterStart': 614,
                          'beforeLines': ['            dialog.set_focus()\n',
                                          '            record = acknowledge_information_dialog(probe, '
                                          'dialog, accessible, self.proc.pid,\n',
                                          '                records[self.proc.pid], message, lambda '
                                          'point: mouse.click(coords=point), operation=operation)\n',
                                          '            def closed():\n',
                                          '                probe.verify_process(self.proc.pid, '
                                          'records[self.proc.pid])\n'],
                          'afterLines': ['            dialog.set_focus()\n',
                                         '            record = acknowledge_information_dialog(probe, '
                                         'dialog, accessible, self.proc.pid,\n',
                                         '                records[self.proc.pid], message, lambda '
                                         'point: mouse.click(coords=point), **information_options)\n',
                                         '            def closed():\n',
                                         '                probe.verify_process(self.proc.pid, '
                                         'records[self.proc.pid])\n']}]},
 'native_controls.py': {'beforeBytes': 21169,
                        'beforeSha256': '61c484a862b80c13bfbbf6b830c8b812c51914e464ac3c879d49580cb739466a',
                        'afterBytes': 21605,
                        'afterSha256': '6a2113f0cbc3afa36ee9e6551795b85159b94bb78a25a95b13b2b96a5909692a',
                        'hunks': [{'afterStart': 147,
                                   'beforeLines': ['\n',
                                                   '\n',
                                                   'def dismiss_error_dialog(pid: int) -> str:\n',
                                                   '    """Read the actual TaskDialog text through its '
                                                   'HWND, then dismiss it physically."""\n',
                                                   '    from pywinauto import Desktop\n',
                                                   "    dialog=bind_dialog(Desktop(backend='win32'), "
                                                   'pid)\n'],
                                   'afterLines': ['\n',
                                                  '\n',
                                                  'def dismiss_error_dialog(pid: int, *, locale_code=1, '
                                                  "purpose='open') -> str:\n",
                                                  '    """Read the actual TaskDialog text through its '
                                                  'HWND, then dismiss it physically."""\n',
                                                  '    from driver import '
                                                  'native_public_text_for_locale\n',
                                                  '    if type(purpose) is not str or purpose != '
                                                  "'open':\n",
                                                  "        raise AssertionError('Unknown source-defined "
                                                  "native error purpose')\n",
                                                  '    prefix = '
                                                  'native_public_text_for_locale(locale_code, '
                                                  "'openErrorAlertPrefix')\n",
                                                  '    from pywinauto import Desktop\n',
                                                  "    dialog=bind_dialog(Desktop(backend='win32'), "
                                                  'pid)\n']},
                                  {'afterStart': 160,
                                   'beforeLines': ["    message='\\n'.join(control.window_text() for "
                                                   'control in '
                                                   "accessible.descendants(control_type='Text')\n",
                                                   '                      if control.window_text())\n',
                                                   "    if '실패' not in message and '오류' not in "
                                                   'message:\n',
                                                   "        raise AssertionError(f'Expected the native "
                                                   "file-open error, got {message!r}')\n",
                                                   '    buttons=[control for control in '
                                                   "dialog.descendants(class_name='Button')\n"],
                                   'afterLines': ["    message='\\n'.join(control.window_text() for "
                                                  'control in '
                                                  "accessible.descendants(control_type='Text')\n",
                                                  '                      if control.window_text())\n',
                                                  '    if not message.startswith(prefix):\n',
                                                  "        raise AssertionError(f'Expected the native "
                                                  "file-open error, got {message!r}')\n",
                                                  '    buttons=[control for control in '
                                                  "dialog.descendants(class_name='Button')\n"]},
                                  {'afterStart': 265,
                                   'beforeLines': ['\n',
                                                   '\n',
                                                   'def information_dialog_binding(probe, dialog, '
                                                   'accessible, pid, process_record, message, *, '
                                                   'expected=None, operation=None):\n',
                                                   '    """Bind one exact public native message and its '
                                                   'actual confirmation point."""\n',
                                                   '    recent_empty = type(operation) is str and '
                                                   "operation == 'file:open-recent-empty'\n",
                                                   '    if operation is not None and not recent_empty '
                                                   "or recent_empty and message != '최근 문서가 없습니다.':\n",
                                                   "        raise AssertionError('Unknown "
                                                   "source-defined native information operation')\n",
                                                   '    probe.verify_process(pid, process_record)\n'],
                                   'afterLines': ['\n',
                                                  '\n',
                                                  'def information_dialog_binding(probe, dialog, '
                                                  'accessible, pid, process_record, message, *, '
                                                  'expected=None, operation=None, locale_code=1):\n',
                                                  '    """Bind one exact public native message and its '
                                                  'actual confirmation point."""\n',
                                                  '    recent_empty = type(operation) is str and '
                                                  "operation == 'file:open-recent-empty'\n",
                                                  '    from driver import '
                                                  'native_public_text_for_locale\n',
                                                  '    if operation is not None and not recent_empty or '
                                                  'recent_empty and message != '
                                                  'native_public_text_for_locale(locale_code, '
                                                  "'noRecentAlert'):\n",
                                                  "        raise AssertionError('Unknown source-defined "
                                                  "native information operation')\n",
                                                  '    probe.verify_process(pid, process_record)\n']},
                                  {'afterStart': 349,
                                   'beforeLines': ['\n',
                                                   '\n',
                                                   'def acknowledge_information_dialog(probe, dialog, '
                                                   'accessible, pid, process_record, message, click, *, '
                                                   'operation=None):\n',
                                                   '    first = information_dialog_binding(probe, '
                                                   'dialog, accessible, pid, process_record, message, '
                                                   'operation=operation)\n',
                                                   '    information_dialog_binding(probe, dialog, '
                                                   'accessible, pid, process_record, message, '
                                                   'expected=first, operation=operation)\n',
                                                   "    click(tuple(first['point']))\n",
                                                   '    return first\n'],
                                   'afterLines': ['\n',
                                                  '\n',
                                                  'def acknowledge_information_dialog(probe, dialog, '
                                                  'accessible, pid, process_record, message, click, *, '
                                                  'operation=None, locale_code=1):\n',
                                                  '    first = information_dialog_binding(probe, '
                                                  'dialog, accessible, pid, process_record, message, '
                                                  'operation=operation, locale_code=locale_code)\n',
                                                  '    information_dialog_binding(probe, dialog, '
                                                  'accessible, pid, process_record, message, '
                                                  'expected=first, operation=operation, '
                                                  'locale_code=locale_code)\n',
                                                  "    click(tuple(first['point']))\n",
                                                  '    return first\n']}]},
 'test_editor.py': {'beforeBytes': 12873,
                    'beforeSha256': '962bf44fd48d2ce47a2807ae45f8ad3607c7b2c2a898f1b714902275552d8783',
                    'afterBytes': 12786,
                    'afterSha256': '42aa8a18ed2498c4370ef0001e422ee75640a84d3fe2d6913c5c07ba58842336',
                    'hunks': [{'afterStart': 8,
                               'beforeLines': ['import xml.etree.ElementTree as ET\n',
                                               'from playwright.sync_api import expect\n',
                                               'from driver import Session, digest, edit, menu, until, '
                                               'primary_modifier, native_public_text\n',
                                               'from hwpx_oracle import inspect_hwpx\n',
                                               'from native_controls import dismiss_error_dialog\n',
                                               '\n',
                                               "FIXTURES=Path(os.environ['E2E_FIXTURES']).resolve()\n"],
                               'afterLines': ['import xml.etree.ElementTree as ET\n',
                                              'from playwright.sync_api import expect\n',
                                              'from driver import Session, digest, edit, menu, until, '
                                              'primary_modifier, native_public_text, '
                                              'native_locale_code\n',
                                              'from hwpx_oracle import inspect_hwpx\n',
                                              '\n',
                                              "FIXTURES=Path(os.environ['E2E_FIXTURES']).resolve()\n"]},
                              {'afterStart': 227,
                               'beforeLines': ['    def '
                                               'test_corrupt_open_leaves_original_document_usable(self):\n',
                                               '        original=digest(self.document)\n',
                                               "        menu(self.page,'file:open')\n",
                                               '        '
                                               "self.session.native_dialog(FIXTURES/'invalid.hwpx')\n",
                                               '        '
                                               'message=dismiss_error_dialog(self.session.proc.pid)\n',
                                               '        '
                                               "self.session.dialogs.append({'type':'native-error','message':message})\n",
                                               '        '
                                               "expect(self.page.locator('#sb-message')).to_contain_text('파일 "
                                               "열기 실패')\n",
                                               '        '
                                               'self.assertEqual(digest(self.document),original)\n',
                                               "        edit(self.page,' AFTER-ERROR ')\n"],
                               'afterLines': ['    def '
                                              'test_corrupt_open_leaves_original_document_usable(self):\n',
                                              '        original=digest(self.document)\n',
                                              '        locale_code=native_locale_code(self.page)\n',
                                              '        self.assertIn(locale_code,(1,2))\n',
                                              "        menu(self.page,'file:open')\n",
                                              '        '
                                              "self.session.native_dialog(FIXTURES/'invalid.hwpx')\n",
                                              '        '
                                              "self.session.wait_open_failure(purpose='open',locale_code=locale_code)\n",
                                              '        '
                                              'self.assertEqual(digest(self.document),original)\n',
                                              "        edit(self.page,' AFTER-ERROR ')\n"]}]},
 'test_supported_features.py': {'beforeBytes': 22249,
                                'beforeSha256': 'f3772e1946df6a78c1882ad7548cdede012b0757297fc484bd9173a59b6d7ef8',
                                'afterBytes': 22574,
                                'afterSha256': '59289771cf2044aae1e0f50cd5f9fbafa81ae9a1385c9beb7a8fd8a682767b3f',
                                'hunks': [{'afterStart': 12,
                                           'beforeLines': ['import subprocess\n',
                                                           'from playwright.sync_api import expect\n',
                                                           'from driver import Session, digest, edit, '
                                                           'menu, primary_modifier, until, '
                                                           'native_public_text\n',
                                                           'from hwpx_oracle import inspect_hwpx\n',
                                                           'from native_architecture import '
                                                           'verify_process\n'],
                                           'afterLines': ['import subprocess\n',
                                                          'from playwright.sync_api import expect\n',
                                                          'from driver import Session, digest, edit, '
                                                          'menu, primary_modifier, until, '
                                                          'native_public_text, native_locale_code, '
                                                          'native_public_text_for_locale\n',
                                                          'from hwpx_oracle import inspect_hwpx\n',
                                                          'from native_architecture import '
                                                          'verify_process\n']},
                                          {'afterStart': 160,
                                           'beforeLines': ['    def recent_paths(self):\n',
                                                           '        self.recent_guard()\n',
                                                           '        menu(self.page, '
                                                           "'file:open-recent')\n",
                                                           '        dialog = '
                                                           "self.page.locator('.recent-documents-dialog')\n"],
                                           'afterLines': ['    def recent_paths(self):\n',
                                                          '        self.recent_guard()\n',
                                                          '        '
                                                          'locale_code=native_locale_code(self.page)\n',
                                                          '        self.assertIn(locale_code,(1,2))\n',
                                                          '        '
                                                          "empty_status=native_public_text_for_locale(locale_code,'noRecent')\n",
                                                          '        '
                                                          "empty_alert=native_public_text_for_locale(locale_code,'noRecentAlert')\n",
                                                          '        menu(self.page, '
                                                          "'file:open-recent')\n",
                                                          '        dialog = '
                                                          "self.page.locator('.recent-documents-dialog')\n"]},
                                          {'afterStart': 169,
                                           'beforeLines': ['            if dialog.is_visible():\n',
                                                           "                return 'list'\n",
                                                           '            if '
                                                           "self.page.locator('#sb-message').inner_text() "
                                                           "== '최근 문서가 없습니다':\n",
                                                           "                return 'empty'\n",
                                                           '            return False\n'],
                                           'afterLines': ['            if dialog.is_visible():\n',
                                                          "                return 'list'\n",
                                                          '            if '
                                                          "self.page.locator('#sb-message').inner_text() "
                                                          '== empty_status:\n',
                                                          "                return 'empty'\n",
                                                          '            return False\n']},
                                          {'afterStart': 177,
                                           'beforeLines': ['            # The status alone cannot '
                                                           'qualify empty: bind and confirm its exact\n',
                                                           '            # native message before '
                                                           'accepting the restart-empty observation.\n',
                                                           '            '
                                                           "self.session.acknowledge_native_information('최근 "
                                                           "문서가 없습니다.', "
                                                           "operation='file:open-recent-empty')\n",
                                                           '            '
                                                           'self.assertEqual(dialog.count(), 0)\n',
                                                           '            return None, []\n'],
                                           'afterLines': ['            # The status alone cannot '
                                                          'qualify empty: bind and confirm its exact\n',
                                                          '            # native message before '
                                                          'accepting the restart-empty observation.\n',
                                                          '            '
                                                          'self.session.acknowledge_native_information(empty_alert, '
                                                          "operation='file:open-recent-empty', "
                                                          'locale_code=locale_code)\n',
                                                          '            self.assertEqual(dialog.count(), '
                                                          '0)\n',
                                                          '            return None, []\n']},
                                          {'afterStart': 341,
                                           'beforeLines': ['        dialog, _ = self.recent_paths()\n',
                                                           '        if dialog is not None:\n',
                                                           "            dialog.get_by_role('button', "
                                                           "name='취소', exact=True).click()\n",
                                                           "        self.checked('owned-inventory')\n",
                                                           '        source = '
                                                           "text_fixture(FIXTURES/'blank.hwpx', "
                                                           "self.folder/'owned-recent.hwpx', "
                                                           "['OWNED-RECENT-MARKER'])\n"],
                                           'afterLines': ['        dialog, _ = self.recent_paths()\n',
                                                          '        if dialog is not None:\n',
                                                          "            dialog.get_by_role('button', "
                                                          "name=native_public_text(self.page,'cancel'), "
                                                          'exact=True).click()\n',
                                                          "        self.checked('owned-inventory')\n",
                                                          '        source = '
                                                          "text_fixture(FIXTURES/'blank.hwpx', "
                                                          "self.folder/'owned-recent.hwpx', "
                                                          "['OWNED-RECENT-MARKER'])\n"]},
                                          {'afterStart': 390,
                                           'beforeLines': ['        before = digest(saved)\n',
                                                           '        '
                                                           'self.session.explorer_drop(invalid)\n',
                                                           '        '
                                                           'self.assertTrue(self.session.wait_open_failure())\n',
                                                           '        self.assertEqual(digest(saved), '
                                                           "before); self.checked('invalid-drop')\n",
                                                           "        edit(self.page, ' "
                                                           "AFTER-INVALID-DROP')\n"],
                                           'afterLines': ['        before = digest(saved)\n',
                                                          '        '
                                                          'self.session.explorer_drop(invalid)\n',
                                                          '        '
                                                          "self.assertTrue(self.session.wait_open_failure(purpose='drop'))\n",
                                                          '        self.assertEqual(digest(saved), '
                                                          "before); self.checked('invalid-drop')\n",
                                                          "        edit(self.page, ' "
                                                          "AFTER-INVALID-DROP')\n"]}]}}

def without_owned_save_edit_readiness(raw):
    begin=b'                # BEGIN OWNED_SAVE_EDIT_READINESS\n'
    end=b'                # END OWNED_SAVE_EDIT_READINESS\n'
    # Remove only the reviewed failure observation. The actual rejected
    # point and both historical readiness guards remain pinned below.
    if (type(raw)is not bytes or len(raw)!=57459
            or hashlib.sha256(raw).hexdigest()!='a4d260f3a41454f7eefa2df10afa70518638e6f26b19a6bb992bd2168039468e'):
        raise ValueError('Owned picker hit diagnostic differs')
    after=(b'                        if hit!=child:\n'
           b'                            if scoped_save:self._record_picker_hit_failure(hit,combo,cancel)\n'
           b"                            raise RuntimeError('Unexpected window covers the filename control')\n")
    before=b"                        if hit!=child:raise RuntimeError('Unexpected window covers the filename control')\n"
    start=b'    def _record_picker_hit_failure(self, hit, combo, cancel):\n'
    stop=b'    def _record_picker_closure_failure(self, dialog, hwnd, button, expected_thread):\n'
    if any(raw.count(part)!=1 for part in (after,start,stop)):
        raise ValueError('Owned picker hit diagnostic boundaries differ')
    raw=raw.replace(after,before,1)
    raw=raw[:raw.index(start)]+raw[raw.index(stop,raw.index(start)):]
    if (type(raw)is bytes and len(raw)==56169
            and hashlib.sha256(raw).hexdigest()=='81d58ea170743c5e3d3a7d5cf80cc84b1bfb986b73e61567030149206be1f31b'):
        # Reverse only the reviewed PDF picker route. The complete Save As
        # postimage and every earlier source guard must still match below.
        for after, before in (
            (b'        self.native_dialog(target, cancel=cancel, pdf_export=True)\n',
             b'        self.native_dialog(target, cancel=cancel)\n'),
            (b'    def native_dialog(self, target: Path|None, *, cancel=False, owner_scope=None, pdf_export=False):\n',
             b'    def native_dialog(self, target: Path|None, *, cancel=False, owner_scope=None):\n'),
            (b'        if pdf_export and (owner_scope is not None or target is None):\n'
             b"            raise ValueError('PDF export requires its own filename dialog')\n",
             b''),
            (b'                if pdf_export:\n'
             b'                    # PDF uses the session picker without a document Save As scope.\n'
             b'                    from print_focus import WindowsFocusProbe\n'
             b'                    pdf_probe=WindowsFocusProbe()\n',
             b''),
            (b'                    if not (scoped_save or pdf_export):return filename_ready()\n'
             b"                    if scoped_save and owner_scope.picker_purpose!='save':\n",
             b'                    if not scoped_save:return filename_ready()\n'
             b"                    if owner_scope.picker_purpose!='save':\n"),
            (b'                        if pdf_export:\n'
             b'                            probe=pdf_probe\n'
             b'                            row=probe.window(hwnd)\n'
             b"                            if (row['pid']!=self.proc.pid or row['tid']!=bound_thread\n"
             b"                                    or row['cls']!='#32770' or row['root']!=hwnd):\n"
             b"                                raise RuntimeError('PDF filename dialog identity changed')\n"
             b'                        else:\n'
             b'                            probe=owner_scope.owner.probe\n'
             b'                            row=owner_scope.bind_dialog(dialog)\n',
             b'                        probe=owner_scope.owner.probe\n'
             b'                        row=owner_scope.bind_dialog(dialog)\n'),
        ):
            if raw.count(after)!=1:
                raise ValueError('Reviewed PDF filename readiness differs')
            raw=raw.replace(after,before,1)
    if (type(raw)is bytes and len(raw)==55296
            and hashlib.sha256(raw).hexdigest()=='4cd2b55f5be7dde5702bde62f66512a90be540e2aa01c785897a07863960e37f'):
        # Reverse only the additional exposure check, then verify the complete
        # previous readiness block and driver against their existing digests.
        for after, before in (
            (b'                exposed=None\n', b''),
            (b'                    nonlocal pinned, exposed\n', b'                    nonlocal pinned\n'),
            (b'                        # A just-created Edit can still disappear during layout.\n'
             b'                        # Require consecutive exposed samples in this same poll\n'
             b'                        # loop before the independent pre-write checks.\n'
             b'                        previous,exposed=exposed,None\n', b''),
            (b'                        exposed=bounds\n'
             b'                        if previous!=exposed:return False\n', b'')):
            if raw.count(after)!=1:
                raise ValueError('Owned Save As exposure check differs')
            raw=raw.replace(after,before,1)
    if (type(raw)is not bytes or len(raw)!=54874
            or hashlib.sha256(raw).hexdigest()!='babd11489a8ef1bec652fd4c528ed611a98ce6249d592b06cdd7b10ac9054c7e'
            or raw.count(begin)!=1 or raw.count(end)!=1):
        raise ValueError('Owned Save As readiness postimage differs')
    start=raw.index(begin);stop=raw.index(end)+len(end)
    if hashlib.sha256(raw[start:stop]).hexdigest()!='0f26c2b7310c83a40aeca1df1683cbc82630b75a701b49caeec77440db600b57':
        raise ValueError('Owned Save As readiness block differs')
    restored=raw[:start]+b'                control=until(filename_ready,timeout=20)\n'+raw[stop:]
    if hashlib.sha256(restored).hexdigest()!='0eb111e342b5093ea5354d104d8ceab6cd04720106f8ba79933fde3b8ce720e4':
        raise ValueError('Owned Save As readiness original differs')
    return restored

def without_reviewed_error_recent_locale(name, raw):
    if name=='driver.py' and type(raw)is bytes and b'# BEGIN OWNED_SAVE_EDIT_READINESS' in raw:
        raw=without_owned_save_edit_readiness(raw)
    if name not in NATIVE_ERROR_RECENT_LOCALE_INVERSE:
        return raw
    row = NATIVE_ERROR_RECENT_LOCALE_INVERSE[name]
    if (type(raw) is bytes and len(raw) == row['beforeBytes']
            and hashlib.sha256(raw).hexdigest() == row['beforeSha256']):
        return raw
    if (type(raw) is not bytes or len(raw) != row['afterBytes']
            or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed native error/recent locale postimage differs')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(row['hunks']):
        start = hunk['afterStart']
        after = [line.encode('utf-8') for line in hunk['afterLines']]
        if raw.count(b''.join(after)) != 1 or lines[start:start+len(after)] != after:
            raise ValueError('Reviewed native error/recent locale hunk differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed native error/recent locale original bytes differ')
    return restored

# Exact additional numeric observation only; all earlier source oracles remain unchanged.
FILENAME_POINT_FOREGROUND_INVERSE = {'native_document_windows.py': {'beforeBytes': 34951,
                                'beforeSha256': 'd801783d9030cb70bc9f9323182f3cc23c70f88b1db42a890c67097e0025046d',
                                'afterBytes': 35392,
                                'afterSha256': '44e6a1da5f4e55fd22c4c9821fddda8ac4b502435c663c4206b15706293844cb',
                                'hunks': [{'afterStart': 367,
                                           'beforeLines': ['        if hit != child or foreground != '
                                                           "row['hwnd']:\n"],
                                           'afterLines': ['        def observed_failure(key, failed):\n',
                                                          '            try:\n',
                                                          '                if _numeric is not None and '
                                                          'type(failed) is bool:\n',
                                                          '                    _numeric[key] = int(not '
                                                          'failed)\n',
                                                          '            except BaseException:\n',
                                                          '                pass\n',
                                                          '            return failed\n',
                                                          "        if (observed_failure('hitMatchesChild', "
                                                          'hit != child)\n',
                                                          '                or '
                                                          "observed_failure('foregroundMatchesDialog', "
                                                          "foreground != row['hwnd'])):\n"]},
                                          {'afterStart': 395,
                                           'beforeLines': ["            try: numeric = {'stageCode': 1, "
                                                           "'knownMask': 0, 'passedMask': 0}\n"],
                                           'afterLines': ["            try: numeric = {'stageCode': 1, "
                                                          "'knownMask': 0, 'passedMask': 0,\n",
                                                          "                            'hitMatchesChild': "
                                                          "-1, 'foregroundMatchesDialog': -1}\n"]}]},
 'native_document_policy.py': {'beforeBytes': 18823,
                               'beforeSha256': '22586b98854f4a174008a93f6481cf34f36278e598e7863251971adddd3417f3',
                               'afterBytes': 19741,
                               'afterSha256': 'c97769f7ea5eb4bb9f94ba294243707511b36873983e5bc5928e921e66c9d572',
                               'hunks': [{'afterStart': 150,
                                          'beforeLines': [],
                                          'afterLines': ['    if (type(numeric) is dict and set(numeric) == '
                                                         "{'stageCode', 'knownMask', 'passedMask',\n",
                                                         "            'hitMatchesChild', "
                                                         "'foregroundMatchesDialog'}):\n",
                                                         '        hit, foreground = '
                                                         "numeric['hitMatchesChild'], "
                                                         "numeric['foregroundMatchesDialog']\n",
                                                         '        if (type(hit) is not int or '
                                                         'type(foreground) is not int\n',
                                                         '                or hit not in (-1, 0, 1) or '
                                                         'foreground not in (-1, 0, 1)):\n',
                                                         '            return None\n',
                                                         '        legacy = '
                                                         'filename_identity_failure_observation(attempt,\n',
                                                         '            {key: numeric[key] for key in '
                                                         "('stageCode', 'knownMask', 'passedMask')})\n",
                                                         "        if (legacy is None or legacy['stageCode'] "
                                                         '< 6 and (hit, foreground) != (-1, -1)\n',
                                                         '                or hit == 0 and foreground != -1\n',
                                                         "                or legacy['stageCode'] == 7 and "
                                                         '(hit == 0 or foreground == 0)):\n',
                                                         '            return None\n',
                                                         "        return {**legacy, 'schemaVersion': 2, "
                                                         "'hitMatchesChild': hit,\n",
                                                         "                'foregroundMatchesDialog': "
                                                         'foreground}\n']}]}}

# BEGIN REVIEWED_FILENAME_POINT_FAILURE_DELTA_V1
FILENAME_POINT_FAILURE_DELTA_INVERSE = {'native_document_policy.py': {'afterBytes': 23147,
                               'afterSha256': 'dcf8524668a96dc73217d40ae33997b9973f3801bbfaa42cc2b7c11f52f6bf5b',
                               'beforeBytes': 19741,
                               'beforeSha256': 'c97769f7ea5eb4bb9f94ba294243707511b36873983e5bc5928e921e66c9d572',
                               'begin': '\n# BEGIN FILENAME_POINT_FAILURE_POLICY_V1\n',
                               'blockBytes': 3406,
                               'blockSha256': 'd19c1189f3dfe0ce6a4649030443c9bcb5f8ce7b43d2a003c33d5d210fba161b',
                               'end': '# END FILENAME_POINT_FAILURE_POLICY_V1\n'},
 'native_document_windows.py': {'afterBytes': 35948,
                                'afterSha256': '8d1f9d93175ca576a9aa5461dae57a837043dced4bf3f5520f19c12173bba76a',
                                'beforeBytes': 35392,
                                'beforeSha256': '44e6a1da5f4e55fd22c4c9821fddda8ac4b502435c663c4206b15706293844cb',
                                'begin': '            # BEGIN FILENAME_POINT_FAILURE_HOOK_V1\n',
                                'blockBytes': 556,
                                'blockSha256': '3747cff251d19891b60e28d14cd5864c64a8ec3bfab72a44ebe282da91666a79',
                                'end': '            # END FILENAME_POINT_FAILURE_HOOK_V1\n'}}

def without_reviewed_filename_point_failure_delta(name, raw):
    """Strict new postimage only; markerless history is not a new-delta proof."""
    if name not in FILENAME_POINT_FAILURE_DELTA_INVERSE:
        return raw
    row = FILENAME_POINT_FAILURE_DELTA_INVERSE[name]
    if (type(raw) is not bytes or len(raw) != row['afterBytes']
            or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed filename point diagnostic postimage differs')
    begin, end = row['begin'].encode('utf-8'), row['end'].encode('utf-8')
    if raw.count(begin) != 1 or raw.count(end) != 1:
        raise ValueError('Reviewed filename point diagnostic markers differ')
    first = raw.index(begin); last = raw.index(end, first) + len(end)
    observed = raw[first:last]
    if len(observed) != row['blockBytes'] or hashlib.sha256(observed).hexdigest() != row['blockSha256']:
        raise ValueError('Reviewed filename point diagnostic block differs')
    restored = raw[:first] + raw[last:]
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed filename point diagnostic Git8a bytes differ')
    return restored

def _normalize_reviewed_filename_point_failure_delta(name, raw):
    if name not in FILENAME_POINT_FAILURE_DELTA_INVERSE:
        return raw
    row = FILENAME_POINT_FAILURE_DELTA_INVERSE[name]
    # Markerless input remains subject to every old exact pre/postimage hash.
    # In particular the bare Git8a image never counts as a new diagnostic proof.
    if type(raw) is bytes and row['begin'].encode('utf-8') not in raw and row['end'].encode('utf-8') not in raw:
        return raw
    return without_reviewed_filename_point_failure_delta(name, raw)
# END REVIEWED_FILENAME_POINT_FAILURE_DELTA_V1

def without_reviewed_filename_point_foreground(name, raw):
    raw = _normalize_reviewed_filename_point_failure_delta(name, raw)
    if name not in FILENAME_POINT_FOREGROUND_INVERSE:
        return raw
    row = FILENAME_POINT_FOREGROUND_INVERSE[name]
    if (type(raw) is bytes and len(raw) == row['beforeBytes']
            and hashlib.sha256(raw).hexdigest() == row['beforeSha256']):
        return raw
    if (type(raw) is not bytes or len(raw) != row['afterBytes']
            or hashlib.sha256(raw).hexdigest() != row['afterSha256']):
        raise ValueError('Reviewed filename point/foreground postimage differs')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(row['hunks']):
        start = hunk['afterStart']; after = [line.encode('utf-8') for line in hunk['afterLines']]
        if raw.count(b''.join(after)) != 1 or lines[start:start+len(after)] != after:
            raise ValueError('Reviewed filename point/foreground hunk differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != row['beforeBytes'] or hashlib.sha256(restored).hexdigest() != row['beforeSha256']:
        raise ValueError('Reviewed filename point/foreground original bytes differ')
    return restored

def current_reviewed_source(name):
    # Normalize current files before legacy tests apply their original mutations.
    return without_reviewed_status_locale(name, without_reviewed_native_pdf_status(name, without_reviewed_new_document_locale(name, without_reviewed_error_recent_locale(name, without_reviewed_filename_point_foreground(name, (E2E / name).read_bytes())))))

# Fixed public a64/V2 source contracts; expected values are never derived from the tested output.
BASE_CLIPBOARD_PREFIX_BYTES = 24779
BASE_CLIPBOARD_PREFIX_SHA256 = '289c753ef727d5973424d34fdbb66d46398bf046a3d9be018949f3d1ab33628d'
BASE_CLIPBOARD_AST_ITEMS = 29
BASE_CLIPBOARD_AST_SHA256 = 'fb493593b5d91d0f0c9d61db09ed0fc9b5ef9de97cdcb034f6c571ad43358208'
BASE_EXTERNAL_CASE_AST_SHA256 = 'cb369a99d64fdbe70747e016855c356e7f59551608776e836cb1054291d67296'
BASE_HTML_METHOD_AST_SHA256 = '6e6cc6abed76189bc539aafb2a80ec99687927a06155fef43d89774d282dd93d'
V2_AST_SHA256 = {'native_clipboard.py': '37fd70f9132bc913f54fa4b21ae4c04ec859f07ea3bd610930dd2feeaf4a003a', 'native_clipboard_cases.py': '032c84041ffde8580ff57051f0d35553a883223ce4c6e17c7a3cba547dade4ac'}
V2_UNCHANGED_FILE_SHA256 = {'driver.py': '97ba96f985037a715cbf0df36782b75bdab4c4829b12583f56f047a846b456a6', 'native_document_windows.py': '167dbe3e619cae05ace7ac142c0cbaf0783d4e9f4a1846efabefcad4ae2cc8c2'}
BASE_SUBSCRIPTIONS = {'driver.py': [('on', 'self.page', 'console'), ('on', 'self.page', 'pageerror'), ('on', 'self.page', 'request'), ('on', 'self.page', 'dialog')], 'native_document_windows.py': [('remove_listener', 'session.page', 'dialog'), ('on', 'session.page', 'dialog'), ('on', 'page', 'console'), ('on', 'page', 'pageerror'), ('on', 'page', 'request'), ('on', 'page', 'dialog')]}

LEGACY_APPEND = {
    'driver.py': {
        'console': "self.messages.append({'type':message.type,'text':message.text})",
        'pageerror': 'self.errors.append(str(error))',
    },
    'native_document_windows.py': {
        'console': "self.session.messages.append({'type':message.type,'text':message.text,'pageKey':key})",
        'pageerror': "self.session.errors.append(f'{key}: {error}')",
    },
}


def without_reviewed_rgb_rows(raw):
    """Reverse only the CF_DIB row-order correction before checking the original pins."""
    bottom_up=b"""    # Older Chromium readers size CF_DIB using its signed height. Supply
    # bottom-up BI_RGB scan lines; CF_DIBV5 keeps the same image top-down.
    stride=width*4
    rows=b''.join(bgra[i:i+stride] for i in range(len(bgra)-stride,-1,-stride))
    return struct.pack('<IiiHHIIiiII',40,width,height,1,32,0,len(rows),3780,3780,0,0)+rows"""
    top_down=b"""    return struct.pack('<IiiHHIIiiII',40,width,-height,1,32,0,len(bgra),3780,3780,0,0)+bytes(bgra)"""
    if raw.count(bottom_up)!=1 or top_down in raw:
        raise ValueError('Unexpected CF_DIB conversion')
    return raw.replace(bottom_up,top_down,1)


def source_tree(name):
    raw=current_reviewed_source(name)
    return ast.parse(without_reviewed_rgb_rows(raw) if name=='native_clipboard.py' else raw)


def ast_shape(value):
    # Iterated semantic fields avoid interpreter-specific ast.dump formatting.
    if isinstance(value, ast.AST):
        return [type(value).__name__, [[key, ast_shape(child)]
            for key, child in ast.iter_fields(value)
            if not (key == 'type_params' and child == [])]]
    if isinstance(value, (list, tuple)): return [ast_shape(child) for child in value]
    if isinstance(value, bytes): return ['bytes', value.hex()]
    if value is Ellipsis: return ['ellipsis']
    return value


def ast_digest(value):
    encoded = json.dumps(ast_shape(value), ensure_ascii=True, allow_nan=False,
        separators=(',', ':')).encode('ascii')
    return hashlib.sha256(encoded).hexdigest()


def same_ast(left, right):
    return ast.dump(left, include_attributes=False) == ast.dump(right, include_attributes=False)


def method(tree, owner, name):
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner)
    return next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)


def calls(tree, name):
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)
        and (isinstance(node.func, ast.Name) and node.func.id == name
             or isinstance(node.func, ast.Attribute) and node.func.attr == name)]


def without_warning_location_sidecar(tree):
    """Remove only the reviewed opt-in delta, then retain the original v2 hash."""
    tree=copy.deepcopy(tree)
    additions={
        '_cb_native_dict':'f9c19d927447cd5d6a3fad201dfd4ddafdd6805f80de4c72d54bfdcb1d0efe44',
        '_cb_cached_warning_location':'06068432bf7f9195b568a907aed87fd70bdae6219052faea49273116282f8506',
        '_cb_record_warning_location':'a4eba77ecd917e830a30e41984ca121b6e0eb8955b22311b16d70c75fb44de26',
        '_cb_write_warning_locations':'f884d96755e3106084bf9b74cc119248db94ef21052293cd31c4132cdcacdf04',
    }
    for name,digest in additions.items():
        matches=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==name]
        assert len(matches)==1 and ast_digest(matches[0])==digest
        tree.body.remove(matches[0])
    for source in ('import sys as _cb_sys','import types as _cb_types'):
        expected=ast.parse(source).body[0]
        matches=[node for node in tree.body if same_ast(node,expected)]
        assert len(matches)==1
        tree.body.remove(matches[0])
    init=method(tree,'ClipboardCallbackObservation','__init__')
    wanted=ast.parse('def f(self,session,page,transport_code,owner,writer,*,clock=time.monotonic,enabled=False,location_writer=None): pass').body[0].args
    assert same_ast(init.args,wanted)
    init.args.kwonlyargs.pop();init.args.kw_defaults.pop()
    for source in reversed(('self._location_writer=location_writer','self._warning_locations=[]')):
        assert same_ast(init.body[-1],ast.parse(source).body[0])
        init.body.pop()
    finalizer=method(tree,'ClipboardCallbackObservation','__exit__')
    writes=[node for node in ast.walk(finalizer) if isinstance(node,ast.FunctionDef) and node.name=='write_packet']
    assert len(writes)==1 and same_ast(writes[0].body[-1],ast.parse('_cb_write_warning_locations(self)').body[0])
    writes[0].body.pop()
    forwards=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='_forward_clipboard_callback']
    assert len(forwards)==1
    expected=ast.parse('if kind==1 and code==19 and sink._location_writer is not None:\n    _cb_record_warning_location(sink,event)').body[0]
    assert same_ast(forwards[0].body[0].body[-1],expected)
    forwards[0].body[0].body.pop()
    return tree


FOCUS_FAILURE_INVERSE_SHA256 = 'd6a4e158807b0f9f501f42bb3f47b42352d6c45584647163cb088d4f7da49f46'
FOCUS_FAILURE_INVERSE_PATH = ROOT / 'tests/fixtures/native-focus-failure-inverse-634247d4.json'


CLOSE_WAIT_INVERSE_PATH = ROOT / 'tests/fixtures/native-close-wait-inverse-20261210.json'
CLOSE_WAIT_INVERSE_SHA256 = '87f0d6c80e805a81aa47b55a6fe9124f99d65d010a642a6b22684cbd292ba53a'
CLOSE_WAIT_PREIMAGE_SHA256 = '4c89b39466c6ab02e374e8cc04a52697f73b22344bca7fb5277777d42c84f57a'

FOCUS_EMULATION_INVERSE_PATH = ROOT / 'tests/fixtures/native-focus-emulation-inverse-20261210.json'
FOCUS_EMULATION_INVERSE_SHA256 = '3516643cf5e0f0e315c9758853537724e75625d2037c0f621eaab5811b844bbc'
FOCUS_EMULATION_PREIMAGE_SHA256 = 'f4d7967617d5dbddad6fd152be9047b212fa6d8d00d6fa62d72c0fd62e9b72ba'

UNSAVED_FAILURE_INVERSE_PATH = ROOT / 'tests/fixtures/native-unsaved-failure-inverse-20261210.json'
UNSAVED_FAILURE_INVERSE_SHA256 = 'ba5a7e0727dcf905fbf625095c18aceb94c3792eb609b2d248475f3267b91af3'
UNSAVED_FAILURE_PREIMAGE_SHA256 = '78d5ef457723a91198084d91fd464d74380065c3cad2df3d68825e0e702c87b3'

FOCUS_SNAPSHOT_INVERSE_PATH = ROOT / 'tests/fixtures/native-focus-snapshot-inverse-20261210.json'
FOCUS_SNAPSHOT_INVERSE_SHA256 = 'd26c8fb3a41f433f3e4f8d86ed7d9ecf90ebbc30342cd13e5d6e007c41d23a34'
FOCUS_SNAPSHOT_PREIMAGE_SHA256 = '3b81c9edc8c3dba5e32164e2ea7c59a36ed0d5bd4cd05b21c09a01367a6cc3e7'

TASKDIALOG_SEMANTICS_INVERSE_PATH = ROOT / 'tests/fixtures/native-taskdialog-semantics-inverse-20261210.json'
TASKDIALOG_SEMANTICS_INVERSE_SHA256 = '62405ff64392c07ef20ab0db64fba0141e742fca12f20af652bfa8d025c1676f'
TASKDIALOG_SEMANTICS_PREIMAGE_SHA256 = '62bfcd00fa9ab8904768b943eb47f4727ed60240a4d33e21f414b4f7a718b7f3'
DIALOG_POINT_FAILURE_INVERSE_PATH = ROOT / 'tests/fixtures/native-dialog-point-failure-inverse-20261211.json'
DIALOG_POINT_FAILURE_INVERSE_SHA256 = '24b6f8712f3da87edc94aa2f1b2fafd11e7f4b55a22b944fb145466f4acbcea1'
DIALOG_POINT_FAILURE_PREIMAGE_SHA256 = '86fc103bc5daf842468709f8a4903a5b984ea9c00c5e746d77c2500e7ce7c14e'
FILENAME_IDENTITY_FAILURE_INVERSE_PATH = ROOT / 'tests/fixtures/native-filename-identity-failure-inverse-20261211.json'
FILENAME_IDENTITY_FAILURE_INVERSE_SHA256 = 'dd20eabebd531a70fb5461bb561a35df7d8aaacded1470a07435952b8a0aa744'
FILENAME_IDENTITY_FAILURE_PREIMAGE_SHA256 = 'a219d55a38e473e4a59a4e5971ebb524da8a8c78209302ec3a481f6cd82e3092'


def reverse_reviewed_document_hunk(name, raw, fixture_path, fixture_sha256, before_sha256):
    """Accept one exact pinned postimage and restore its exact reviewed preimage."""
    if name != 'native_document_windows.py':
        return raw
    if type(raw) is not bytes or not 0 < len(raw) <= 1024*1024:
        raise ValueError('Unreviewed native-document bytes')
    encoded = fixture_path.read_bytes()
    if not 0 < len(encoded) <= 32768 or hashlib.sha256(encoded).hexdigest() != fixture_sha256:
        raise ValueError('Unreviewed focus inverse fixture')
    fixture = json.loads(encoded)
    if (type(fixture) is not dict or set(fixture) != {'schemaVersion','file','beforeBytes','beforeSha256','afterBytes','afterSha256','hunks'}
            or type(fixture['schemaVersion']) is not int or fixture['schemaVersion'] != 1
            or fixture['file'] != name or fixture['beforeSha256'] != before_sha256
            or any(type(fixture[key]) is not int or not 0 < fixture[key] <= 1024*1024 for key in ('beforeBytes','afterBytes'))
            or len(raw) != fixture['afterBytes'] or hashlib.sha256(raw).hexdigest() != fixture['afterSha256']
            or type(fixture['hunks']) is not list or len(fixture['hunks']) != 1):
        raise ValueError('Unreviewed focus inverse context')
    lines = raw.splitlines(keepends=True)
    for hunk in reversed(fixture['hunks']):
        if (type(hunk) is not dict or set(hunk) != {'afterStart','beforeLines','afterLines'}
                or type(hunk['afterStart']) is not int or not 0 <= hunk['afterStart'] <= len(lines)
                or any(type(hunk[key]) is not list or not 0 < len(hunk[key]) <= 128
                       or any(type(line) is not str or len(line) > 4096 for line in hunk[key])
                       for key in ('beforeLines','afterLines'))):
            raise ValueError('Unreviewed focus inverse hunk')
        start = hunk['afterStart']; after = [line.encode('utf-8') for line in hunk['afterLines']]
        if lines[start:start+len(after)] != after:
            raise ValueError('Focus inverse slice differs')
        lines[start:start+len(after)] = [line.encode('utf-8') for line in hunk['beforeLines']]
    restored = b''.join(lines)
    if len(restored) != fixture['beforeBytes'] or hashlib.sha256(restored).hexdigest() != before_sha256:
        raise ValueError('Original v2 byte guard differs')
    return restored


def without_reviewed_focus_failure(name, raw):
    return reverse_reviewed_document_hunk(name, raw, FOCUS_FAILURE_INVERSE_PATH,
        FOCUS_FAILURE_INVERSE_SHA256, V2_UNCHANGED_FILE_SHA256.get(name))


def without_reviewed_close_wait(name, raw):
    return reverse_reviewed_document_hunk(name, raw, CLOSE_WAIT_INVERSE_PATH,
        CLOSE_WAIT_INVERSE_SHA256, CLOSE_WAIT_PREIMAGE_SHA256)


def without_reviewed_focus_emulation(name, raw):
    return reverse_reviewed_document_hunk(name, raw, FOCUS_EMULATION_INVERSE_PATH,
        FOCUS_EMULATION_INVERSE_SHA256, FOCUS_EMULATION_PREIMAGE_SHA256)


def without_reviewed_unsaved_failure(name, raw):
    return reverse_reviewed_document_hunk(name, raw, UNSAVED_FAILURE_INVERSE_PATH,
        UNSAVED_FAILURE_INVERSE_SHA256, UNSAVED_FAILURE_PREIMAGE_SHA256)


def without_reviewed_focus_snapshot(name, raw):
    return reverse_reviewed_document_hunk(name, raw, FOCUS_SNAPSHOT_INVERSE_PATH,
        FOCUS_SNAPSHOT_INVERSE_SHA256, FOCUS_SNAPSHOT_PREIMAGE_SHA256)


def before_focus_snapshot_source():
    return without_reviewed_focus_snapshot('native_document_windows.py',
        before_taskdialog_semantics_source())


def without_reviewed_taskdialog_semantics(name,raw):
    return reverse_reviewed_document_hunk(name,raw,TASKDIALOG_SEMANTICS_INVERSE_PATH,
        TASKDIALOG_SEMANTICS_INVERSE_SHA256,TASKDIALOG_SEMANTICS_PREIMAGE_SHA256)


def before_taskdialog_semantics_source():
    return without_reviewed_taskdialog_semantics('native_document_windows.py',
        before_dialog_point_failure_source())


def without_reviewed_filename_identity_failure(name, raw):
    if name != 'native_document_windows.py':
        return raw
    if type(raw) is bytes and hashlib.sha256(raw).hexdigest() == FILENAME_IDENTITY_FAILURE_PREIMAGE_SHA256:
        return raw  # Preserve the one original newest-inverse postimage.
    return reverse_reviewed_document_hunk(name, raw, FILENAME_IDENTITY_FAILURE_INVERSE_PATH,
        FILENAME_IDENTITY_FAILURE_INVERSE_SHA256, FILENAME_IDENTITY_FAILURE_PREIMAGE_SHA256)


def before_filename_identity_failure_source():
    return without_reviewed_filename_identity_failure('native_document_windows.py',
        current_reviewed_source('native_document_windows.py'))


def without_reviewed_dialog_point_failure(name, raw):
    raw = without_reviewed_filename_identity_failure(name, raw)
    return reverse_reviewed_document_hunk(name, raw, DIALOG_POINT_FAILURE_INVERSE_PATH,
        DIALOG_POINT_FAILURE_INVERSE_SHA256, DIALOG_POINT_FAILURE_PREIMAGE_SHA256)


def before_dialog_point_failure_source():
    return without_reviewed_dialog_point_failure('native_document_windows.py',
        current_reviewed_source('native_document_windows.py'))


def previous_document_source():
    # Legacy inverse tests keep exercising each original pinned postimage.
    return without_reviewed_unsaved_failure('native_document_windows.py', before_focus_snapshot_source())


# Exact failure-only driver addendum; retain every original V2 source byte guard.
INFORMATION_FAILURE_POSTIMAGE_SHA256 = '46b9ab26ab82d0108260136b3e48d13dc3d1d59c30b2d267e8d5598c6590dbed'
NATIVE_CDP_DEFAULTS_INVERSE_PATH = ROOT / 'tests/fixtures/native-cdp-defaults-inverse-20261210.json'
NATIVE_CDP_DEFAULTS_INVERSE_SHA256 = 'a20302ce1d21585891505093c3a70a80257070cfb230ca4d4afe998835ba6400'
NATIVE_CDP_DEFAULTS_PREIMAGE_SHA256 = 'e2a485b528463ab661f89bc46fa0830218a05970fc4a4e36e1229526674c334b'
RECENT_INFORMATION_INVERSE_PATH = ROOT / 'tests/fixtures/native-recent-information-inverse-20261210.json'
RECENT_INFORMATION_INVERSE_SHA256 = 'f87e5b03f3c80f008b0e29a0ebbd8eab3d81cd84430a63ab7da2ab21fdb01fc5'
INFORMATION_FAILURE_ADDITIONS = (
    b'''        except Exception as error:
            self._record_information_button_failure(error)
            raise
''',
    b'''    def _record_information_button_failure(self, error):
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

''',
)


def without_reviewed_native_cdp_defaults(name,raw):
    """Undo only the pinned native CDP keyword; keep all older byte guards."""
    if name!='driver.py':return raw
    encoded=NATIVE_CDP_DEFAULTS_INVERSE_PATH.read_bytes()
    if (type(raw)is not bytes or not 0<len(raw)<=1024*1024 or not 0<len(encoded)<=32768
            or hashlib.sha256(encoded).hexdigest()!=NATIVE_CDP_DEFAULTS_INVERSE_SHA256):
        raise ValueError('Unreviewed native CDP inverse')
    row=json.loads(encoded)
    if (type(row)is not dict or set(row)!={'schemaVersion','file','beforeBytes','beforeSha256','afterBytes','afterSha256','hunks'}
            or type(row['schemaVersion'])is not int or row['schemaVersion']!=1 or row['file']!='driver.py'
            or row['beforeSha256']!=NATIVE_CDP_DEFAULTS_PREIMAGE_SHA256
            or any(type(row[key])is not int or not 0<row[key]<=1024*1024 for key in ('beforeBytes','afterBytes'))
            or len(raw)!=row['afterBytes'] or hashlib.sha256(raw).hexdigest()!=row['afterSha256']
            or type(row['hunks'])is not list or len(row['hunks'])!=1):
        raise ValueError('Unreviewed native CDP context')
    hunk=row['hunks'][0]
    before=b'                self.browser=self.pw.chromium.connect_over_cdp(endpoint)\n'
    after=b'                self.browser=self.pw.chromium.connect_over_cdp(endpoint,no_defaults=True)\n'
    if (type(hunk)is not dict or set(hunk)!={'afterStart','beforeLines','afterLines'}
            or type(hunk['afterStart'])is not int or hunk['afterStart']!=91
            or hunk['beforeLines']!=[before.decode()] or hunk['afterLines']!=[after.decode()]):
        raise ValueError('Unreviewed native CDP keyword hunk')
    lines=raw.splitlines(keepends=True)
    if raw.count(after)!=1 or lines[91:92]!=[after]:raise ValueError('Native CDP inverse slice differs')
    lines[91:92]=[before];restored=b''.join(lines)
    if len(restored)!=row['beforeBytes'] or hashlib.sha256(restored).hexdigest()!=NATIVE_CDP_DEFAULTS_PREIMAGE_SHA256:
        raise ValueError('Original native CDP source differs')
    return restored


def before_native_cdp_defaults_source():
    return without_reviewed_native_cdp_defaults('driver.py',current_reviewed_source('driver.py'))


def without_reviewed_recent_information(name,raw):
    """Undo only the one pinned driver operation/semantic addendum."""
    if name!='driver.py':return raw
    encoded=RECENT_INFORMATION_INVERSE_PATH.read_bytes()
    if (type(raw)is not bytes or not 0<len(raw)<=1024*1024 or not 0<len(encoded)<=32768
            or hashlib.sha256(encoded).hexdigest()!=RECENT_INFORMATION_INVERSE_SHA256):
        raise ValueError('Unreviewed recent-information inverse')
    row=json.loads(encoded)
    if (type(row)is not dict or set(row)!={'schemaVersion','file','beforeBytes','beforeSha256','afterBytes','afterSha256','hunks'}
            or type(row['schemaVersion'])is not int or row['schemaVersion']!=1 or row['file']!='driver.py'
            or row['beforeSha256']!=INFORMATION_FAILURE_POSTIMAGE_SHA256
            or any(type(row[key])is not int or not 0<row[key]<=1024*1024 for key in ('beforeBytes','afterBytes'))
            or len(raw)!=row['afterBytes'] or hashlib.sha256(raw).hexdigest()!=row['afterSha256']
            or type(row['hunks'])is not list or len(row['hunks'])!=1):
        raise ValueError('Unreviewed recent-information context')
    hunk=row['hunks'][0];lines=raw.splitlines(keepends=True)
    if (type(hunk)is not dict or set(hunk)!={'afterStart','beforeLines','afterLines'}
            or type(hunk['afterStart'])is not int or not 0<=hunk['afterStart']<=len(lines)
            or any(type(hunk[key])is not list or not 0<len(hunk[key])<=128
                or any(type(line)is not str or len(line)>4096 for line in hunk[key]) for key in ('beforeLines','afterLines'))):
        raise ValueError('Unreviewed recent-information hunk')
    start=hunk['afterStart'];after=[line.encode() for line in hunk['afterLines']]
    if lines[start:start+len(after)]!=after:raise ValueError('Recent-information inverse slice differs')
    lines[start:start+len(after)]=[line.encode() for line in hunk['beforeLines']]
    restored=b''.join(lines)
    if len(restored)!=row['beforeBytes'] or hashlib.sha256(restored).hexdigest()!=INFORMATION_FAILURE_POSTIMAGE_SHA256:
        raise ValueError('Original information-failure postimage differs')
    return restored


def before_recent_information_source():
    return without_reviewed_recent_information('driver.py',before_native_cdp_defaults_source())


def without_reviewed_information_failure(name, raw):
    """Inverse only one pinned catch and recorder; never modify successful flow."""
    if name != 'driver.py':return raw
    if (type(raw)is not bytes or not 0<len(raw)<=1024*1024
            or hashlib.sha256(raw).hexdigest()!=INFORMATION_FAILURE_POSTIMAGE_SHA256):
        raise ValueError('Unreviewed information diagnostic postimage')
    for block in INFORMATION_FAILURE_ADDITIONS:
        if raw.count(block)!=1:raise ValueError('Information diagnostic slice differs')
        raw=raw.replace(block,b'',1)
    if hashlib.sha256(raw).hexdigest()!=V2_UNCHANGED_FILE_SHA256['driver.py']:
        raise ValueError('Original driver V2 byte guard differs')
    return raw


def _without_previous_document_changes(name, raw):
    raw=without_reviewed_information_failure(name,raw)
    return without_reviewed_focus_failure(name,
        without_reviewed_close_wait(name, without_reviewed_focus_emulation(name, raw)))


def without_pre_snapshot_document_changes(name, raw):
    return _without_previous_document_changes(name, without_reviewed_unsaved_failure(name, raw))


def without_reviewed_document_changes(name, raw):
    raw=without_reviewed_dialog_point_failure(name,raw)
    raw=without_reviewed_native_cdp_defaults(name,raw)
    raw=without_reviewed_recent_information(name,raw)
    return without_pre_snapshot_document_changes(name, without_reviewed_focus_snapshot(name,
        without_reviewed_taskdialog_semantics(name,raw)))


def actual_wait_fragment():
    current = method(source_tree('native_clipboard_cases.py'), 'NativeClipboardCases', '_external_case')
    wrapper = next(node for node in ast.walk(current) if isinstance(node, ast.With)
        and len(node.items) == 1 and isinstance(node.items[0].context_expr, ast.Name)
        and node.items[0].context_expr.id == 'observation')
    first = next(index for index, node in enumerate(wrapper.body) if calls(node, 'begin_wait'))
    last = next(index for index in range(first, len(wrapper.body)) if isinstance(wrapper.body[index], ast.Try))
    arguments = ast.arguments(posonlyargs=[], args=[ast.arg(arg='self'), ast.arg(arg='observation')],
        kwonlyargs=[], kw_defaults=[], defaults=[])
    function = ast.FunctionDef(name='actual_wait', args=arguments,
        body=copy.deepcopy(wrapper.body[first:last+1]), decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    namespace = {}
    exec(compile(module, '<public-candidate-wait-fragment>', 'exec'), namespace)
    return namespace['actual_wait']


def primary_capture_try(node):
    if not isinstance(node, ast.Try) or node.orelse or len(node.handlers) != 1 or len(node.finalbody) != 1:
        return False
    handler = node.handlers[0]
    expected_handler = ast.parse('try:\n pass\nexcept BaseException as wait_error:\n wait_primary=wait_error\n raise').body[0].handlers[0]
    expected_final = ast.parse('observation.end_wait(primary=wait_primary)').body[0]
    return same_ast(handler, expected_handler) and same_ast(node.finalbody[0], expected_final)


def subscribed(tree):
    values = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute) and node.func.attr in ('on', 'remove_listener')]
    return sorted(values, key=lambda node: (node.lineno, node.col_offset))


class StripObservation(ast.NodeTransformer):
    def statements(self, body):
        output = []
        for child in body:
            value = self.visit(child)
            if type(value) is list: output.extend(value)
            elif value is not None: output.append(value)
        return output

    def visit_Assign(self, node):
        if any(isinstance(target, ast.Name) and target.id == 'observation' for target in node.targets):
            return None
        if same_ast(node, ast.parse('wait_primary=None').body[0]):
            return None
        return self.generic_visit(node)

    def visit_Expr(self, node):
        value = node.value
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Name) and value.func.value.id == 'observation'
                and value.func.attr in ('begin_wait', 'end_wait')):
            return None
        return self.generic_visit(node)

    def visit_With(self, node):
        if len(node.items) == 1 and isinstance(node.items[0].context_expr, ast.Name) and node.items[0].context_expr.id == 'observation':
            return self.statements(node.body)
        return self.generic_visit(node)

    def visit_Try(self, node):
        if primary_capture_try(node):
            return self.statements(node.body)
        return self.generic_visit(node)


class SourceContractTests(unittest.TestCase):
    def forwarding(self, name, owner, function, session_expression, page_expression):
        candidate = source_tree(name)
        current = method(candidate, owner, function)
        imported = {alias.name for node in candidate.body if isinstance(node, ast.ImportFrom)
            and node.module == 'native_clipboard' for alias in node.names if alias.asname is None}
        self.assertTrue({'forward_clipboard_console', 'forward_clipboard_pageerror'} <= imported)
        for event, parameter, forward in (('console', 'message', 'forward_clipboard_console'),
                                           ('pageerror', 'error', 'forward_clipboard_pageerror')):
            handler_name = 'clipboard_' + ('console' if event == 'console' else 'pageerror') + '_handler'
            handlers = [node for node in ast.walk(current) if isinstance(node, ast.FunctionDef) and node.name == handler_name]
            self.assertTrue(len(handlers) == 1)
            handler = handlers[0]
            self.assertTrue([arg.arg for arg in handler.args.args] == [parameter, 'bound_page']
                and len(handler.args.defaults) == 1
                and same_ast(handler.args.defaults[0], ast.parse(page_expression, mode='eval').body))
            self.assertTrue(len(handler.body) == 2
                and same_ast(handler.body[0], ast.parse(LEGACY_APPEND[name][event]).body[0]))
            expected = ast.parse(forward + '(' + session_expression + ',bound_page,' + parameter + ')').body[0]
            self.assertTrue(same_ast(handler.body[1], expected))
            registrations = [node for node in subscribed(current)
                if node.func.attr == 'on' and isinstance(node.args[0], ast.Constant) and node.args[0].value == event]
            self.assertTrue(len(registrations) == 1 and isinstance(registrations[0].args[1], ast.Name)
                and registrations[0].args[1].id == handler_name)

    def test_rgb_inverse_rejects_changed_header_or_scan_order(self):
        raw=SOURCE.read_bytes()
        for part in (b'stride=width*4',b'len(bgra)-stride,-1,-stride',b'40,width,height,1,32,0,len(rows)'):
            self.assertEqual(raw.count(part),1)
            with self.assertRaises(ValueError):
                without_reviewed_rgb_rows(raw.replace(part,b'',1))

    def test_helper_is_append_only_without_subscription_or_private_payload_access(self):
        raw = without_reviewed_rgb_rows((E2E / 'native_clipboard.py').read_bytes())
        self.assertTrue(len(raw) >= BASE_CLIPBOARD_PREFIX_BYTES
            and hashlib.sha256(raw[:BASE_CLIPBOARD_PREFIX_BYTES]).hexdigest() == BASE_CLIPBOARD_PREFIX_SHA256)
        candidate = source_tree('native_clipboard.py')
        prefix = ast.Module(body=candidate.body[:BASE_CLIPBOARD_AST_ITEMS], type_ignores=[])
        self.assertTrue(ast_digest(prefix) == BASE_CLIPBOARD_AST_SHA256)
        addition = ast.Module(body=candidate.body[BASE_CLIPBOARD_AST_ITEMS:], type_ignores=[])
        forbidden = {'on', 'remove_listener', 'once', 'evaluate', 'evaluate_handle', 'new_cdp_session',
                     'send', 'environ', 'text', 'args', 'location', 'message', 'stack'}
        self.assertTrue(not any(isinstance(node, ast.Attribute) and node.attr in forbidden for node in ast.walk(addition)))
        self.assertTrue(not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ('str', 'repr', 'eval', 'exec') for node in ast.walk(addition)))

    def test_original_subscription_count_and_order_are_unchanged(self):
        for name, expected in BASE_SUBSCRIPTIONS.items():
            actual = subscribed(source_tree(name))
            self.assertTrue(len(actual) == len(expected))
            for node, (operation, receiver, event) in zip(actual, expected):
                self.assertTrue(node.func.attr == operation
                    and same_ast(node.func.value, ast.parse(receiver, mode='eval').body)
                    and same_ast(node.args[0], ast.Constant(value=event)))

    def test_driver_forwards_after_original_append_and_initializes_own_slot(self):
        current = method(source_tree('driver.py'), 'Session', '__init__')
        slots = [node for node in ast.walk(current) if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Attribute) and target.attr == '_clipboard_callback_sink'
                    and isinstance(target.value, ast.Name) and target.value.id == 'self' for target in node.targets)]
        self.assertTrue(len(slots) == 1 and isinstance(slots[0].value, ast.Constant) and slots[0].value.value is None)
        self.forwarding('driver.py', 'Session', '__init__', 'self', 'self.page')

    def test_new_document_forwards_after_original_append_with_bound_page(self):
        self.forwarding('native_document_windows.py', 'OwnedDocumentWindows', 'new', 'self.session', 'page')

    def test_runtime_optin_changes_only_exact_signature_enabled_and_bitmap_keyword(self):
        normalized = copy.deepcopy(source_tree('native_clipboard_cases.py'))
        function = method(normalized, 'NativeClipboardCases', '_external_case')
        new_args = ast.parse('def f(self,kind,transport,*,observe_callbacks=False): pass').body[0].args
        self.assertTrue(same_ast(function.args, new_args))
        function.args = ast.parse('def f(self,kind,transport): pass').body[0].args
        constructors = calls(function, 'ClipboardCallbackObservation')
        self.assertTrue(len(constructors) == 1)
        enabled = next(item for item in constructors[0].keywords if item.arg == 'enabled')
        new_enabled = ast.parse("kind=='bitmap' and observe_callbacks is True and current.page is self.page", mode='eval').body
        self.assertTrue(same_ast(enabled.value, new_enabled))
        enabled.value = ast.parse("kind=='bitmap' and getattr(self,'observe_clipboard_callbacks',False)is True and current.page is self.page", mode='eval').body
        locations=[item for item in constructors[0].keywords if item.arg=='location_writer']
        wanted_location=ast.parse("lambda packet:self._native_input_receipt(f'{kind}-{transport}-warning-location.numeric.json',packet)",mode='eval').body
        self.assertTrue(len(locations)==1 and same_ast(locations[0].value,wanted_location))
        constructors[0].keywords.remove(locations[0])
        bitmap = method(normalized, 'NativeClipboardCases', 'test_supported_external_os_bitmap_menu_keyboard_atomic_roundtrip')
        invocations = calls(bitmap, '_external_case')
        wanted = ast.parse("self._external_case('bitmap',transport,observe_callbacks=True)", mode='eval').body
        self.assertTrue(len(invocations) == 1 and same_ast(invocations[0], wanted))
        invocations[0].keywords = []
        self.assertTrue(ast_digest(normalized) == V2_AST_SHA256['native_clipboard_cases.py'])
        html = method(source_tree('native_clipboard_cases.py'), 'NativeClipboardCases',
            'test_supported_external_os_html_menu_keyboard_atomic_roundtrip')
        self.assertTrue(ast_digest(html) == BASE_HTML_METHOD_AST_SHA256)
        for name, expected_sha in V2_UNCHANGED_FILE_SHA256.items():
            self.assertTrue(hashlib.sha256(without_reviewed_document_changes(name, current_reviewed_source(name))).hexdigest() == expected_sha)
        normalized_helper = without_warning_location_sidecar(source_tree('native_clipboard.py'))
        init = method(normalized_helper, 'ClipboardCallbackObservation', '__init__')
        index = next(i for i, argument in enumerate(init.args.kwonlyargs) if argument.arg == 'enabled')
        self.assertTrue(isinstance(init.args.kw_defaults[index], ast.Constant)
            and init.args.kw_defaults[index].value is False)
        init.args.kw_defaults[index] = ast.Constant(value=True)
        self.assertTrue(ast_digest(normalized_helper) == V2_AST_SHA256['native_clipboard.py'])

    def test_actual_bitmap_and_html_methods_select_only_bitmap_observation(self):
        class Context:
            def __enter__(self): return self
            def __exit__(self, *_): return False
        class Receiver:
            def __init__(self): self.rows = []
            def subTest(self, **_): return Context()
            def _external_case(self, *arguments, **keywords): self.rows.append((arguments, keywords))
        observed = {}
        tree = source_tree('native_clipboard_cases.py')
        for kind in ('bitmap', 'html'):
            name = 'test_supported_external_os_' + kind + '_menu_keyboard_atomic_roundtrip'
            function = copy.deepcopy(method(tree, 'NativeClipboardCases', name))
            module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
            namespace = {}
            exec(compile(module, '<public-candidate-transport-test>', 'exec'), namespace)
            receiver = Receiver(); namespace[name](receiver)
            observed[kind] = receiver.rows
        self.assertTrue(observed['bitmap'] == [
            (('bitmap', 'menu'), {'observe_callbacks': True}),
            (('bitmap', 'keyboard'), {'observe_callbacks': True})])
        self.assertTrue(observed['html'] == [(('html', 'menu'), {}), (('html', 'keyboard'), {})])


    def test_external_case_observer_preserves_original_input_wait_and_saved_oracles(self):
        tree = source_tree('native_clipboard_cases.py')
        current = method(tree, 'NativeClipboardCases', '_external_case')
        wanted_args = ast.parse('def f(self,kind,transport,*,observe_callbacks=False): pass').body[0].args
        self.assertTrue(same_ast(current.args, wanted_args))
        imported = {alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
            and node.module == 'native_clipboard' for alias in node.names if alias.asname is None}
        self.assertTrue('ClipboardCallbackObservation' in imported)
        constructors = calls(current, 'ClipboardCallbackObservation')
        self.assertTrue(len(constructors) == 1)
        enabled = [item.value for item in constructors[0].keywords if item.arg == 'enabled']
        wanted = ast.parse("kind=='bitmap' and observe_callbacks is True and current.page is self.page", mode='eval').body
        self.assertTrue(len(enabled) == 1 and same_ast(enabled[0], wanted))
        wrappers = [node for node in ast.walk(current) if isinstance(node, ast.With)
            and len(node.items) == 1 and isinstance(node.items[0].context_expr, ast.Name)
            and node.items[0].context_expr.id == 'observation']
        self.assertTrue(len(wrappers) == 1)
        wrapper = wrappers[0]
        self.assertTrue(len(calls(wrapper, 'begin_wait')) == len(calls(wrapper, 'end_wait')) == 1
            and len(calls(wrapper, 'wait_for_function')) == 1 and not calls(wrapper, '_clipboard_save_as'))
        tries = [node for node in wrapper.body if isinstance(node, ast.Try)]
        self.assertTrue(len(tries) == 1 and primary_capture_try(tries[0]))
        preceding = wrapper.body[wrapper.body.index(tries[0])-1]
        self.assertTrue(same_ast(preceding, ast.parse('wait_primary=None').body[0]))
        original_wait = ast.parse('self.page.wait_for_function(\'document.title.startsWith("• ")\',timeout=30000)', mode='eval').body
        self.assertTrue(same_ast(calls(tries[0], 'wait_for_function')[0], original_wait))
        self.assertTrue(any(calls(node, 'begin_wait') for node in wrapper.body[:wrapper.body.index(tries[0])]))
        parents = [node for node in ast.walk(current) if hasattr(node, 'body') and type(node.body) is list and wrapper in node.body]
        self.assertTrue(len(parents) == 1)
        siblings = parents[0].body
        self.assertTrue(wrapper is not siblings[-1] and len(calls(siblings[siblings.index(wrapper)+1], '_clipboard_save_as')) == 1)
        stripped = StripObservation().visit(copy.deepcopy(current))
        stripped.args = ast.parse('def f(self,kind,transport): pass').body[0].args
        self.assertTrue(ast_digest(stripped) == BASE_EXTERNAL_CASE_AST_SHA256)




class ReviewedFocusEmulationInverseTests(unittest.TestCase):
    def test_exact_hunk_restores_previous_source_then_original_v2_bytes(self):
        raw = previous_document_source()
        restored = without_reviewed_focus_emulation('native_document_windows.py', raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),
            'f4d7967617d5dbddad6fd152be9047b212fa6d8d00d6fa62d72c0fd62e9b72ba')
        original = _without_previous_document_changes('native_document_windows.py', raw)
        self.assertEqual(hashlib.sha256(original).hexdigest(),
            '167dbe3e619cae05ace7ac142c0cbaf0783d4e9f4a1846efabefcad4ae2cc8c2')
        fixture = json.loads(FOCUS_EMULATION_INVERSE_PATH.read_bytes())
        self.assertEqual(len(fixture['hunks']), 1)
        self.assertEqual(CLOSE_WAIT_INVERSE_SHA256,
            '87f0d6c80e805a81aa47b55a6fe9124f99d65d010a642a6b22684cbd292ba53a')

    def test_target_command_cleanup_and_original_duplicate_guard_mutations_reject(self):
        raw = previous_document_source()
        for before, after in (
                (b'context.new_cdp_session(page)', b'context.new_cdp_session(self.session.page)'),
                (b"cdp.send('Emulation.setFocusEmulationEnabled', {'enabled': False})",
                 b"cdp.send('Emulation.setFocusEmulationEnabled', {'enabled': True})"),
                (b'        cdp.detach()\n        self.pages[key]', b'        self.pages[key]'),
                (b'            except BaseException: pass\n            raise',
                 b'            except BaseException: pass\n            pass'),
                (b"if key in self.pages or row['hwnd'] in self.windows:",
                 b"if key in self.pages and row['hwnd'] in self.windows:")):
            with self.subTest(size=len(before)):
                self.assertEqual(raw.count(before), 1)
                with self.assertRaises(ValueError):
                    _without_previous_document_changes('native_document_windows.py', raw.replace(before, after, 1))

    def test_missing_duplicate_or_unreviewed_bytes_cannot_bypass_the_chain(self):
        raw = previous_document_source()
        restored = without_reviewed_focus_emulation('native_document_windows.py', raw)
        fixture = json.loads(FOCUS_EMULATION_INVERSE_PATH.read_bytes())
        block = ''.join(fixture['hunks'][0]['afterLines']).encode()
        self.assertEqual(raw.count(block), 1)
        for changed in (restored, raw.replace(block, block+block, 1), raw+b'\n'):
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                _without_previous_document_changes('native_document_windows.py', changed)

    def test_changed_fixture_cannot_supply_a_different_inverse(self):
        from unittest import mock
        raw = previous_document_source()
        encoded = FOCUS_EMULATION_INVERSE_PATH.read_bytes()
        fixture = json.loads(encoded)
        fixture['hunks'][0]['beforeLines'] = ['pass\n']
        actual_read = Path.read_bytes
        for changed in (encoded+b' ', json.dumps(fixture).encode()):
            def read(path): return changed if path == FOCUS_EMULATION_INVERSE_PATH else actual_read(path)
            with self.subTest(size=len(changed)), mock.patch.object(Path, 'read_bytes', read):
                with self.assertRaises(ValueError): _without_previous_document_changes('native_document_windows.py', raw)

    def test_exact_preimage_and_one_hunk_are_required_even_with_a_candidate_digest(self):
        from unittest import mock
        raw = previous_document_source()
        original = json.loads(FOCUS_EMULATION_INVERSE_PATH.read_bytes())
        variants = []
        for change in ('preimage', 'hunk', 'position', 'scope', 'extra'):
            fixture = copy.deepcopy(original)
            if change == 'preimage': fixture['hunks'][0]['beforeLines'] = ['pass\n']
            elif change == 'hunk': fixture['hunks'].append(copy.deepcopy(fixture['hunks'][0]))
            elif change == 'position': fixture['hunks'][0]['afterStart'] += 1
            elif change == 'scope': fixture['file'] = 'driver.py'
            else: fixture['unreviewed'] = True
            variants.append(json.dumps(fixture).encode())
        for changed in variants:
            with self.subTest(size=len(changed)), mock.patch.object(Path, 'read_bytes', return_value=changed):
                with self.assertRaises(ValueError):
                    reverse_reviewed_document_hunk('native_document_windows.py', raw, FOCUS_EMULATION_INVERSE_PATH,
                        hashlib.sha256(changed).hexdigest(), FOCUS_EMULATION_PREIMAGE_SHA256)


class ReviewedCloseWaitInverseTests(unittest.TestCase):
    def test_exact_close_change_restores_the_previous_guard_and_original_v2_bytes(self):
        raw = previous_document_source()
        prior = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', raw))
        self.assertEqual(hashlib.sha256(prior).hexdigest(), CLOSE_WAIT_PREIMAGE_SHA256)
        original = _without_previous_document_changes('native_document_windows.py', raw)
        self.assertEqual(hashlib.sha256(original).hexdigest(),
            '167dbe3e619cae05ace7ac142c0cbaf0783d4e9f4a1846efabefcad4ae2cc8c2')
        self.assertEqual(FOCUS_FAILURE_INVERSE_SHA256,
            'd6a4e158807b0f9f501f42bb3f47b42352d6c45584647163cb088d4f7da49f46')

    def test_budget_native_and_page_guards_and_unreviewed_bytes_cannot_change(self):
        raw = previous_document_source()
        for before, after in ((b'deadline = time.monotonic() + 30', b'deadline = time.monotonic() + 31'),
                (b'IsWindow(self.hwnd) and self.page.is_closed()', b'IsWindow(self.hwnd) or self.page.is_closed()'),
                (b"self.page.wait_for_event('close', timeout=remaining() * 1000)", b'pass'),
                (b'remaining()  # A late event', b'None  # A late event')):
            with self.subTest():
                self.assertEqual(raw.count(before), 1)
                with self.assertRaises(ValueError):
                    _without_previous_document_changes('native_document_windows.py', raw.replace(before, after, 1))
        with self.assertRaises(ValueError): _without_previous_document_changes('native_document_windows.py', raw+b'\n')

    def test_missing_or_duplicate_close_change_cannot_bypass_the_chain(self):
        raw = previous_document_source()
        prior = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', raw))
        with self.assertRaises(ValueError): _without_previous_document_changes('native_document_windows.py', prior)
        fixture = json.loads(CLOSE_WAIT_INVERSE_PATH.read_bytes())
        block = ''.join(fixture['hunks'][0]['afterLines']).encode('utf-8')
        self.assertEqual(raw.count(block), 1)
        with self.assertRaises(ValueError):
            _without_previous_document_changes('native_document_windows.py', raw.replace(block, block+block, 1))

    def test_changed_inverse_cannot_admit_a_different_function_or_preimage(self):
        from unittest import mock
        raw = previous_document_source()
        encoded = CLOSE_WAIT_INVERSE_PATH.read_bytes()
        fixture = json.loads(encoded);fixture['hunks'][0]['beforeLines'] = ['pass\n']
        actual_read = Path.read_bytes
        for changed in (encoded+b' ', json.dumps(fixture).encode('utf-8')):
            def read(path): return changed if path == CLOSE_WAIT_INVERSE_PATH else actual_read(path)
            with self.subTest(), mock.patch.object(Path, 'read_bytes', read):
                with self.assertRaises(ValueError): _without_previous_document_changes('native_document_windows.py', raw)



class ReviewedInformationFailureInverseTests(unittest.TestCase):
    def test_exact_diagnostic_addendum_restores_original_driver_v2_bytes(self):
        raw=before_recent_information_source()
        restored=without_reviewed_information_failure('driver.py',raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),V2_UNCHANGED_FILE_SHA256['driver.py'])
        self.assertEqual(without_reviewed_document_changes('driver.py',current_reviewed_source('driver.py')),restored)
        self.assertNotEqual(raw,restored)
        for block in INFORMATION_FAILURE_ADDITIONS:self.assertEqual(raw.count(block),1)

    def test_missing_duplicate_mutated_addendum_or_original_success_gate_rejected(self):
        raw=before_recent_information_source()
        for block in INFORMATION_FAILURE_ADDITIONS:
            for changed in (raw.replace(block,b'',1),raw.replace(block,block+block,1)):
                with self.subTest(change=len(changed)),self.assertRaises(ValueError):
                    without_reviewed_information_failure('driver.py',changed)
        for before,after in ((b'self._record_information_button_failure(error)',b'self._record_information_button_failure(None)'),
                (b"target.open('xb')",b"target.open('wb')"),
                (b'            raise\n        finally:\n            probe.close()',b'            return {}\n        finally:\n            probe.close()'),
                (b"record['sameOwnedDialogClosed'] = True",b"record['sameOwnedDialogClosed'] = False")):
            self.assertEqual(raw.count(before),1)
            with self.subTest(change=before),self.assertRaises(ValueError):
                without_reviewed_information_failure('driver.py',raw.replace(before,after,1))
        with self.assertRaises(ValueError):without_reviewed_information_failure('driver.py',raw+b'\n')

    def test_exact_blocks_and_original_guard_still_apply_with_a_candidate_postimage_digest(self):
        from unittest import mock
        raw=before_recent_information_source()
        changes=[raw.replace(block,block+block,1) for block in INFORMATION_FAILURE_ADDITIONS]
        changes.append(raw.replace(b"record['sameOwnedDialogClosed'] = True",b"record['sameOwnedDialogClosed'] = False",1))
        for changed in changes:
            with self.subTest(size=len(changed)),mock.patch(__name__+'.INFORMATION_FAILURE_POSTIMAGE_SHA256',hashlib.sha256(changed).hexdigest()):
                with self.assertRaises(ValueError):without_reviewed_information_failure('driver.py',changed)

    def test_information_inverse_does_not_change_other_reviewed_source_routes(self):
        raw=current_reviewed_source('native_document_windows.py')
        self.assertIs(without_reviewed_information_failure('native_document_windows.py',raw),raw)
        restored=without_reviewed_document_changes('native_document_windows.py',raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])


class ReviewedFocusInverseTests(unittest.TestCase):
    def test_reviewed_postimage_restores_original_v2_bytes(self):
        raw = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', previous_document_source()))
        restored = without_reviewed_focus_failure('native_document_windows.py',raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])
        self.assertNotEqual(raw,restored)
        self.assertEqual(V2_UNCHANGED_FILE_SHA256,{'driver.py':'97ba96f985037a715cbf0df36782b75bdab4c4829b12583f56f047a846b456a6',
            'native_document_windows.py':'167dbe3e619cae05ace7ac142c0cbaf0783d4e9f4a1846efabefcad4ae2cc8c2'})

    def test_guard_timeout_query_raise_and_unreviewed_byte_mutations_reject(self):
        raw = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', previous_document_source()))
        changes = (
            (b'return require_focus_map(self.key, focus_rows)',b'return True'),
            (b'until(focus_ready, timeout=10,',b'until(focus_ready, timeout=11,'),
            (b'focus_rows = self.owner._focus_rows()',b'focus_rows = self.owner._focus_rows(); self.owner._focus_rows()'),
            (b'            raise\n        return self._ready()',b'            return self._ready()\n        return self._ready()'),
        )
        for before,after in changes:
            with self.subTest(kind=len(before)):
                self.assertEqual(raw.count(before),1)
                with self.assertRaises(ValueError):without_reviewed_focus_failure('native_document_windows.py',raw.replace(before,after,1))
        with self.assertRaises(ValueError):without_reviewed_focus_failure('native_document_windows.py',raw+b'\n')

    def test_missing_or_duplicate_observation_is_not_a_bypass(self):
        raw = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', previous_document_source()))
        restored = without_reviewed_focus_failure('native_document_windows.py',raw)
        with self.assertRaises(ValueError):without_reviewed_focus_failure('native_document_windows.py',restored)
        fixture = json.loads(FOCUS_FAILURE_INVERSE_PATH.read_bytes())
        block = ''.join(fixture['hunks'][0]['afterLines']).encode('utf-8')
        self.assertEqual(raw.count(block),1)
        with self.assertRaises(ValueError):without_reviewed_focus_failure('native_document_windows.py',raw.replace(block,block+block,1))

    def test_changed_fixture_cannot_supply_arbitrary_inverse(self):
        from unittest import mock
        raw = without_reviewed_close_wait('native_document_windows.py',
            without_reviewed_focus_emulation('native_document_windows.py', previous_document_source()))
        encoded = FOCUS_FAILURE_INVERSE_PATH.read_bytes()
        fixture = json.loads(encoded)
        fixture['hunks'][0]['afterStart'] += 1
        for changed in (encoded+b' ',json.dumps(fixture).encode('utf-8')):
            with self.subTest(size=len(changed)),mock.patch.object(Path,'read_bytes',return_value=changed):
                with self.assertRaises(ValueError):without_reviewed_focus_failure('native_document_windows.py',raw)

    def test_driver_uses_only_reviewed_inverse_and_every_original_hash_stays_effective(self):
        raw = before_recent_information_source()
        self.assertIs(without_reviewed_focus_failure('driver.py',raw),raw)
        restored=_without_previous_document_changes('driver.py',raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),V2_UNCHANGED_FILE_SHA256['driver.py'])
        changed = raw+b'\n'
        self.assertNotEqual(hashlib.sha256(without_reviewed_focus_failure('driver.py',changed)).hexdigest(),V2_UNCHANGED_FILE_SHA256['driver.py'])



class ReviewedFocusSnapshotInverseTests(unittest.TestCase):
    def test_exact_bounded_hunk_restores_unsaved_preimage_and_original_v2(self):
        raw = before_taskdialog_semantics_source()
        prior = without_reviewed_focus_snapshot('native_document_windows.py', raw)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
            '3b81c9edc8c3dba5e32164e2ea7c59a36ed0d5bd4cd05b21c09a01367a6cc3e7')
        self.assertEqual(hashlib.sha256(without_pre_snapshot_document_changes('native_document_windows.py', prior)).hexdigest(),
            V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])
        fixture = json.loads(FOCUS_SNAPSHOT_INVERSE_PATH.read_bytes())
        self.assertEqual(len(fixture['hunks']), 1)
        self.assertTrue(all(0 < len(fixture['hunks'][0][field]) <= 128 for field in ('beforeLines', 'afterLines')))
        self.assertEqual((UNSAVED_FAILURE_INVERSE_SHA256, UNSAVED_FAILURE_PREIMAGE_SHA256),
            ('ba5a7e0727dcf905fbf625095c18aceb94c3792eb609b2d248475f3267b91af3',
             '78d5ef457723a91198084d91fd464d74380065c3cad2df3d68825e0e702c87b3'))

    def test_missing_duplicate_changed_deadline_target_and_unreviewed_bytes_reject(self):
        raw = before_taskdialog_semantics_source()
        prior = without_reviewed_focus_snapshot('native_document_windows.py', raw)
        block = ''.join(json.loads(FOCUS_SNAPSHOT_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(raw.count(block), 1)
        changes = [prior, raw.replace(block, block + block, 1), raw + b'\n']
        for before, after in ((b'focus_deadline = time.monotonic() + 10', b'focus_deadline = time.monotonic() + 11'),
                (b'return snapshot(self, focus_deadline)', b'return snapshot(self, None)'),
                (b'focus_native[:] = [None, None]', b'pass'),
                (b'until(focus_ready, timeout=10,', b'until(focus_ready, timeout=11,')):
            self.assertEqual(raw.count(before), 1)
            changes.append(raw.replace(before, after, 1))
        for changed in changes:
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                without_reviewed_focus_snapshot('native_document_windows.py', changed)

    def test_new_inverse_remains_narrow_and_other_source_routes_are_unchanged(self):
        raw = current_reviewed_source('driver.py')
        self.assertIs(without_reviewed_focus_snapshot('driver.py', raw), raw)
        self.assertEqual(hashlib.sha256(without_reviewed_document_changes('driver.py', raw)).hexdigest(),
            V2_UNCHANGED_FILE_SHA256['driver.py'])


class ReviewedUnsavedFailureInverseTests(unittest.TestCase):
    def test_one_exact_hunk_restores_previous_source_then_every_original_v2_byte(self):
        raw=before_focus_snapshot_source()
        prior=without_reviewed_unsaved_failure('native_document_windows.py',raw)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
            '78d5ef457723a91198084d91fd464d74380065c3cad2df3d68825e0e702c87b3')
        self.assertEqual(hashlib.sha256(without_pre_snapshot_document_changes('native_document_windows.py',raw)).hexdigest(),
            '167dbe3e619cae05ace7ac142c0cbaf0783d4e9f4a1846efabefcad4ae2cc8c2')
        self.assertEqual(len(json.loads(UNSAVED_FAILURE_INVERSE_PATH.read_bytes())['hunks']),1)
        self.assertEqual((FOCUS_FAILURE_INVERSE_SHA256,CLOSE_WAIT_INVERSE_SHA256,FOCUS_EMULATION_INVERSE_SHA256),
            ('d6a4e158807b0f9f501f42bb3f47b42352d6c45584647163cb088d4f7da49f46',
             '87f0d6c80e805a81aa47b55a6fe9124f99d65d010a642a6b22684cbd292ba53a',
             '3516643cf5e0f0e315c9758853537724e75625d2037c0f621eaab5811b844bbc'))

    def test_missing_duplicate_guard_timeout_and_unreviewed_source_changes_reject(self):
        raw=before_focus_snapshot_source()
        prior=without_reviewed_unsaved_failure('native_document_windows.py',raw)
        block=''.join(json.loads(UNSAVED_FAILURE_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(raw.count(block),1)
        changes=[prior,raw.replace(block,block+block,1),raw+b'\n']
        for before,after in ((b'until(ready, timeout=20,',b'until(ready, timeout=21,'),
            (b"dialog.window_text() != expected['title']",b"dialog.window_text() == expected['title']"),
            (b"texts != expected['promptText']",b"texts == expected['promptText']"),
            (b"buttons[0].control_id() != expected['controlId']",b"buttons[0].control_id() == expected['controlId']"),
            (b"self.owner._record('unsaved-dialog-failure-numeric', diagnostic)",b'pass')):
            self.assertEqual(raw.count(before),1);changes.append(raw.replace(before,after,1))
        for changed in changes:
            with self.subTest(size=len(changed)),self.assertRaises(ValueError):
                without_pre_snapshot_document_changes('native_document_windows.py',changed)

    def test_candidate_fixture_hash_cannot_change_scope_hunk_position_or_preimage(self):
        from unittest import mock
        raw=before_focus_snapshot_source()
        original=json.loads(UNSAVED_FAILURE_INVERSE_PATH.read_bytes())
        for kind in ('preimage','scope','position','duplicate','extra'):
            fixture=copy.deepcopy(original)
            if kind=='preimage':fixture['hunks'][0]['beforeLines']=['pass\n']
            elif kind=='scope':fixture['file']='driver.py'
            elif kind=='position':fixture['hunks'][0]['afterStart']+=1
            elif kind=='duplicate':fixture['hunks'].append(copy.deepcopy(fixture['hunks'][0]))
            else:fixture['unreviewed']=True
            encoded=json.dumps(fixture).encode()
            with self.subTest(kind=kind),mock.patch.object(Path,'read_bytes',return_value=encoded),self.assertRaises(ValueError):
                reverse_reviewed_document_hunk('native_document_windows.py',raw,UNSAVED_FAILURE_INVERSE_PATH,
                    hashlib.sha256(encoded).hexdigest(),UNSAVED_FAILURE_PREIMAGE_SHA256)

    def test_other_files_do_not_gain_an_unsaved_inverse_path(self):
        raw=current_reviewed_source('driver.py')
        self.assertIs(without_reviewed_unsaved_failure('driver.py',raw),raw)
        self.assertEqual(hashlib.sha256(without_reviewed_document_changes('driver.py',raw)).hexdigest(),
            '97ba96f985037a715cbf0df36782b75bdab4c4829b12583f56f047a846b456a6')

class ReviewedTaskDialogSemanticsInverseTests(unittest.TestCase):
    def test_exact_single_hunk_restores_each_old_pinned_route_and_original_v2(self):
        raw=before_dialog_point_failure_source()
        prior=without_reviewed_taskdialog_semantics('native_document_windows.py',raw)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),TASKDIALOG_SEMANTICS_PREIMAGE_SHA256)
        self.assertEqual(hashlib.sha256(without_reviewed_document_changes('native_document_windows.py',
                         current_reviewed_source('native_document_windows.py'))).hexdigest(),
                         V2_UNCHANGED_FILE_SHA256['native_document_windows.py'])
        fixture=json.loads(TASKDIALOG_SEMANTICS_INVERSE_PATH.read_bytes())
        self.assertEqual(len(fixture['hunks']),1)
        self.assertTrue(all(0<len(fixture['hunks'][0][field])<=128 for field in ('beforeLines','afterLines')))
        for path,expected in ((FOCUS_FAILURE_INVERSE_PATH,FOCUS_FAILURE_INVERSE_SHA256),
                (CLOSE_WAIT_INVERSE_PATH,CLOSE_WAIT_INVERSE_SHA256),
                (FOCUS_EMULATION_INVERSE_PATH,FOCUS_EMULATION_INVERSE_SHA256),
                (UNSAVED_FAILURE_INVERSE_PATH,UNSAVED_FAILURE_INVERSE_SHA256),
                (FOCUS_SNAPSHOT_INVERSE_PATH,FOCUS_SNAPSHOT_INVERSE_SHA256)):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),expected)

    def test_missing_duplicate_or_changed_semantic_input_and_unreviewed_bytes_reject(self):
        raw=before_dialog_point_failure_source()
        prior=without_reviewed_taskdialog_semantics('native_document_windows.py',raw)
        block=''.join(json.loads(TASKDIALOG_SEMANTICS_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(raw.count(block),1)
        changes=[prior,raw.replace(block,block+block,1),raw+b'\n']
        for before,after in ((b'if len(ready_buttons)!=3:',b'if len(ready_buttons)!=2:'),
                (b"'controlId': button.control_id()",b"'controlId': 1004"),
                (b'lambda observed: mouse.click(coords=tuple(observed[\'point\']))',b'lambda observed: None'),
                (b'until(ready, timeout=20,',b'until(ready, timeout=21,')):
            self.assertIn(before,raw);changes.append(raw.replace(before,after,1))
        for changed in changes:
            with self.subTest(size=len(changed)),self.assertRaises(ValueError):
                without_reviewed_taskdialog_semantics('native_document_windows.py',changed)

    def test_rehashed_fixture_cannot_replace_scope_position_preimage_or_hunk(self):
        from unittest.mock import patch
        raw=before_dialog_point_failure_source()
        original=json.loads(TASKDIALOG_SEMANTICS_INVERSE_PATH.read_bytes())
        for kind in ('preimage','scope','position','duplicate','extra'):
            candidate=copy.deepcopy(original)
            if kind=='preimage':candidate['hunks'][0]['beforeLines']=['pass\n']
            elif kind=='scope':candidate['file']='driver.py'
            elif kind=='position':candidate['hunks'][0]['afterStart']+=1
            elif kind=='duplicate':candidate['hunks'].append(copy.deepcopy(candidate['hunks'][0]))
            else:candidate['extra']=True
            encoded=json.dumps(candidate).encode()
            with self.subTest(kind=kind),patch.object(Path,'read_bytes',return_value=encoded),self.assertRaises(ValueError):
                reverse_reviewed_document_hunk('native_document_windows.py',raw,TASKDIALOG_SEMANTICS_INVERSE_PATH,
                    hashlib.sha256(encoded).hexdigest(),TASKDIALOG_SEMANTICS_PREIMAGE_SHA256)

    def test_other_file_does_not_gain_a_taskdialog_inverse_route(self):
        raw=b'other source remains opaque'
        self.assertIs(without_reviewed_taskdialog_semantics('driver.py',raw),raw)


class ReviewedRecentInformationInverseTests(unittest.TestCase):
    def test_exact_driver_addendum_restores_original_information_and_v2(self):
        raw=current_reviewed_source('driver.py')
        prior=without_reviewed_recent_information('driver.py',without_reviewed_native_cdp_defaults('driver.py',raw))
        self.assertEqual(hashlib.sha256(prior).hexdigest(),INFORMATION_FAILURE_POSTIMAGE_SHA256)
        self.assertEqual(hashlib.sha256(without_reviewed_document_changes('driver.py',raw)).hexdigest(),
                         V2_UNCHANGED_FILE_SHA256['driver.py'])
        self.assertEqual(len(json.loads(RECENT_INFORMATION_INVERSE_PATH.read_bytes())['hunks']),1)

    def test_missing_duplicate_operation_guard_or_unreviewed_source_is_rejected(self):
        raw=current_reviewed_source('driver.py');prior=before_recent_information_source()
        block=''.join(json.loads(RECENT_INFORMATION_INVERSE_PATH.read_bytes())['hunks'][0]['afterLines']).encode()
        self.assertEqual(raw.count(block),1)
        for changed in (prior,raw.replace(block,block+block,1),raw+b'\n',
                raw.replace(b'operation=operation',b'operation=None',1)):
            self.assertNotEqual(changed,raw)
            with self.subTest(size=len(changed)),self.assertRaises(ValueError):
                without_reviewed_document_changes('driver.py',changed)

    def test_rehashed_recent_fixture_cannot_change_scope_position_or_preimage(self):
        from unittest import mock
        raw=before_native_cdp_defaults_source();original=json.loads(RECENT_INFORMATION_INVERSE_PATH.read_bytes())
        for kind in ('scope','position','preimage','duplicate','extra'):
            row=copy.deepcopy(original)
            if kind=='scope':row['file']='native_document_windows.py'
            elif kind=='position':row['hunks'][0]['afterStart']+=1
            elif kind=='preimage':row['hunks'][0]['beforeLines']=['pass\n']
            elif kind=='duplicate':row['hunks'].append(copy.deepcopy(row['hunks'][0]))
            else:row['extra']=True
            encoded=json.dumps(row).encode()
            with self.subTest(kind=kind),mock.patch.object(Path,'read_bytes',return_value=encoded), \
                    mock.patch(__name__+'.RECENT_INFORMATION_INVERSE_SHA256',hashlib.sha256(encoded).hexdigest()),self.assertRaises(ValueError):
                without_reviewed_recent_information('driver.py',raw)

    def test_recent_inverse_has_no_route_for_other_source(self):
        raw=b'other source remains opaque'
        self.assertIs(without_reviewed_recent_information('native_document_windows.py',raw),raw)


class ReviewedNativeCdpDefaultsInverseTests(unittest.TestCase):
    def test_exact_single_keyword_restores_original_driver_and_all_previous_guards(self):
        raw=current_reviewed_source('driver.py');original=bytes(raw)
        restored=without_reviewed_native_cdp_defaults('driver.py',raw)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),NATIVE_CDP_DEFAULTS_PREIMAGE_SHA256)
        self.assertEqual(hashlib.sha256(without_reviewed_document_changes('driver.py',raw)).hexdigest(),
                         V2_UNCHANGED_FILE_SHA256['driver.py'])
        self.assertEqual(raw,original)
        row=json.loads(NATIVE_CDP_DEFAULTS_INVERSE_PATH.read_bytes())
        self.assertEqual((len(row['hunks']),len(row['hunks'][0]['beforeLines']),len(row['hunks'][0]['afterLines'])),(1,1,1))

    def test_missing_false_duplicate_or_changed_browser_route_is_rejected(self):
        raw=current_reviewed_source('driver.py')
        line=b'                self.browser=self.pw.chromium.connect_over_cdp(endpoint,no_defaults=True)\n'
        for changed in (before_native_cdp_defaults_source(),raw.replace(b'no_defaults=True',b'no_defaults=False',1),
                raw.replace(line,line+line,1),raw+b'\n',
                raw.replace(b'.launch(headless=True)',b'.launch(headless=True,no_defaults=True)',1),
                raw.replace(b'.launch(headless=True)',b'.launch(headless=False)',1)):
            self.assertNotEqual(raw,changed)
            with self.subTest(size=len(changed)),self.assertRaises(ValueError):
                without_reviewed_document_changes('driver.py',changed)

    def test_rehashed_fixture_cannot_expand_native_keyword_scope(self):
        from unittest import mock
        raw=current_reviewed_source('driver.py');original=json.loads(NATIVE_CDP_DEFAULTS_INVERSE_PATH.read_bytes())
        for kind in ('scope','position','preimage','duplicate','extra','keyword'):
            row=copy.deepcopy(original)
            if kind=='scope':row['file']='native_document_windows.py'
            elif kind=='position':row['hunks'][0]['afterStart']+=1
            elif kind=='preimage':row['hunks'][0]['beforeLines']=['pass\n']
            elif kind=='duplicate':row['hunks'].append(copy.deepcopy(row['hunks'][0]))
            elif kind=='keyword':row['hunks'][0]['afterLines']=[row['hunks'][0]['afterLines'][0].replace('True','False')]
            else:row['extra']=True
            encoded=json.dumps(row).encode()
            with self.subTest(kind=kind),mock.patch.object(Path,'read_bytes',return_value=encoded), \
                    mock.patch(__name__+'.NATIVE_CDP_DEFAULTS_INVERSE_SHA256',hashlib.sha256(encoded).hexdigest()),self.assertRaises(ValueError):
                without_reviewed_native_cdp_defaults('driver.py',raw)

    def test_modified_fixture_and_other_source_do_not_gain_an_inverse_route(self):
        from unittest import mock
        raw=current_reviewed_source('driver.py')
        encoded=NATIVE_CDP_DEFAULTS_INVERSE_PATH.read_bytes()+b'\n'
        with mock.patch.object(Path,'read_bytes',return_value=encoded),self.assertRaises(ValueError):
            without_reviewed_native_cdp_defaults('driver.py',raw)
        other=b'other source remains opaque'
        self.assertIs(without_reviewed_native_cdp_defaults('native_document_windows.py',other),other)


if __name__ == '__main__':
    unittest.main()
