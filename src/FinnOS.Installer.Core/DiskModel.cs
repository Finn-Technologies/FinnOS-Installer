namespace FinnOS.Installer.Core;

public sealed record PartitionInfo(
    int Number, Guid Id, Guid Type, long Offset, long Size, char? DriveLetter)
{
    public static readonly Guid EfiSystem = new("c12a7328-f81f-11d2-ba4b-00a0c93ec93b");
    public static readonly Guid BasicData = new("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7");
    public static readonly Guid LinuxFilesystem = new("0fc63daf-8483-4772-8e79-3d69d8477de4");

    public long End => Offset + Size;
}

public sealed record DiskInfo(
    int Number, Guid Id, string Name, long Size, bool IsGpt, bool IsManaged, int SectorSize,
    IReadOnlyList<PartitionInfo> Partitions)
{
    public PartitionInfo? Efi => Partitions.FirstOrDefault(p => p.Type == PartitionInfo.EfiSystem);
}

/// <summary>What the Windows partition can give up, as reported by Windows.</summary>
public sealed record WindowsVolume(PartitionInfo Partition, long FreeSpace, long MinimumSize);
