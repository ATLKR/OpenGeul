"""Order and cleanup under synthetic ports; never install a Windows hook."""
import importlib.util
from pathlib import Path
import unittest

from test_native_tsf_protocol import request, response

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('tsf_worker_tested',ROOT/'e2e/native_tsf_profile/worker.py')
w = importlib.util.module_from_spec(spec);spec.loader.exec_module(w)


class Port:
    def __init__(self, fail=None, native=None, now=6100):
        self.calls=[];self.fail=fail;self.native=response() if native is None else native;self.now=now
    def action(self, key):
        self.calls.append(key)
        if self.fail==key: raise w.Failure(4 if key=='check' else 6)
    def tick(self): return self.now
    def owner(self): self.action('owner');return (300,301,1300)
    def check_target(self, request): self.action('check')
    def load_dll(self, path, request): self.action('load')
    def create_mapping(self, request, owner): self.action('mapping')
    def install_hook(self, request): self.action('hook')
    def send_query(self, request): self.action('send')
    def remove_hook(self): self.action('unhook');return True
    def quiesce(self, request, dispatched): self.action('quiesce');return bool(dispatched)
    def snapshot(self): self.action('snapshot');return self.native
    def close_mapping(self): self.action('unmap');return True
    def release_dll(self): self.action('unload');return True
    def close_handles(self): self.action('handles');return True
    def hook_diagnostics(self):
        return dict(win32ApiCode=0,win32ErrorKnown=int('hook' in self.calls),win32Error=0)


class WorkerOrderTests(unittest.TestCase):
    def test_hook_acquired_at_deadline_is_removed_even_without_success_flag(self):
        port=Port()
        def late_hook(request):
            port.calls.append('hook');port.now=35000;raise w.Failure(10)
        port.install_hook=late_hook
        row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(row['status'],10)
        self.assertIn('unhook',port.calls)
        self.assertEqual(row['cleanupAck'],0)

    def test_every_acquired_slot_and_handle_is_retained_before_post_deadline_check(self):
        for slot in ('mapping','view','hook',None):
            with self.subTest(slot=slot):
                port=object.__new__(w.WinPort);port.deadline=10;port.handles=[];clock=[1]
                port.tick=lambda: clock[0]
                def acquired(): clock[0]=10;return 123
                with self.assertRaises(w.Failure):
                    if slot is None: port.acquire_handle(acquired)
                    else: port.acquire_slot(slot,acquired)
                if slot is None: self.assertEqual(port.handles,[123])
                else: self.assertEqual(getattr(port,slot),123)

    def test_unassigned_wire_storage_cannot_become_an_accepted_snapshot(self):
        for field in ('reserved1','reserved2'):
            with self.subTest(field=field):
                port=object.__new__(w.WinPort);port.deadline=10;port.tick=lambda:1
                port.state=w.p.WireState();port.config=bytes(port.state.config);port.target_cleanup=1
                setattr(port.state,field,1)
                with self.assertRaises(w.Failure): port.snapshot()

    def test_one_query_pre_post_guards_then_unhook_quiescence_snapshot_and_cleanup(self):
        port=Port();row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(port.calls,['owner','check','load','mapping','hook','send','check','unhook','quiesce','snapshot','unmap','unload','handles'])
        self.assertEqual(row['status'],0)
        self.assertEqual(row['cleanupAck'],1)
        self.assertEqual(row['targetCleanupAck'],1)
        self.assertLessEqual(len(w.p.encode_response(row)),4096)

    def test_foreign_target_never_reaches_hook_or_dispatch_and_still_closes_owned_handles(self):
        port=Port(fail='check');row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(row['status'],4)
        self.assertNotIn('hook',port.calls);self.assertNotIn('send',port.calls)
        self.assertEqual(port.calls[-3:],['unmap','unload','handles'])

    def test_expired_request_cannot_install_or_renew(self):
        port=Port(now=35000);row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(row['status'],10)
        self.assertNotIn('hook',port.calls);self.assertNotIn('send',port.calls)
        self.assertEqual(row['cleanupAck'],0)

    def test_dispatch_failure_cleans_up_but_never_claims_quiescence(self):
        port=Port(fail='send');row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(row['status'],6)
        self.assertEqual(row['dispatchReturned'],0)
        self.assertEqual(row['cleanupAck'],0)
        self.assertEqual(port.calls[-6:],['unhook','quiesce','snapshot','unmap','unload','handles'])

    def test_cleanup_error_cannot_replace_original_foreign_error(self):
        port=Port(fail='check')
        def unmap(): port.calls.append('unmap');raise KeyboardInterrupt()
        port.close_mapping=unmap
        row=w.run_query(request(),port,'synthetic.dll')
        self.assertEqual(row['status'],4)
        self.assertEqual(row['mappingClosed'],0)
        self.assertEqual(port.calls[-2:],['unload','handles'])

    def test_reentry_or_missing_target_cleanup_ack_fails_closed(self):
        for key,value in (('rejectionCount',1),('nativeAck',0),('postChecked',0),('targetCleanupAck',0)):
            native=response();native[key]=value;port=Port(native=native)
            row=w.run_query(request(),port,'synthetic.dll')
            with self.subTest(key=key):
                self.assertNotEqual(row['status'],0)
                self.assertEqual(row['cleanupAck'],0)


if __name__ == '__main__': unittest.main()
