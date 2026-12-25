namespace FinnOS.Installer.Core;

public enum CheckHelp { None, FirmwareSettings, EncryptionSettings }

public sealed record CheckResult(string Title, bool Passed, string Detail, CheckHelp Help = CheckHelp.None);

public sealed record PreflightReport(
    IReadOnlyList<CheckResult> Checks, DiskInfo Disk, WindowsVolume? Windows, SpaceLimits? Limits)
{
    public bool CanInstall => Limits is not null && Checks.All(c => c.Passed);
}

public sealed class Preflight(IStorage storage, IFirmware firmware, ISystemInfo system)
{
    // The live system keeps its 1.6 GB image in memory while it installs.
    private const long MinimumMemory = 3584 * ByteSize.MiB;
    private const long MinimumEfiSpace = 10 * ByteSize.MiB;

    public PreflightReport Run()
    {
        var checks = new List<CheckResult>();
        void Check(string title, bool passed, string good, string bad, CheckHelp help = CheckHelp.None) =>
            checks.Add(passed ? new(title, true, good) : new(title, false, bad, help));

        Check("Processor", system.IsX64, "64-bit Intel or AMD", "FinnOS needs a 64-bit Intel or AMD processor.");
        Check("Memory", system.InstalledMemory >= MinimumMemory, ByteSize.Format(system.InstalledMemory),
            "Installing FinnOS needs at least 4 GB of memory.");
        bool uefi = firmware.IsUefi;
        Check("Startup mode", uefi, "UEFI", "This PC starts Windows in legacy BIOS mode. FinnOS needs UEFI.");
        if (uefi)
            Check("Secure Boot", !firmware.IsSecureBootOn, "Off",
                "FinnOS is not signed for Secure Boot yet. Turn Secure Boot off in the firmware settings.",
                CheckHelp.FirmwareSettings);
        Check("Drive encryption", !system.IsWindowsEncrypted, "Off",
            "Turn off BitLocker or device encryption and wait for it to finish. Otherwise Windows may ask for its recovery key.",
            CheckHelp.EncryptionSettings);
        Check("Power", system.IsPluggedIn, "Plugged in",
            "Windows does not report that this PC is plugged in. Plug it in before you continue.");
        Check("Windows drive", !system.NeedsDiskCheck, "No errors reported",
            "Windows needs to check this drive for errors. Restart the PC, then try again.");

        var disk = storage.GetWindowsDisk();
        bool usable = disk is { IsGpt: true, IsManaged: false };
        Check("Disk layout", usable, disk.Name,
            "FinnOS needs a basic GPT disk. RAID, dynamic disks and Storage Spaces are not supported.");
        if (!usable) return new PreflightReport(checks, disk, null, null);

        string? efiProblem = FindEfiProblem(disk);
        Check("Boot partition", efiProblem is null, "Ready", efiProblem ?? "");
        var windows = storage.GetWindowsVolume(disk);
        var limits = LayoutPlanner.GetLimits(windows);
        Check("Free space", limits.IsPossible, $"Up to {ByteSize.Format(limits.Maximum)} for FinnOS",
            $"FinnOS needs {ByteSize.Format(limits.Minimum)}. Windows can only release {ByteSize.Format(limits.Maximum)}. " +
            "Free up space, then try again.");
        return new PreflightReport(checks, disk, windows, limits);
    }

    private string? FindEfiProblem(DiskInfo disk)
    {
        if (disk.Partitions.Count(p => p.Type == PartitionInfo.EfiSystem) != 1)
            return "FinnOS needs exactly one boot partition on the Windows disk.";
        string root = storage.GetVolumePath(disk.Efi!);
        if (Directory.Exists(Path.Combine(root, "EFI", "FinnOS")))
            return "FinnOS is already installed on this PC.";
        if (!File.Exists(Path.Combine(root, "EFI", "Microsoft", "Boot", "bootmgfw.efi")))
            return "Windows Boot Manager was not found on the Windows disk.";
        return VolumeSpace.GetFree(root) < MinimumEfiSpace
            ? "The Windows boot partition is full. It needs 10 MB of free space."
            : null;
    }
}
