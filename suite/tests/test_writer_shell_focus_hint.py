"""Existing Win32 observations only. No desktop, process launch or payload access."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'e2e'))
import korean_ui_smoke as ui
import writer_os_accessibility as probe

spec = importlib.util.spec_from_file_location('writer_shell_fixture', Path(__file__).with_name('test_writer_os_accessibility.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
REQUEST = fixture.REQUEST


class WriterShellTests(unittest.TestCase):
    def sample(self, target=(900, 201), windows=(900, 900), *, empty=True, stale=False, checkpoint=None, deadline=5.):
        api = fixture.GuiFocusApi()
        api.windows[901] = (201, 31)
        api.windows[902] = (202, 32)
        api.values.update(hwndFocus=123, hwndActive=windows[0], hwndMenuOwner=0)
        def following():
            api.values['hwndActive'] = windows[1]
            if stale and api.events.count('gui') == 2:
                api.thread = 21
        api.after_query = following
        owner = probe.WindowsOwner(dict(REQUEST))
        owner.open = lambda: None
        owner.check = lambda **kw: None
        owner.api = api
        owner.process = NS(creation_time=300, handle=33, exited=lambda t: False, close_handle=lambda h: 1)
        raw = fixture.RawFixture()
        if empty:
            raw.focus_vt = 0
        clocks = []
        def clock():
            clocks.append(1)
            return 1.
        options = {} if target is None else {'active_shell': probe.ActiveShell(*target, 123, 200)}
        native = lambda guard, record: probe.RawComBackend(guard, record, bindings=raw.bindings)
        with patch.object(probe.C, 'get_last_error', return_value=6, create=True):
            value = probe.observe(REQUEST, owner_factory=lambda _: owner, backend_factory=native, clock=clock,
                gui_deadline=deadline, primary_checkpoint=checkpoint, post_failure_diagnostic=checkpoint is not None, **options)
        packet = probe.with_active_shell(value, options.get('active_shell'))
        # Independent synthetic COM fixtures have different addresses. Keep the
        # exact interface/role released, the ordering and every non-pointer field.
        roles = {ptr: (kind, name) for kind, entries in enumerate((raw.nodes, raw.service_nodes))
                 for name, ptr in entries.items()}
        calls = [('release', roles[row[1]]) if row[0]=='release' else row for row in raw.calls]
        self.assertFalse(raw.bad_releases or any(raw.ledger.values()))
        return value, packet, (api.events, calls, len(clocks))

    def test_exact_pairs_only_and_no_extra_api_clock_or_com(self):
        for target, pair, mask in (
                ((900, 201), (900, 900), 3), ((900, 202), (900, 900), 0),
                ((900, 201), (901, 901), 0), ((900, 201), (900, 902), 1),
                ((900, 201), (902, 900), 2), ((900, 201), (902, 902), 0)):
            original, plain, events = self.sample(None, pair)
            value, packet, trace = self.sample(target, pair)
            self.assertEqual(value, original)
            self.assertEqual(packet, dict(plain, activeShellMask=mask))
            self.assertEqual(trace, events)
            self.assertEqual((trace[0].count('gui'), trace[1].count(('focus',))), (2, 1))
            result = {}
            self.assertEqual(probe.decode(json.dumps(packet), REQUEST, shell_result=result), original)
            self.assertEqual(result, {'activeShellMask': mask})
            self.assertEqual(probe.decode(json.dumps(packet), REQUEST)['stageCode'], 13)

    def test_no_mask_for_unknown_scope_or_verified_result(self):
        for options in ({'stale': True}, {'empty': False}):
            prior = self.sample(None, **options)
            current = self.sample(**options)
            self.assertEqual(current, prior)
            self.assertNotIn('activeShellMask', current[1])

    def test_reject_malformed_unrelated_and_duplicate_bits(self):
        value, packet, _ = self.sample()
        items = [dict(packet, activeShellMask=x) for x in (True, -1, 4, 1., '1', None)]
        items += [dict(self.sample(empty=False)[0], activeShellMask=0),
                  dict(self.sample(windows=(123, 123))[0], activeShellMask=3),
                  dict(self.sample(stale=True)[0], activeShellMask=0)]
        for encoded in [json.dumps(item) for item in items] + [
                '{"activeShellMask":1,' + json.dumps(packet)[1:], ' ' * 4096 + json.dumps(packet)]:
            out = {}
            self.assertEqual(probe.decode(encoded, REQUEST, shell_result=out)['stageCode'], 13)
            self.assertEqual(out, {})

    def test_nonpositive_malformed_and_engine_tuples_do_not_authorize_input(self):
        for target in ((True, 201), (900, False), (123, 201), (900, 200), (0, 201), (900, 0), (2**64, 201), (900, 2**32)):
            with self.assertRaises(ValueError):
                probe.ActiveShell(*target, 123, 200)

    def test_after_uses_original_deadline_once_and_discards_late_bits(self):
        value, packet, _ = self.sample()
        for finished in (3., 9.):
            response = NS(returncode=0, stdout=json.dumps(packet))
            with patch.object(ui.time,'monotonic',side_effect=[1., finished]) as clock, patch.object(ui.subprocess,'run',return_value=response) as run:
                got = ui.capture_writer_msaa_after_native(REQUEST, 10., active_shell=(900, 201))
            self.assertEqual((run.call_count, clock.call_count, run.call_args.kwargs['timeout']), (1, 2, 8.))
            command = run.call_args.args[0]
            at = command.index('--writer-active-shell')
            self.assertEqual(command[at+1:at+3], ['900','201'])
            if finished < 9:
                self.assertEqual(got['result'], value)
                self.assertEqual(got['activeShellMask'], 3)
            else:
                self.assertEqual(got['result']['stageCode'], 14)
                self.assertNotIn('activeShellMask',got)

    def test_primary_bound_to_unchanged_original_checkpoint(self):
        for altered in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                destination = Path(tmp)/'ui.json'
                destination.write_text('{"controlCount":0,"writerActiveShellMask":9}')
                def transport(command, *, deadline, checkpoint_folder):
                    self.assertEqual(command[-3:], ['--writer-active-shell', '900', '201'])
                    self.assertEqual(command.count('--writer-same-root-after-failure'), 1)
                    checkpoint = Path(command[command.index('--writer-primary-checkpoint')+1])
                    value, packet, _ = self.sample(checkpoint=checkpoint,deadline=deadline)
                    self.assertNotIn('activeShellMask', json.loads(checkpoint.read_bytes())['primary'])
                    if altered:
                        packet['rootRole'] += 1
                    return dict(retired=1, pendingRetained=0, statusCode=2, naturalExit=1, exitCode=0), (
                        b'1\r\n'+json.dumps(packet,separators=(',',':')).encode('ascii')+b'\r\n')
                with patch.object(ui,'_capture_writer_regular_file',side_effect=transport) as call, patch.object(ui.time,'monotonic',return_value=1.):
                    observed = ui.capture_writer_regular_checkpoint(123,200,destination,writer_request=REQUEST,
                        same_root_diagnostic=True,active_shell=(900,201))
                self.assertEqual(call.call_count,1)
                self.assertEqual(observed['writerPrimaryCheckpoint']['primaryPreserved'], int(altered))
                self.assertEqual(observed.get('writerActiveShellMask'), None if altered else 3)
                self.assertNotIn('activeShellMask',observed['writerOsAccessibility'])
                self.assertEqual(observed['writerOsAccessibility']['verified'],0)

    def test_cli_does_not_open_public_or_other_owner_modes(self):
        for args in ([], ['--capture-child','123','--office-pid','200','--writer-msaa-only'],
                     ['--capture-child','123','--office-pid','200','--writer-root-capabilities-only','--writer-msaa-deadline','5']):
            with patch.object(sys, 'argv', ['fixed','--writer-active-shell','900','201',*args]), patch.object(ui, 'os', NS(name='nt')):
                with self.assertRaises(ValueError):
                    ui.main()
