"""Bind the shell's native-close receipt to the tested per-worker save policy."""
from pathlib import Path
import unittest


SUITE = Path(__file__).resolve().parents[1]


class NativeSaveCloseIntentTests(unittest.TestCase):
    def setUp(self):
        self.form = (SUITE / 'shell/OfficeDocumentForm.cs').read_text(encoding='utf-8')
        self.worker = (SUITE / 'shell/Core/WorkerClient.cs').read_text(encoding='utf-8')

    def test_native_close_is_consumed_on_receipt_before_any_delayed_handler(self):
        self.assertEqual(self.worker.count('SaveCloseIntent.TryConsumeNativeClose(this)'), 1)
        guard = 'if (handler is not null && command == "close" && SaveCloseIntent.TryConsumeNativeClose(this)) continue;'
        received = self.worker.index('var handler = CommandReceived;')
        scheduled = self.worker.index('_ = Task.Run(', received)
        self.assertTrue(guard in self.worker[received:scheduled])
        self.assertEqual(self.worker.count('public StandaloneSaveCloseIntent SaveCloseIntent { get; } = new();'), 1)

    def test_same_worker_policy_handles_window_save_and_native_close(self):
        self.assertFalse('StandaloneSaveCloseIntent saveCloseIntent = new(' in self.form)
        self.assertEqual(self.form.count('worker.CommandReceived += OnWorkerCommand;'), 1)
        self.assertEqual(self.form.count('ownedWorker.CommandReceived -= OnWorkerCommand;'), 1)
        self.assertTrue('var saveCloseIntent = saveWorker.SaveCloseIntent;' in self.form)
        self.assertTrue('var saveCloseIntent = worker?.SaveCloseIntent;' in self.form)
        self.assertTrue('saveCloseIntent.RequestClose(worker)' in self.form)
        self.assertTrue('saveCloseIntent.RunAsync(saveWorker, closing,' in self.form)
        self.assertEqual(self.form.count('if (worker?.SaveCloseIntent is { } saveCloseIntent) saveCloseIntent.Invalidate();'), 2)

    def test_reentrant_native_close_suppressed_through_choice_save_and_cancellation(self):
        body = self.form.split('internal async Task<bool> RequestCloseAsync()', 1)[1].split(
            'private CloseChoice ChooseClose()', 1)[0]
        sequence = ('if (closing)', 'if (loading)', 'if (Disposing)', 'var saveCloseIntent = worker?.SaveCloseIntent;',
                    'if (busy)', 'saveCloseIntent.RequestClose(worker)', 'saveCloseIntent?.SetClosingWorker(worker);',
                    'closing = true;', 'await DocumentClose.TryAsync(', 'finally', 'closing = false;',
                    'saveCloseIntent?.SetClosingWorker(null);')
        positions = [body.find(part) for part in sequence]
        self.assertTrue(all(left < right for left, right in zip([-1] + positions, positions)))
