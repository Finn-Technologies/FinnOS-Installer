namespace FinnOS.Installer.Core;

public interface IStorage
{
    DiskInfo GetWindowsDisk();
    DiskInfo GetDisk(Guid diskId);
    WindowsVolume GetWindowsVolume(DiskInfo disk);
    /// <summary>The largest size the partition can grow to in place.</summary>
    long GetMaximumSize(PartitionInfo partition);
    void Resize(PartitionInfo partition, long size);
    PartitionInfo CreatePartition(DiskInfo disk, long offset, long size, Guid type);
    void ClearSignatures(DiskInfo disk, PartitionInfo partition);
    void FormatFat32(PartitionInfo partition, string label);
    void Delete(PartitionInfo partition);
    string GetVolumePath(PartitionInfo partition);
    /// <summary>
    /// The partition's position in the table on the disk. Firmware identifies partitions
    /// by it, and Windows only renumbers partitions to match after a restart.
    /// </summary>
    int GetTableSlot(DiskInfo disk, PartitionInfo partition);
    IMountedImage MountImage(string path);
}

public interface IMountedImage : IDisposable
{
    string Root { get; }
}
