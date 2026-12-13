namespace OpenGeul.Office.Core;

public sealed class StandaloneSaveCloseIntent
{
    private sealed class SaveOperation(object worker)
    {
        internal object Worker { get; } = worker;
        internal bool CloseRequested { get; set; }
    }

    private readonly object gate = new();
    private SaveOperation? active;
    private SaveOperation? draining;
    private object? closingWorker;

    // The reply reader may only record intent. It must never invoke form code,
    // await a save, or post an already-consumed close to the UI queue.
    public bool TryConsumeNativeClose(object worker)
    {
        ArgumentNullException.ThrowIfNull(worker);
        lock (gate)
        {
            if (ReferenceEquals(closingWorker, worker) || ReferenceEquals(draining?.Worker, worker))
                return true;
            return RequestCloseLocked(worker);
        }
    }

    // Only the owning form starts or completes operations on its UI thread.
    public void SetClosingWorker(object? worker)
    {
        lock (gate) closingWorker = worker;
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
            active = draining = null;
            closingWorker = null;
        }
    }

    public async Task<bool> RunAsync(object worker, bool documentClosing, Func<Task<bool>> save,
        Func<object?> currentWorker, Func<bool> canClose, Func<Task> close)
    {
        ArgumentNullException.ThrowIfNull(worker);
        if (documentClosing) return await save();
        var operation = new SaveOperation(worker);
        lock (gate)
        {
            if (active is not null) throw new InvalidOperationException("A standalone save is already running.");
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
