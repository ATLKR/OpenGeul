"""Typed WinDLL-shaped API fakes only; no Windows hook or path is queried."""
import ctypes as C
import importlib.util
from pathlib import Path
import types
import unittest
from unittest.mock import patch

from test_native_tsf_protocol import request,response
from test_native_tsf_worker import Port

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('tsf_worker_errors_tested',ROOT/'e2e/native_tsf_profile/worker.py')
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)


def fixture(*, installed=44, removed=1, error=5, late=False):
    port=object.__new__(w.WinPort);port.deadline=10;port.hook=0
    events=[];clock=[1];error_value=[error]
    def tick(): events.append('tick');return clock[0]
    port.tick=tick
    def install(kind,address,module,tid):
        if kind!=4 or tid!=201 or not address or module!=1: raise AssertionError('Wrong API boundary')
        events.append('set-return')
        if late: clock[0]=10
        return installed
    def unhook(handle):
        if handle!=44: raise AssertionError('Wrong owned hook')
        events.append('unhook-return');return removed
    # Match the functions exposed by ctypes.WinDLL(use_last_error=True).
    setter=C.CFUNCTYPE(C.c_void_p,C.c_int32,C.c_void_p,C.c_void_p,C.c_uint32)(install)
    remover=C.CFUNCTYPE(C.c_int32,C.c_void_p)(unhook)
    target=C.CFUNCTYPE(C.c_ssize_t,C.c_int32,C.c_size_t,C.c_ssize_t)(lambda *unused:0)
    port.user=types.SimpleNamespace(SetWindowsHookExW=setter,UnhookWindowsHookEx=remover)
    port.dll=types.SimpleNamespace(OpenGeulTsfProfileHook=target,_handle=1)
    def get_error(): events.append('last-error');return error_value[0]
    return types.SimpleNamespace(port=port,events=events,clock=clock,error=error_value,get_error=get_error)


class Win32ErrorTests(unittest.TestCase):
    def install(self,value):
        with patch.object(C,'get_last_error',value.get_error,create=True):
            value.port.install_hook(request())

    def test_set_failure_captures_typed_dword_before_any_post_call_tick(self):
        value=fixture(installed=None,error=5)
        with self.assertRaises(w.Failure) as caught: self.install(value)
        self.assertEqual(caught.exception.code,5)
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=1,win32Error=5))
        position=value.events.index('set-return')
        self.assertEqual(value.events[position+1],'last-error')

    def test_success_does_not_read_stale_last_error_and_is_distinct_from_unknown(self):
        value=fixture(error=5)
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=0,win32ErrorKnown=0,win32Error=0))
        def forbidden(): raise AssertionError('No GetLastError on success')
        with patch.object(C,'get_last_error',forbidden,create=True):
            value.port.install_hook(request())
            self.assertTrue(value.port.remove_hook())
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=0,win32ErrorKnown=1,win32Error=0))

    def test_unhook_failure_captures_error_before_post_call_tick_and_keeps_resource(self):
        value=fixture(removed=0,error=6);self.install(value)
        with patch.object(C,'get_last_error',value.get_error,create=True): self.assertFalse(value.port.remove_hook())
        position=value.events.index('unhook-return')
        self.assertEqual(value.events[position+1],'last-error')
        self.assertEqual(value.port.hook,44)
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=2,win32ErrorKnown=1,win32Error=6))

    def test_first_failure_is_sticky_including_unknown_or_zero_error(self):
        for first,known in ((5,1),(0,1),(None,0)):
            with self.subTest(known=known,zero=first==0):
                value=fixture(installed=None,removed=0,error=first)
                with self.assertRaises(w.Failure): self.install(value)
                value.port.hook=44;value.error[0]=87
                with patch.object(C,'get_last_error',value.get_error,create=True): value.port.remove_hook()
                self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=known,win32Error=first if known else 0))

    def test_successful_acquisition_at_deadline_is_saved_before_rejection_and_is_cleaned(self):
        value=fixture(late=True)
        with self.assertRaises(w.Failure) as caught: self.install(value)
        self.assertEqual(caught.exception.code,10)
        self.assertEqual(value.port.hook,44)
        with patch.object(C,'get_last_error',value.get_error,create=True): self.assertFalse(value.port.remove_hook())
        self.assertEqual(value.port.hook,0)
        self.assertNotIn('last-error',value.events)

    def test_successful_cleanup_cannot_overwrite_an_earlier_failure(self):
        for first,known in ((5,1),(None,0)):
            value=fixture(installed=None,removed=1,error=first)
            with self.assertRaises(w.Failure): self.install(value)
            value.port.hook=44
            before=value.events.count('last-error')
            with patch.object(C,'get_last_error',value.get_error,create=True): self.assertTrue(value.port.remove_hook())
            self.assertEqual(value.events.count('last-error'),before)
            self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=known,win32Error=first if known else 0))

    def test_failure_at_deadline_still_keeps_the_immediate_os_error(self):
        value=fixture(installed=None,error=5,late=True)
        with self.assertRaises(w.Failure): self.install(value)
        position=value.events.index('set-return')
        self.assertEqual(value.events[position+1],'last-error')
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=1,win32Error=5))

    def test_invalid_or_unavailable_last_error_is_unknown_without_coercion(self):
        class Opaque:
            def __int__(self): raise AssertionError('No conversion')
            def __repr__(self): raise AssertionError('No representation')
        for error in (True,-1,2**32,Opaque()):
            value=fixture(installed=None,error=error)
            with self.assertRaises(w.Failure): self.install(value)
            self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=0,win32Error=0))
        value=fixture(installed=None)
        def unavailable(): raise KeyboardInterrupt()
        with patch.object(C,'get_last_error',unavailable,create=True),self.assertRaises(w.Failure):
            value.port.install_hook(request())
        self.assertEqual(value.port.hook_diagnostics(),dict(win32ApiCode=1,win32ErrorKnown=0,win32Error=0))

    def test_failure_metadata_cannot_qualify_even_if_other_facts_claim_success(self):
        for code,known,error in ((0,0,0),(1,1,0),(1,1,5),(2,1,0),(2,0,0)):
            row=response();row.update(win32ApiCode=code,win32ErrorKnown=known,win32Error=error)
            with self.subTest(code=code,known=known),self.assertRaises(ValueError):
                w.p.require_success(row,request(),worker_pid=300,worker_created=1300,
                    expected_clsid_words=(10,11,12,13),expected_profile_words=(20,21,22,23),now_tick=6100)

    def test_closed_numeric_serialization_preserves_dword_maximum_and_rejects_inconsistent_values(self):
        row=response();row.update(status=5,cleanupAck=0,win32ApiCode=1,win32ErrorKnown=1,win32Error=0xffffffff)
        raw=w.p.encode_response(row)
        self.assertLessEqual(len(raw),4096)
        self.assertEqual(w.p.parse_response(raw)['win32Error'],0xffffffff)
        for key,value in (('win32ApiCode',3),('win32ErrorKnown',True),('win32Error',-1),('win32Error',2**32)):
            changed=response();changed[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError): w.p.encode_response(changed)
        for code,known in ((0,1),(1,0)):
            changed=response();changed.update(win32ApiCode=code,win32ErrorKnown=known,win32Error=5)
            with self.assertRaises(ValueError): w.p.encode_response(changed)

    def test_worker_failure_row_keeps_first_os_error_despite_secondary_cleanup_exception(self):
        port=Port()
        def failed(request): port.calls.append('hook');raise w.Failure(5)
        def cleanup():
            port.calls.append('unmap');raise RuntimeError('SYNTHETIC_PRIVATE_DETAIL')
        port.install_hook=failed;port.close_mapping=cleanup
        port.hook_diagnostics=lambda:dict(win32ApiCode=1,win32ErrorKnown=1,win32Error=5)
        row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual((row['status'],row['win32ApiCode'],row['win32ErrorKnown'],row['win32Error']),(5,1,1,5))
        self.assertEqual(row['cleanupAck'],0)
        raw=w.p.encode_response(row)
        self.assertNotIn(b'PRIVATE',raw)
        self.assertEqual(w.p.parse_response(raw)['win32Error'],5)


if __name__=='__main__':unittest.main()
