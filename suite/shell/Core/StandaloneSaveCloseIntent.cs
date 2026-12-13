using System.Runtime.CompilerServices;

namespace OpenGeul.Office.Core;

public sealed class StandaloneSaveCloseIntent
{
    private sealed class SaveOperation(object worker, WorkerCommand? delivery = null)
    {
        internal object Worker { get; } = worker;
        internal WorkerCommand? Delivery { get; } = delivery;
        internal bool CloseRequested { get; set; }
        internal bool RejectedAdjacentSave { get; set; }
    }

    private readonly object gate = new();
    // Each exact delivery can start once. Unrelated UI commands break
    // close adjacency without revoking earlier, still legitimate saves.
    // Weak keys do not retain abandoned UI callbacks.
    private readonly ConditionalWeakTable<WorkerCommand, object> admissions = new();
    private SaveOperation? queued;
    private SaveOperation? active;
    private SaveOperation? draining;
    private object? closingWorker;

    // Only adjacent native events share a pre-UI reservation. Replies do
    // not end an epoch. Use reference identity, never diagnostic sequence alone.
    internal void ObserveCommand(object worker, WorkerCommand delivery)
    {
        lock (gate)
        {
            if (delivery.Command == "close") return;
            queued = null;
            var nativeSave = ReferenceEquals(delivery.SaveSender, worker) && (delivery.Command is "save" or "saveAs");
            if (active is not null && ReferenceEquals(active.Worker, worker))
            {
                // A busy save is never admitted. Its adjacent native closes
                // must not migrate to the earlier save, even after UI rejection.
                active.RejectedAdjacentSave = nativeSave;
            }
            if (active is null && draining is null && closingWorker is null && nativeSave)
            {
                admissions.Add(delivery, worker);
                queued = new SaveOperation(worker, delivery);
            }
        }
    }

    internal void RejectSave(WorkerCommand delivery)
    {
        lock (gate)
        {
            admissions.Remove(delivery);
            RejectQueuedSaveLocked(delivery);
        }
    }

    private void RejectQueuedSaveLocked(WorkerCommand delivery)
    {
        // B was admitted before A started. A late rejection must not change
        // the close boundary after another command has replaced B.
        if (queued is null || !ReferenceEquals(queued.Delivery, delivery)) return;
        if (active is not null && ReferenceEquals(active.Worker, queued.Worker))
            active.RejectedAdjacentSave = true;
        queued = null;
    }

    // The reply reader may only record intent. It must never invoke form code,
    // await a save, or post an already-consumed close to the UI queue.
    public bool TryConsumeNativeClose(object worker)
    {
        ArgumentNullException.ThrowIfNull(worker);
        lock (gate)
        {
            if (ReferenceEquals(closingWorker, worker) || ReferenceEquals(draining?.Worker, worker))
                return true;
            if (active is not null && active.RejectedAdjacentSave && ReferenceEquals(active.Worker, worker))
                return true;
            if (queued is null || !ReferenceEquals(queued.Worker, worker)) return RequestCloseLocked(worker);
            queued.CloseRequested = true;
            return true;
        }
    }

    // Only the owning form starts or completes operations on its UI thread.
    public void SetClosingWorker(object? worker)
    {
        lock (gate)
        {
            admissions.Clear();
            queued = null;
            closingWorker = worker;
        }
    }

    public bool RequestClose(object worker)
    {
        lock (gate) return RequestCloseLocked(worker);
    }

    private bool RequestCloseLocked(object worker)
    {
        if (active is null || !ReferenceEquals(active.Worker, worker)) return false;
        active.CloseRequested = true;
        return true;
    }

    public void Invalidate()
    {
        lock (gate)
        {
            admissions.Clear();
            queued = active = draining = null;
            closingWorker = null;
        }
    }

    public Task<bool> RunAsync(object worker, bool documentClosing, Func<Task<bool>> save,
        Func<object?> currentWorker, Func<bool> canClose, Func<Task> close) =>
        RunWithDeliveryAsync(worker, documentClosing, save, currentWorker, canClose, close, null);

    public async Task<bool> RunWithDeliveryAsync(object worker, bool documentClosing, Func<Task<bool>> save,
        Func<object?> currentWorker, Func<bool> canClose, Func<Task> close, WorkerCommand? delivery)
    {
        ArgumentNullException.ThrowIfNull(worker);
        if (delivery is not null)
        {
            if (!ReferenceEquals(delivery.SaveSender, worker) ||
                !ReferenceEquals(delivery.SaveSender?.SaveCloseIntent, this)) return false;
            if (documentClosing || !ReferenceEquals(currentWorker(), worker))
            {
                delivery.RejectSave();
                return false;
            }
        }
        if (documentClosing) return await save();
        var operation = new SaveOperation(worker);
        lock (gate)
        {
            if (delivery is not null)
            {
                if (!admissions.Remove(delivery)) return false;
                if (active is not null || draining is not null || closingWorker is not null)
                {
                    RejectQueuedSaveLocked(delivery);
                    return false;
                }
                if (queued is not null && ReferenceEquals(queued.Delivery, delivery) &&
                    ReferenceEquals(queued.Worker, worker))
                {
                    operation.CloseRequested = queued.CloseRequested;
                    queued = null;
                }
            }
            else
            {
                if (active is not null) throw new InvalidOperationException("A standalone save is already running.");
                queued = null;
            }
            active = operation;
        }
        var saved = false;
        try
        {
            saved = await save();
            return saved;
        }
        finally
        {
            var drain = false;
            lock (gate)
            {
                if (ReferenceEquals(active, operation))
                {
                    active = null;
                    drain = saved && operation.CloseRequested;
                    if (drain) draining = operation;
                }
            }
            if (drain)
            {
                try
                {
                    if (ReferenceEquals(currentWorker(), operation.Worker) && canClose())
                        await close();
                }
                finally
                {
                    lock (gate)
                    {
                        if (ReferenceEquals(draining, operation)) draining = null;
                    }
                }
            }
        }
    }
}
