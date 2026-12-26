using FinnOS.Installer.Core;

namespace FinnOS.Installer.Core.Tests;

/// <summary>A PC whose partition table lives in memory and whose volumes are folders.</summary>
internal sealed class FakePc : IStorage, IFirmware, ISystemInfo, IDisposable
{
    public static readonly Guid DiskId = Guid.NewGuid();
    private readonly string root = Directory.CreateTempSubdirectory("finnos-installer-").FullName;
    private readonly List<PartitionInfo> partitions = [];

    public FakePc()
    {
        Add(1, PartitionInfo.EfiSystem, ByteSize.MiB, 100 * ByteSize.MiB);
        Add(2, new Guid("e3c9e316-0b5c-4db8-817d-f92df00215ae"), 101 * ByteSize.MiB, 16 * ByteSize.MiB);
        Add(3, PartitionInfo.BasicData, 117 * ByteSize.MiB, 200 * ByteSize.GiB + 4096, 'C');
        Add(4, new Guid("de94bba4-06d1-4d40-a16a-bfd50179d6ac"), 201 * ByteSize.GiB, ByteSize.GiB);
        string boot = Path.Combine(GetVolumePath(partitions[0]), "EFI", "Microsoft", "Boot");
        Directory.CreateDirectory(boot);
        File.WriteAllText(Path.Combine(boot, "bootmgfw.efi"), "windows");
        foreach (string file in new[] { "EFI/BOOT/BOOTX64.EFI", "finn/boot/x86_64/vmlinuz-linux",
            "finn/boot/x86_64/initramfs-linux.img", "finn/x86_64/airootfs.sfs", "finn/x86_64/airootfs.sha512" })
        {
            string path = Path.Combine(root, "iso", file);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, file);
        }
    }

    public string DataFolder => Path.Combine(root, "data");
    public string EfiFolder => GetVolumePath(partitions[0]);
    public IReadOnlyList<PartitionInfo> Table => partitions.OrderBy(p => p.Offset).ToList();
    public Dictionary<ushort, byte[]> BootEntries { get; } = [];
    public ushort? BootNext { get; private set; }
    public long FreeSpace { get; set; } = 120 * ByteSize.GiB;
    public string? FailAt { get; set; }

    public SetupEngine CreateEngine() => new(this, this, this, new ImageDownloader(new HttpClient()), DataFolder);

    private void Add(int number, Guid type, long offset, long size, char? letter = null) =>
        partitions.Add(new PartitionInfo(number, Guid.NewGuid(), type, offset, size, letter));

    private void Step(string name)
    {
        if (FailAt != name) return;
        FailAt = null;
        throw new SetupException($"{name} failed.");
    }

    public DiskInfo GetWindowsDisk() => GetDisk(DiskId);

    public DiskInfo GetDisk(Guid diskId) =>
        new(0, DiskId, "Test disk", 202 * ByteSize.GiB + 2 * ByteSize.MiB, true, false, 512, Table);

    public WindowsVolume GetWindowsVolume(DiskInfo disk) =>
        new(disk.Partitions.Single(p => p.DriveLetter == 'C'), FreeSpace, 210 * ByteSize.GiB - FreeSpace);

    public long GetMaximumSize(PartitionInfo partition) =>
        Table.First(p => p.Offset > partition.Offset).Offset - partition.Offset;

    public void Resize(PartitionInfo partition, long size)
    {
        Step("Resize");
        Assert.True(size <= GetMaximumSize(partition), "a resize overlapped the next partition");
        partitions[partitions.FindIndex(p => p.Id == partition.Id)] = partition with { Size = size };
    }

    public PartitionInfo CreatePartition(DiskInfo disk, long offset, long size, Guid type)
    {
        Step(type == PartitionInfo.LinuxFilesystem ? "CreateFinn" : "CreateSetup");
        Assert.DoesNotContain(partitions, p => p.Offset < offset + size && offset < p.End);
        Add(partitions.Max(p => p.Number) + 1, type, offset, size);
        return partitions[^1];
    }

    public void ClearSignatures(DiskInfo disk, PartitionInfo partition) =>
        Assert.Equal(PartitionInfo.LinuxFilesystem, partition.Type);

    public void FormatFat32(PartitionInfo partition, string label) => Step("Format");

    public void Replace(PartitionInfo partition) =>
        partitions[partitions.FindIndex(p => p.Id == partition.Id)] = partition with { Id = Guid.NewGuid() };

    public void Delete(PartitionInfo partition) => partitions.RemoveAll(p => p.Id == partition.Id);

    public string GetVolumePath(PartitionInfo partition) =>
        Directory.CreateDirectory(Path.Combine(root, partition.Id.ToString())).FullName;

    // Like Windows, numbers new partitions last although the table is sorted by position.
    public int GetTableSlot(DiskInfo disk, PartitionInfo partition) =>
        Table.ToList().FindIndex(p => p.Id == partition.Id) + 1;

    public IMountedImage MountImage(string path)
    {
        Step("Mount");
        return new Image(Path.Combine(root, "iso"));
    }

    public bool IsUefi { get; set; } = true;
    public bool IsSecureBootOn { get; set; }

    public ushort AddEntry(byte[] loadOption)
    {
        Step("AddEntry");
        BootEntries[0x1FFF] = loadOption;
        return 0x1FFF;
    }

    public void RequestOneTimeBoot(ushort entry)
    {
        Step("BootNext");
        BootNext = entry;
    }

    public void RemoveEntry(ushort entry, string description)
    {
        BootEntries.Remove(entry);
        BootNext = null;
    }

    public bool IsX64 => true;
    public long InstalledMemory { get; set; } = 8 * ByteSize.GiB;
    public bool IsPluggedIn { get; set; } = true;
    public bool IsWindowsEncrypted { get; set; }
    public bool NeedsDiskCheck { get; set; }
    public bool FastStartup { get; set; } = true;

    public void Dispose() => Directory.Delete(root, recursive: true);

    private sealed record Image(string Root) : IMountedImage
    {
        public void Dispose() { }
    }
}
