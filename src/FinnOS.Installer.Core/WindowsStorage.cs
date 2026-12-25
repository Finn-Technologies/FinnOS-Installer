using System.Buffers.Binary;
using System.Management;

namespace FinnOS.Installer.Core;

/// <summary>Disk access through the Windows Storage Management API.</summary>
public sealed class WindowsStorage : IStorage
{
    private const string Namespace = @"root\Microsoft\Windows\Storage";
    private const int Success = 0;

    // Logical Disk Manager metadata and data partitions mark a dynamic disk.
    private static readonly Guid[] DynamicTypes =
        [new("5808c8aa-7e8f-42e0-85d2-e1e90434cfb3"), new("af9b60a0-1431-4f62-bc68-3311714a69ad")];

    private readonly ManagementScope scope = new(Namespace);

    public DiskInfo GetWindowsDisk()
    {
        char drive = Path.GetPathRoot(Environment.SystemDirectory)![0];
        using var partition = Query($"SELECT * FROM MSFT_Partition WHERE DriveLetter = {(int)drive}").SingleOrDefault()
            ?? throw new SetupException("The Windows partition could not be found.");
        using var disk = Query($"SELECT * FROM MSFT_Disk WHERE Number = {partition["DiskNumber"]}").Single();
        return ReadDisk(disk);
    }

    public DiskInfo GetDisk(Guid diskId)
    {
        var matches = Query("SELECT * FROM MSFT_Disk").Where(d => ParseGuid(d["Guid"]) == diskId).ToList();
        return matches.Count == 1 ? ReadDisk(matches[0])
            : throw new SetupException("The disk prepared for FinnOS is not connected.");
    }

    private DiskInfo ReadDisk(ManagementObject disk)
    {
        int number = Convert.ToInt32(disk["Number"]);
        bool gpt = Convert.ToInt32(disk["PartitionStyle"]) == 2;
        int bus = Convert.ToInt32(disk["BusType"]);
        var partitions = gpt
            ? Query($"SELECT * FROM MSFT_Partition WHERE DiskNumber = {number}").Select(ReadPartition)
                .OrderBy(p => p.Offset).ToList()
            : [];
        // RAID and Storage Spaces disks look different, or are missing, outside Windows.
        bool managed = bus is 8 or 16 || partitions.Any(p => DynamicTypes.Contains(p.Type));
        return new DiskInfo(number, ParseGuid(disk["Guid"]), ((string)disk["FriendlyName"]).Trim(),
            Convert.ToInt64(disk["Size"]), gpt, managed, Convert.ToInt32(disk["LogicalSectorSize"]), partitions);
    }

    private static PartitionInfo ReadPartition(ManagementObject p)
    {
        char letter = Convert.ToChar(p["DriveLetter"]);
        return new PartitionInfo(Convert.ToInt32(p["PartitionNumber"]), ParseGuid(p["Guid"]), ParseGuid(p["GptType"]),
            Convert.ToInt64(p["Offset"]), Convert.ToInt64(p["Size"]), letter == '\0' ? null : letter);
    }

    public WindowsVolume GetWindowsVolume(DiskInfo disk)
    {
        string root = Path.GetPathRoot(Environment.SystemDirectory)!;
        var partition = disk.Partitions.Single(p => p.DriveLetter == root[0]);
        long minimum = Convert.ToInt64(SupportedSize(partition)["SizeMin"]);
        return new WindowsVolume(partition, new DriveInfo(root).TotalFreeSpace, minimum);
    }

    public long GetMaximumSize(PartitionInfo partition) => Convert.ToInt64(SupportedSize(partition)["SizeMax"]);

    private ManagementBaseObject SupportedSize(PartitionInfo partition)
    {
        using var target = Find(partition);
        return Invoke(target, "GetSupportedSize", "Windows could not check how far the partition can shrink.");
    }

    public void Resize(PartitionInfo partition, long size)
    {
        using var target = Find(partition);
        Invoke(target, "Resize", "Windows could not change the size of its partition.", ("Size", (ulong)size));
    }

    public PartitionInfo CreatePartition(DiskInfo disk, long offset, long size, Guid type)
    {
        using var target = Query($"SELECT * FROM MSFT_Disk WHERE Number = {disk.Number}").Single();
        if (ParseGuid(target["Guid"]) != disk.Id) throw new SetupException("The disk changed during setup.");
        Invoke(target, "CreatePartition", "Windows could not create a partition.",
            ("Offset", (ulong)offset), ("Size", (ulong)size), ("Alignment", (uint)ByteSize.MiB),
            ("GptType", type.ToString("B")), ("AssignDriveLetter", false));
        return GetDisk(disk.Id).Partitions.SingleOrDefault(p => p.Offset == offset && p.Size == size && p.Type == type)
            ?? throw new SetupException("Windows created a partition in an unexpected place.");
    }

    public void ClearSignatures(DiskInfo disk, PartitionInfo partition)
    {
        using var stream = new FileStream($@"\\.\Harddisk{disk.Number}Partition{partition.Number}",
            FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite, bufferSize: 0);
        byte[] zeros = new byte[ByteSize.MiB];
        stream.Write(zeros);
        stream.Seek(partition.Size - zeros.Length, SeekOrigin.Begin);
        stream.Write(zeros);
        stream.Flush(flushToDisk: true);
    }

    public void FormatFat32(PartitionInfo partition, string label)
    {
        using var target = Find(partition);
        using var volume = target.GetRelated("MSFT_Volume").Cast<ManagementObject>().Single();
        Invoke(volume, "Format", "Windows could not format the setup partition.",
            ("FileSystem", "FAT32"), ("FileSystemLabel", label), ("Full", false), ("Force", true));
    }

    public void Delete(PartitionInfo partition)
    {
        using var target = Find(partition);
        Invoke(target, "DeleteObject", "Windows could not remove a setup partition.");
    }

    public string GetVolumePath(PartitionInfo partition)
    {
        using var target = Find(partition);
        return (target["AccessPaths"] as string[])?.FirstOrDefault(p => p.StartsWith(@"\\?\Volume", StringComparison.Ordinal))
            ?? throw new SetupException("A partition needed for setup cannot be opened.");
    }

    public int GetTableSlot(DiskInfo disk, PartitionInfo partition)
    {
        using var stream = new FileStream($@"\\.\PhysicalDrive{disk.Number}",
            FileMode.Open, FileAccess.Read, FileShare.ReadWrite, bufferSize: 0);
        byte[] header = new byte[disk.SectorSize];
        stream.Seek(disk.SectorSize, SeekOrigin.Begin);
        stream.ReadExactly(header);
        if (!header.AsSpan(0, 8).SequenceEqual("EFI PART"u8)) throw new SetupException("The partition table cannot be read.");
        long start = BinaryPrimitives.ReadInt64LittleEndian(header.AsSpan(72)) * disk.SectorSize;
        int count = BinaryPrimitives.ReadInt32LittleEndian(header.AsSpan(80));
        int size = BinaryPrimitives.ReadInt32LittleEndian(header.AsSpan(84));
        if (count is < 1 or > 1024 || size is < 128 or > 4096) throw new SetupException("The partition table cannot be read.");

        byte[] table = new byte[(count * size + disk.SectorSize - 1) / disk.SectorSize * disk.SectorSize];
        stream.Seek(start, SeekOrigin.Begin);
        stream.ReadExactly(table);
        for (int slot = 0; slot < count; slot++)
            if (new Guid(table.AsSpan(slot * size + 16, 16)) == partition.Id) return slot + 1;
        throw new SetupException("The setup partition is missing from the partition table.");
    }

    public IMountedImage MountImage(string path) => new MountedImage(this, path);

    /// <summary>Finds a partition by GUID and confirms it is still where it was.</summary>
    private ManagementObject Find(PartitionInfo partition)
    {
        var matches = Query("SELECT * FROM MSFT_Partition").Where(p => ParseGuid(p["Guid"]) == partition.Id).ToList();
        if (matches.Count != 1 || Convert.ToInt64(matches[0]["Offset"]) != partition.Offset)
            throw new SetupException("The disk changed during setup.");
        return matches[0];
    }

    private List<ManagementObject> Query(string query)
    {
        using var searcher = new ManagementObjectSearcher(scope, new ObjectQuery(query));
        return searcher.Get().Cast<ManagementObject>().ToList();
    }

    private static ManagementBaseObject Invoke(
        ManagementObject target, string method, string failure, params (string Name, object Value)[] arguments)
    {
        using var input = target.GetMethodParameters(method);
        foreach (var (name, value) in arguments) input[name] = value;
        var output = target.InvokeMethod(method, input, new InvokeMethodOptions { Timeout = TimeSpan.MaxValue });
        uint code = Convert.ToUInt32(output["ReturnValue"]);
        return code == Success ? output : throw new SetupException($"{failure} (Windows storage error {code})");
    }

    private static Guid ParseGuid(object? value) => Guid.TryParse(value as string, out var id) ? id : Guid.Empty;

    private sealed class MountedImage : IMountedImage
    {
        private readonly ManagementObject image;

        public MountedImage(WindowsStorage storage, string path)
        {
            string key = path.Replace(@"\", @"\\").Replace("'", @"\'");
            image = new ManagementObject(storage.scope,
                new ManagementPath($"MSFT_DiskImage.ImagePath='{key}',StorageType=1"), null);
            Invoke(image, "Mount", "Windows could not open the FinnOS image.", ("Access", (ushort)3), ("NoDriveLetter", true));
            Root = WaitForVolume();
        }

        public string Root { get; }

        private string WaitForVolume()
        {
            for (int i = 0; i < 50; i++)
            {
                image.Get();
                using var volume = image.GetRelated("MSFT_Volume").Cast<ManagementObject>().FirstOrDefault();
                if (volume?["Path"] is string path) return path;
                Thread.Sleep(200);
            }
            Dispose();
            throw new SetupException("Windows could not read the FinnOS image.");
        }

        public void Dispose()
        {
            using (image) Invoke(image, "Dismount", "Windows could not close the FinnOS image.");
        }
    }
}
