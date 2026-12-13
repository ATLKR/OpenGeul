"""Owned print event observation cannot approve output or replace an exception."""
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import ast
import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def observer():
    spec = importlib.util.spec_from_file_location('print_event_probe', ROOT/'print_geometry_observation.py')
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class EventObservationTests(unittest.TestCase):
    def test_missing_event_cannot_read_a_later_root_or_overwrite_the_first_receipt(self):
        m = observer()
        session = SimpleNamespace(mode='native', page=object())
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def arm(page):
                self.assertIs(page, session.page)
                events.append('armed')
                def take():
                    events.append('take')
                    return m._failed_snapshot(12)
                return take
            with mock.patch.object(m, '_arm_frame', arm), mock.patch.object(
                    m, 'bounded_snapshot', side_effect=AssertionError('no modal RPC')) as old:
                with ExitStack() as stack:
                    m.arm_print_geometry(stack, session,'basic-hwp',folder)
                    m.arm_print_geometry(stack, session,'basic-hwp',folder)
                    self.assertFalse(m.observe_print_geometry(session,'basic-hwp',folder))
                    self.assertEqual(events,['armed'])
                self.assertEqual(events,['armed','take'])
                old.assert_not_called()
            packet = m.read_packet((folder/m.FILENAME).read_bytes())
            self.assertEqual((packet['caseCode'],packet['observationKnown'],packet['snapshot']['failureCode']),(5,0,12))

    def test_only_the_native_basic_cases_can_arm_and_cleanup_cannot_hide_the_print_failure(self):
        m = observer()
        original = ValueError('SYNTHETIC')
        for arm_failed in (False,True):
            with self.subTest(arm_failed=arm_failed), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                session = SimpleNamespace(mode='native', page=object())
                events = []
                def arm(page):
                    events.append('arm')
                    if arm_failed: raise RuntimeError('SYNTHETIC')
                    def take():
                        events.append('take')
                        raise RuntimeError('SYNTHETIC')
                    return take
                with mock.patch.object(m,'_arm_frame',arm), self.assertRaises(ValueError) as caught:
                    with ExitStack() as stack:
                        stack.callback(events.append,'stop')
                        m.arm_print_geometry(stack,session,'table-0',folder)
                        m.arm_print_geometry(stack,SimpleNamespace(mode='browser'),'basic-hwp',folder)
                        self.assertEqual(events,[])
                        m.arm_print_geometry(stack,session,'basic-hwpx',folder)
                        stack.callback(events.append,'capture')
                        raise original
                self.assertIs(caught.exception,original)
                self.assertEqual(events,['arm','capture']+([] if arm_failed else ['take'])+['stop'])
                raw=(folder/m.FILENAME).read_bytes()
                self.assertNotIn(b'SYNTHETIC',raw)
                packet=m.read_packet(raw)
                self.assertEqual((packet['observationKnown'],packet['snapshot']['failureCode']),(0,14 if arm_failed else 15))

    def test_disposal_cannot_erase_frame_drift_missed_event_or_the_original_read_failure(self):
        m = observer()
        class Closed(Exception): pass
        class Primary(Exception): pass
        class Page: pass
        class ImplPage: pass
        class ImplFrame: pass
        class Frame:
            def _sync(self, call): return call()
        class JSHandle: pass
        class JSHandleChannel:
            def evaluateExpression(self, expression, isFunction, arg, timeout=0):
                calls.append(('read', timeout))
                def run():
                    if case == 'primary': raise primary
                    return {'value':12 if case=='missed' else {'failureCode':0}}
                return run
            def dispose(self, timeout=0):
                calls.append(('dispose', timeout))
                def run(): raise Closed() if case in ('drift','closed') else RuntimeError()
                return run
        class FrameChannel:
            def evaluateExpressionHandle(self, expression, isFunction, arg, timeout=0):
                calls.append(('arm', timeout))
                return lambda:{'handle':handle}
        page,frame=Page(),Frame()
        p,f=ImplPage(),ImplFrame()
        page._impl_obj=p;frame._impl_obj=p._main_frame=f
        f._page=p;f._channel=FrameChannel();f._channel._object=f
        handle=JSHandleChannel();handle._object=JSHandle();handle._object._channel=handle
        f._connection=handle._object._connection=object()
        modules={'playwright._impl.protocol_channels':SimpleNamespace(JSHandleChannel=JSHandleChannel),
                 'playwright._impl.js_handle':SimpleNamespace(JSHandle=JSHandle),
                 'playwright._impl.errors':SimpleNamespace(is_target_closed_error=lambda e:type(e)is Closed)}
        bindings=(Page,Frame,ImplPage,ImplFrame,FrameChannel,lambda value:value,lambda value:value)
        with mock.patch.dict(sys.modules, modules), mock.patch.object(m,'_runtime_bindings', return_value=bindings):
            for case, expected in (('drift',13),('closed',0),('missed',12),('primary',None),('cleanup',17)):
                with self.subTest(case=case):
                    page.main_frame=frame
                    calls=[];primary=Primary()
                    take=m._arm_frame(page)
                    if case=='drift': page.main_frame=Frame()
                    if case=='primary':
                        with self.assertRaises(Primary) as caught: take()
                        self.assertIs(caught.exception,primary)
                    else:
                        self.assertEqual(take()['failureCode'],expected)
                    phases=['arm']+([] if case=='drift' else ['read'])+['dispose']
                    self.assertEqual(calls,[(step,1000) for step in phases])

    def test_print_entry_arms_before_dialog_and_recovers_after_inspection_without_retry(self):
        m = observer()
        raw = (ROOT / 'virtual_print.py').read_text(encoding='utf-8')
        entry = next(node for node in ast.parse(raw).body
                     if isinstance(node, ast.FunctionDef) and node.name == 'print_document')
        events = []
        primary = AssertionError('SYNTHETIC')

        class Queue:
            name = 'synthetic-queue'

            def __enter__(self):
                return self

            def __exit__(self, *_):
                events.append('queue-close')

            def jobs(self):
                return [{}] if 'print' in events else []

        class Session:
            proc = SimpleNamespace(pid=1, _handle=2)
            page = object()

            def __init__(self, mode, folder, *args, **kwargs):
                self.mode = mode
                folder.mkdir()
                (folder / 'runtime.json').write_text('{}')

        def arm(page):
            self.assertIs(page, Session.page)
            events.append('arm')

            def take():
                events.append('take')
                return m._failed_snapshot(16)
            return take

        def inspect(*args):
            events.append('inspect')
            raise primary

        def save(session, output, folder):
            output.write_bytes(b'%PDF-' + b'x' * 120 + b'%%EOF')

        namespace = dict(
            ExitStack=ExitStack, shutil=shutil, json=json, VirtualQueue=Queue, Session=Session,
            digest=lambda path: hashlib.sha256(path.read_bytes()).hexdigest(),
            stop_session=lambda session: events.append('session-close'),
            capture_failure=lambda *args: events.append('capture'),
            system_dialog=lambda *args: events.append('dialog'), configure_media=lambda *a, **k: None,
            snapshot=lambda *args: events.append('snapshot'),
            click_owned_print_dialog=lambda *a, **k: events.append('print'),
            save_print_output=save, print_output_wait=lambda folder, phase, check, seconds: check(),
            completed_job=lambda *args: True, inspect_print_pdf=inspect)
        exec(compile(ast.Module(body=[entry], type_ignores=[]), 'virtual_print.py', 'exec'), namespace)
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(
                sys.modules, {'print_geometry_observation': m}), mock.patch.object(
                    m, '_arm_frame', arm), mock.patch.object(m, 'bounded_snapshot') as old:
            root = Path(temporary)
            fixture = root / 'synthetic.hwp'
            fixture.write_bytes(b'SYNTHETIC_OWNED')
            with self.assertRaises(AssertionError) as caught:
                namespace['print_document'](root / 'synthetic.exe', fixture,
                                            {'name': 'basic-hwp', 'pages': [{}]}, root / 'case')
            self.assertIs(caught.exception, primary)
            self.assertEqual(events, ['arm', 'dialog', 'snapshot', 'print', 'inspect', 'capture',
                                      'take', 'session-close', 'queue-close'])
            old.assert_not_called()
            packet = m.read_packet((root / 'case' / m.FILENAME).read_bytes())
            self.assertEqual(packet['snapshot']['failureCode'], 16)
            self.assertTrue(json.loads((root / 'case/source-preservation.json').read_bytes())['unchanged'])
