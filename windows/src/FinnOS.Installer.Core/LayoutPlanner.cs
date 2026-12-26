namespace FinnOS.Installer.Core;

/// <summary>Exact byte ranges for the new layout. Everything lies inside the old Windows partition.</summary>
public sealed record InstallLayout(
    long WindowsSize, long SetupOffset, long SetupSize, long FinnOffset, long FinnSize);

public sealed record SpaceLimits(long Minimum, long Maximum, long Suggested)
{
    public bool IsPossible => Maximum >= Minimum;
}

public static class LayoutPlanner
{
    public const long SetupSize = 3 * ByteSize.GiB;
    public const long MinimumFinnSize = 20 * ByteSize.GiB;
    /// <summary>Free space Windows always keeps for updates and its page file.</summary>
    public const long WindowsReserve = 10 * ByteSize.GiB;
    private const long PreferredFinnSize = 64 * ByteSize.GiB;

    /// <param name="pending">Space on the Windows drive that will be used before the disk changes.</param>
    public static SpaceLimits GetLimits(WindowsVolume windows, long pending = 0)
    {
        long byFreeSpace = windows.FreeSpace - WindowsReserve;
        long byLayout = windows.Partition.Size - windows.MinimumSize;
        // One MiB at each end covers partitions that do not start on a MiB boundary.
        long maximum = Math.Min(byFreeSpace, byLayout) - pending - SetupSize - 2 * ByteSize.MiB;
        maximum = Math.Max(0, maximum / ByteSize.GiB * ByteSize.GiB);
        long suggested = Math.Clamp(maximum / 2 / ByteSize.GiB * ByteSize.GiB,
            MinimumFinnSize, PreferredFinnSize);
        return new SpaceLimits(MinimumFinnSize, maximum, Math.Min(suggested, maximum));
    }

    public static InstallLayout Create(WindowsVolume windows, long finnSize)
    {
        var limits = GetLimits(windows);
        if (finnSize < limits.Minimum || finnSize > limits.Maximum)
            throw new ArgumentOutOfRangeException(nameof(finnSize));

        var old = windows.Partition;
        long finnEnd = ByteSize.AlignDown(old.End);
        long finnOffset = ByteSize.AlignDown(finnEnd - finnSize);
        long setupOffset = finnOffset - SetupSize;
        // Resize takes a size, so the end is aligned only relative to the start.
        long windowsSize = ByteSize.AlignDown(setupOffset - old.Offset);
        var layout = new InstallLayout(windowsSize, setupOffset, SetupSize, finnOffset, finnEnd - finnOffset);

        if (windowsSize < windows.MinimumSize || old.Offset + windowsSize > setupOffset || finnEnd > old.End)
            throw new InvalidOperationException("The planned layout does not fit inside the Windows partition.");
        return layout;
    }
}
