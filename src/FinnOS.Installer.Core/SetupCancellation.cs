namespace FinnOS.Installer.Core;

/// <summary>
/// Settles whether a cancel request or the first disk change came first, so a
/// cancelled setup never goes on to change the disk.
/// </summary>
public sealed class SetupCancellation
{
    private const int Open = 0, Cancelled = 1, Committed = 2;
    private readonly CancellationTokenSource source = new();
    private int state;

    public CancellationToken Token => source.Token;

    /// <summary>Returns false once the disk is changing and setup can no longer stop.</summary>
    public bool TryCancel()
    {
        if (Interlocked.CompareExchange(ref state, Cancelled, Open) == Committed) return false;
        source.Cancel();
        return true;
    }

    internal void Commit()
    {
        if (Interlocked.CompareExchange(ref state, Committed, Open) == Cancelled)
            throw new OperationCanceledException(Token);
    }
}
