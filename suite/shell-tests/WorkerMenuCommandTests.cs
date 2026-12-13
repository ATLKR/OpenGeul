using System.Collections.Concurrent;
using System.Diagnostics;
using OpenGeul.Office.Core;

public static class WorkerMenuCommandTests
{
    public static IEnumerable<(string Name, Func<Task> Run)> Cases()
    {
        yield return ("Back-to-back Save and Close before UI admission close once on success", () =>
            CheckQueuedSaveAsync("save", "success"));
        yield return ("Back-to-back Save As and Close disappear on picker cancellation", () =>
            CheckQueuedSaveAsync("saveAs", "cancel"));
        yield return ("Rejected UI delivery cannot arm the next close", () =>
            CheckQueuedSaveAsync("save", "guard"));
        yield return ("Replacement worker cannot inherit the original queued save", () =>
            CheckQueuedSaveAsync("save", "replace"));
        yield return ("Earlier Save execution cannot consume a later Save As close", () =>
            CheckNewerDeliveryAsync(closeFirst: false, order: "older"));
        yield return ("Reordered earlier Save cannot consume the same close twice", () =>
            CheckNewerDeliveryAsync(closeFirst: false, order: "newer"));
        yield return ("A close before a second Save As never migrates to it", () =>
            CheckNewerDeliveryAsync(closeFirst: true, order: "older"));
        yield return ("Invalidation revokes even a delayed Save As on the same worker", () =>
            CheckQueuedSaveAsync("saveAs", "invalidate"));
        yield return ("Cancelled window close cannot revive an earlier pending Save As", () =>
            CheckQueuedSaveAsync("saveAs", "window"));
        yield return ("A later queued Save As owns its own close, even if the older delivery is rejected", () =>
            CheckNewerDeliveryAsync(closeFirst: false));
        yield return ("Close on the first queued Save cannot migrate to the next Save As", () =>
            CheckNewerDeliveryAsync(closeFirst: true));
        yield return ("A failed native save does not retain its pending close", () =>
            CheckQueuedSaveAsync("save", "fail"));
        yield return ("An intervening Home ends the queued save epoch", () =>
            CheckQueuedSaveAsync("save", "intervene"));
        yield return ("A busy Save As cannot lend its close to the in-flight native save", () =>
            CheckBusySaveAsync("delayed"));
        yield return ("Early UI rejection of a busy Save As still consumes its adjacent close", () =>
            CheckBusySaveAsync("rejected"));
        yield return ("A busy Save As does not revoke an earlier adjacent native close", () =>
            CheckBusySaveAsync("prior"));
        yield return ("A window close remains independent of a rejected busy Save As", () =>
            CheckBusySaveAsync("window"));
        yield return ("Cancelling the original save discards all pending close requests", () =>
            CheckBusySaveAsync("cancel"));
        yield return ("UI rejection of prequeued B cannot send B's native close to active A", () =>
            CheckBusySaveAsync("queued-ui"));
        yield return ("Policy rejection of prequeued B cannot send B's native close to active A", () =>
            CheckBusySaveAsync("queued-policy"));
        yield return ("A stale prequeued rejection cannot suppress a later unrelated close", () =>
            CheckBusySaveAsync("stale"));
        yield return ("Native close read before the save reply drains once with UI delivery held", () =>
            CheckNativeSaveCloseAsync(picker: false, saved: true));
        yield return ("Native close during a simulated picker drains once when the subsequent save succeeds", () =>
            CheckNativeSaveCloseAsync(picker: true, saved: true));
        yield return ("Native close during a simulated picker does not survive cancellation", () =>
            CheckNativeSaveCloseAsync(picker: true, saved: false));
        yield return ("Worker forwards native Home Exit and HWP creation to the owning application", async () =>
        {
            await WithWorker(async client =>
            {
                var events = new ConcurrentBag<WorkerCommand>();
                var complete = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
                client.CommandReceived += command =>
                {
                    events.Add(command);
                    if (events.Count == 3) complete.TrySetResult(true);
                };
                await client.SendAsync("menu-events", new { });
                try { await complete.Task.WaitAsync(TimeSpan.FromSeconds(3)); }
                catch (TimeoutException) { throw new Exception("Native Home or Exit was dropped by the worker command boundary"); }
                var actual = events.Select(e => e.Command + ":" + e.Module).Order().ToArray();
                if (!actual.SequenceEqual(new[] { "exit:writer", "home:writer", "new:hwp" }))
                    throw new Exception("Native application commands changed their owner or scope");
            });
        });
        yield return ("Worker preserves the native integration error code for safe session termination", async () =>
        {
            await WithWorker(async client =>
            {
                SuiteException? failure = null;
                try { await client.SendAsync("menu-error", new { }); }
                catch (SuiteException error) { failure = error; }
                if (failure is null || !Equals(typeof(SuiteException).GetProperty("WorkerCode")?.GetValue(failure), "native_menu_unavailable"))
                    throw new Exception("The worker boundary lost the native menu failure classification");
            });
        });
    }

    private static Task CheckNewerDeliveryAsync(bool closeFirst, string order = "reject") => WithWorker(async client =>
    {
        var first = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        var second = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        client.CommandReceived += command =>
        {
            if (command.Command == "save") first.TrySetResult(command);
            if (command.Command == "saveAs") second.TrySetResult(command);
        };
        await client.SendAsync("two-saves", new { closeFirst });
        var older = await first.Task.WaitAsync(TimeSpan.FromSeconds(3));
        var newer = await second.Task.WaitAsync(TimeSpan.FromSeconds(3));
        if (older.DiagnosticSequence != 1 || newer.DiagnosticSequence != (closeFirst ? 3 : 2))
            throw new Exception("Unexpected queued save sequence");
        var policy = client.SaveCloseIntent;
        var saves = 0; var closes = 0;
        Task<bool> Admit(WorkerCommand cmd) => policy.RunWithDeliveryAsync(client, false,
            () => { saves++; return Task.FromResult(true); }, () => client, () => true,
            () => { closes++; return Task.CompletedTask; }, cmd);
        if (order == "reject") older.RejectSave();
        if (order == "older" && (!await Admit(older) || closes != 0))
            throw new Exception("The first Save stole a second Save As close");
        (newer with { }).RejectSave();
        if (await Admit(newer with { })) throw new Exception("A value-equal command claimed another delivery");
        if (!await Admit(newer) || closes != (closeFirst ? 0 : 1))
            throw new Exception("A close crossed queued save identities");
        if (order == "newer" && !await Admit(older))
            throw new Exception("Reordered valid save was dropped without a close transition");
        if (await Admit(older) || await Admit(newer) || saves != (order == "reject" ? 1 : 2)
            || closes != (closeFirst ? 0 : 1))
            throw new Exception("A delivery was admitted more than once");
    });

    private static Task CheckQueuedSaveAsync(string verb, string outcome) => WithWorker(async client =>
    {
        var save = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        var ordinary = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        var intervened = outcome == "intervene";
        var policy = client.SaveCloseIntent;
        client.CommandReceived += command =>
        {
            if (command.Command == verb) save.TrySetResult(command);
            if (command.Command == "close") ordinary.TrySetResult(command);
        };
        // Block only consumption by this fake UI. The worker emits both lines
        // before the reply, so the reader can finish without awaiting admission.
        await client.SendAsync("queued-save", new { verb, intervened });
        var delivery = await save.Task.WaitAsync(TimeSpan.FromSeconds(3));
        if (delivery.HasForeignSaveSender(client) || !delivery.HasForeignSaveSender(null) ||
            delivery.DiagnosticSequence != 1 || policy.TryConsumeNativeClose(new object()))
            throw new Exception("Queued save identity changed");
        var saves = 0; var closes = 0;
        Task<bool> Save() { saves++; return Task.FromResult(outcome is not ("cancel" or "fail")); }
        Task Close() { closes++; return Task.CompletedTask; }
        if (outcome == "guard") delivery.RejectSave();
        if (outcome == "invalidate") policy.Invalidate();
        if (outcome == "window")
        {
            policy.SetClosingWorker(client);  // WM_CLOSE before BeginInvoke
            policy.SetClosingWorker(null);    // user cancelled the close dialog
        }
        object current = outcome == "replace" ? new object() : client;
        var result = await policy.RunWithDeliveryAsync(client, false, Save, () => current, () => true, Close, delivery);
        var expectedSaves = outcome is "guard" or "replace" or "invalidate" or "window" ? 0 : 1;
        if (result != (outcome is "success" or "intervene") ||
            await policy.RunWithDeliveryAsync(client, false, Save, () => client, () => true, Close, delivery) ||
            saves != expectedSaves || closes != (outcome == "success" ? 1 : 0))
            throw new Exception("The queued close crossed a delivery boundary");
        if (policy.TryConsumeNativeClose(client)) throw new Exception("Queued save outlived its UI delivery");
        var before = closes;
        await policy.RunAsync(client, false, () => Task.FromResult(true), () => client, () => true, Close);
        if (closes != before) throw new Exception("An unrelated save inherited the queued close");
        if (!intervened) await client.SendAsync("status", new { });
        var received = await ordinary.Task.WaitAsync(TimeSpan.FromSeconds(3));
        if (received != new WorkerCommand("close", "calc", intervened ? 3 : 4))
            throw new Exception("Unexpected ordinary close identity");
    });

    private static Task CheckBusySaveAsync(string scenario) => WithWorker(async client =>
    {
        var first = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        var second = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        var idle = new TaskCompletionSource<WorkerCommand>(TaskCreationOptions.RunContinuationsAsynchronously);
        client.CommandReceived += cmd =>
        {
            if (cmd.Command == "save") first.TrySetResult(cmd);
            if (cmd.Command == "saveAs") second.TrySetResult(cmd);
            if (cmd.Command == "close") idle.TrySetResult(cmd);
        };
        await client.SendAsync("single-save", new { verb = "save" });
        var a = await first.Task.WaitAsync(TimeSpan.FromSeconds(3));
        var prequeued = scenario is "queued-ui" or "queued-policy" or "stale";
        // The reader has issued both saves before the UI starts A.
        if (prequeued) await client.SendAsync("single-save", new { verb = "saveAs" });
        var policy = client.SaveCloseIntent;
        var closes = 0;
        Task Close() { closes++; return Task.CompletedTask; }
        var saved = await policy.RunWithDeliveryAsync(client, false, async () =>
        {
            // Keep A active across actual reader boundaries. B must not run.
            if (scenario is "prior" or "cancel") await client.SendAsync("status", new { });
            if (prequeued)
            {
                var pending = await second.Task.WaitAsync(TimeSpan.FromSeconds(3));
                if (scenario == "stale")
                {
                    // B's first close is consumed. Home ends adjacency before the late rejection.
                    await client.SendAsync("status", new { holdUi = true });
                }
                if (scenario == "queued-policy")
                {
                    if (await policy.RunWithDeliveryAsync(client, false, () => throw new Exception("Save B ran"),
                            () => client, () => true, Close, pending))
                        throw new Exception("Busy Save As was accepted");
                }
                else pending.RejectSave();
                await client.SendAsync("status", new { });
            }
            else if (scenario == "rejected")
            {
                await client.SendAsync("single-save", new { verb = "saveAs" });
                (await second.Task.WaitAsync(TimeSpan.FromSeconds(3))).RejectSave();
                await client.SendAsync("status", new { });
            }
            else
            {
                // B and its duplicate closes are read before the reply, with UI delivery held.
                await client.SendAsync("queued-save", new { verb = "saveAs", intervened = false });
            }
            if (policy.TryConsumeNativeClose(new object()) || closes != 0)
                throw new Exception("Ownership changed or save A was interrupted");
            if (scenario == "window" && !policy.RequestClose(client))
                throw new Exception("A real window close was discarded");
            return scenario != "cancel";
        }, () => client, () => true, Close, a);
        var b = await second.Task.WaitAsync(TimeSpan.FromSeconds(3));
        var expected = scenario is "window" or "prior" or "stale" ? 1 : 0;
        if (saved != (scenario != "cancel") || closes != expected)
            throw new Exception("Rejected Save As changed the prior save's close intent");
        if (await policy.RunWithDeliveryAsync(client, false, () => throw new Exception("Busy save revived"),
                () => client, () => true, Close, b))
            throw new Exception("Busy Save As gained admission");
        await client.SendAsync("status", new { });
        var next = await idle.Task.WaitAsync(TimeSpan.FromSeconds(3));
        var offset = scenario == "stale" ? 4 : (prequeued || scenario == "rejected" ? 2 : 3);
        if (next.DiagnosticSequence != b.DiagnosticSequence + offset || closes != expected)
            throw new Exception("A busy close leaked to the UI or a fresh idle close was suppressed");
    });

    private static Task CheckNativeSaveCloseAsync(bool picker, bool saved) => WithWorker(async client =>
    {
        var ui = new ConcurrentQueue<WorkerCommand>();
        var home = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var idle = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var marker = new WorkerCommand("home", "calc", 2);
        var normalClose = new WorkerCommand("close", "calc", 3);
        client.CommandReceived += command =>
        {
            // Hold UI delivery. The handler never requests or consumes a close.
            ui.Enqueue(command);
            if (command == marker) home.TrySetResult(true);
            if (command == normalClose) idle.TrySetResult(true);
        };

        var checks = 0;
        var closes = 0;
        bool CanClose() { checks++; return true; }
        Task Close() { closes++; return Task.CompletedTask; }
        var policy = client.SaveCloseIntent;
        var result = await policy.RunAsync(client, false, async () =>
        {
            // The single stdout reader must process close #1 and home #2 before
            // this reply. Both picker outcomes use the same synthetic fence.
            await client.SendAsync(picker ? "status" : "save", new { holdUi = true });
            await home.Task.WaitAsync(TimeSpan.FromSeconds(3));
            if (checks != 0 || closes != 0 || !ui.ToArray().SequenceEqual(new[] { marker }))
                throw new Exception("Close interrupted the pending save or escaped into the UI queue");
            if (picker && saved) await client.SendAsync("save", new { }); // no second event
            return saved;
        }, () => client, CanClose, Close);
        var expected = saved ? 1 : 0;
        if (result != saved || checks != expected || closes != expected)
            throw new Exception("Wrong close handoff after save or cancellation");
        if (!await policy.RunAsync(client, false, () => Task.FromResult(true), () => client, CanClose, Close)
            || checks != expected || closes != expected)
            throw new Exception("A later save inherited the previous close");

        // The reader fence is not a Task.Run barrier. Wait for the positive
        // idle delivery as well, then inspect the events actually queued.
        await client.SendAsync("status", new { });
        await idle.Task.WaitAsync(TimeSpan.FromSeconds(3));
        if (!ui.ToArray().SequenceEqual(new[] { marker, normalClose }))
            throw new Exception("Only home and the new idle close should reach the UI queue");
    });

    public static async Task<int> RunAsync()
    {
        var errors = new List<Exception>(); var count = 0;
        foreach (var (name, run) in Cases())
        {
            try { await run(); count++; }
            catch (Exception error) { errors.Add(new Exception(name, error)); }
        }
        if (errors.Count > 0) throw new AggregateException(errors);
        return count;
    }

    private static async Task WithWorker(Func<WorkerClient, Task> run)
    {
        var folder = Path.Combine(Path.GetTempPath(), "opengeul-menu-client-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        WorkerClient? client = null;
        try
        {
            var script = Path.Combine(folder, "worker.py");
            File.WriteAllText(script, """
                import json,sys
                for line in sys.stdin:
                    request=json.loads(line)
                    if request['command']=='status' or (request['command']=='save' and request['args'].get('holdUi')):
                        print(json.dumps(dict(event='command',command='close',module='calc')),flush=True)
                        if request['args'].get('holdUi'):
                            print(json.dumps(dict(event='command',command='home',module='calc')),flush=True)
                    if request['command']=='single-save':
                        print(json.dumps(dict(event='command',command=request['args']['verb'],module='calc')),flush=True)
                    if request['command']=='two-saves':
                        commands=['save','close','saveAs'] if request['args']['closeFirst'] else ['save','saveAs','close']
                        for command in commands:
                            print(json.dumps(dict(event='command',command=command,module='calc')),flush=True)
                    if request['command']=='queued-save':
                        middle=['home'] if request['args']['intervened'] else ['close']
                        for command in [request['args']['verb'], *middle, 'close']:
                            print(json.dumps(dict(event='command',command=command,module='calc')),flush=True)
                    if request['command']=='menu-events':
                        for command,module in [('new','hwp'),('home','writer'),('exit','writer')]:
                            print(json.dumps(dict(event='command',command=command,module=module)),flush=True)
                    if request['command']=='menu-error':
                        print(json.dumps(dict(id=request['id'],ok=False,error=dict(code='native_menu_unavailable',message='synthetic menu failure'))),flush=True)
                    else:
                        print(json.dumps(dict(id=request['id'],ok=True,result={})),flush=True)
                    if request['command']=='shutdown':break
                """);
            var start = new ProcessStartInfo { FileName = OperatingSystem.IsWindows() ? "python" : "python3" };
            start.ArgumentList.Add("-u"); start.ArgumentList.Add(script);
            client = WorkerClient.Start(start, TimeSpan.FromSeconds(5));
            await run(client);
        }
        finally
        {
            if (client is not null) await client.DisposeAsync();
            Directory.Delete(folder, recursive: true);
        }
    }
}
