"""The JSONL sender must not wait for a shell save acknowledgement before close."""
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

SUITE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SUITE / 'worker'))
from dispatch import DispatchRouter
from office_worker import serve
from session import DocumentSession, FACTORIES


class PendingNativeSaveTests(unittest.TestCase):
    def test_real_worker_flushes_both_before_another_request(self):
        for save in ('Save', 'SaveAs'):
            with self.subTest(save=save):
                class Output(StringIO):
                    def flush(self):
                        messages.append(json.loads(self.getvalue().splitlines()[-1]))
                class Backend:
                    def set_command_handler(self, handler):
                        self.router = DispatchRouter(handler)
                    def attach(self, *args):
                        return {'childHwnd': 12}
                    def status(self):
                        return {'modified': True}
                class EndOfSample(Exception):
                    pass
                class Input:
                    def readline(self, limit):
                        if not messages:
                            return json.dumps(dict(id=1, command='attach',
                                args=dict(module='calc', parentHwnd=11, width=900, height=600)))+'\n'
                        self.assert_ready()
                        for cmd in (save, 'CloseDoc'):
                            backend.router.dispatch(SimpleNamespace(Complete='.uno:'+cmd), ())
                        raise EndOfSample()
                messages = []
                backend = Backend()
                session = DocumentSession(SUITE, {'calc': {'factory': FACTORIES['calc']}}, lambda _:backend)
                stream = Input()
                stream.assert_ready = lambda:self.assertEqual((len(messages), messages[0]['ok']), (1, True))
                with self.assertRaises(EndOfSample):
                    serve(session, stream, Output())
                self.assertEqual(messages[1:], [
                    dict(event='command', command='saveAs' if save == 'SaveAs' else 'save', module='calc'),
                    dict(event='command', command='close', module='calc')])

    def test_save_identity_crosses_both_queues_and_rejection_drops_only_that_delivery(self):
        worker = (SUITE/'shell/Core/WorkerClient.cs').read_text()
        form = (SUITE/'shell/OfficeDocumentForm.cs').read_text()
        before, after = worker.split('_ = Task.Run(', 1)
        self.assertIn('SaveCloseIntent.ObserveCommand(this, delivery);', before)
        self.assertIn('handler(delivery);', after)
        self.assertIn('delivery.RejectSave();', after)
        self.assertEqual(form.count('command.RejectSave();'), 4)
        self.assertIn('command.HasForeignSaveSender(worker)', form)
        self.assertIn('SaveDocumentAsync(false, command.DiagnosticSequence, command)', form)
        self.assertIn('SaveDocumentAsync(true, command.DiagnosticSequence, command)', form)
        self.assertIn('saveCloseIntent.RunWithDeliveryAsync(saveWorker, closing, save, () => worker, canClose, close, delivery)', form)
        policy = (SUITE/'shell/Core/StandaloneSaveCloseIntent.cs').read_text()
        self.assertEqual(policy.count('Task<bool> RunAsync('), 1)
        self.assertIn('delivery?.RejectSave();', form)

    def test_admission_is_single_use_and_distinct_from_the_adjacent_close(self):
        source = (SUITE/'shell/Core/StandaloneSaveCloseIntent.cs').read_text()
        self.assertTrue('ConditionalWeakTable<WorkerCommand, object>' in source)
        self.assertTrue('admissions.Add(delivery, worker);' in source)
        self.assertTrue('if (!admissions.Remove(delivery)) return false;' in source)
        self.assertEqual(source.count('admissions.Clear();'), 2)
        body = source.split('public async Task<bool> RunWithDeliveryAsync(', 1)[1].split('active = operation;', 1)[0]
        self.assertTrue('ReferenceEquals(queued.Delivery, delivery)' in body)
        self.assertTrue('operation.CloseRequested = queued.CloseRequested;\n                    queued = null;\n                }' in body)
        self.assertLess(body.index('admissions.Remove(delivery)'), body.index('queued.CloseRequested'))

    def test_busy_save_rejection_is_scoped_to_native_close_on_this_operation(self):
        source = (SUITE / 'shell/Core/StandaloneSaveCloseIntent.cs').read_text()
        observe = source.split('internal void ObserveCommand(', 1)[1].split('internal void RejectSave(', 1)[0]
        receive = source.split('public bool TryConsumeNativeClose(', 1)[1].split('public void SetClosingWorker(', 1)[0]
        explicit = source.split('public bool RequestClose(', 1)[1].split('public void Invalidate(', 1)[0]
        self.assertIn('active.RejectedAdjacentSave =', observe)
        self.assertLess(observe.index('if (delivery.Command == "close") return;'),
                        observe.index('active.RejectedAdjacentSave ='))
        self.assertIn('ReferenceEquals(active.Worker, worker)', observe)
        self.assertIn('ReferenceEquals(delivery.SaveSender, worker)', observe)
        self.assertIn('active.RejectedAdjacentSave', receive)
        self.assertLess(receive.index('active.RejectedAdjacentSave'), receive.index('RequestCloseLocked(worker)'))
        self.assertNotIn('RejectedAdjacentSave', explicit)

    def test_both_busy_rejections_keep_only_the_matching_native_close_boundary(self):
        source = (SUITE / 'shell/Core/StandaloneSaveCloseIntent.cs').read_text()
        helper = source.split('private void RejectQueuedSaveLocked(', 1)
        self.assertEqual(len(helper), 2)
        logic = helper[1].split('\n    }', 1)[0]
        checks = ('!ReferenceEquals(queued.Delivery, delivery)', 'ReferenceEquals(active.Worker, queued.Worker)',
                  'active.RejectedAdjacentSave = true;', 'queued = null;')
        order = [logic.index(item) for item in checks]
        self.assertEqual(order, sorted(order))
        ui = source.split('internal void RejectSave(', 1)[1].split('\n    }', 1)[0]
        self.assertIn('RejectQueuedSaveLocked(delivery);', ui)
        policy = source.split('if (!admissions.Remove(delivery)) return false;', 1)[1]
        self.assertLess(policy.index('RejectQueuedSaveLocked(delivery);'),
                        policy.index('operation.CloseRequested = queued.CloseRequested;'))
