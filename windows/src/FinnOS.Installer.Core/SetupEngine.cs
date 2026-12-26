using System.Security.Cryptography;

namespace FinnOS.Installer.Core;

public enum SetupStep { Download, Shrink, Partition, Copy, Startup }

public sealed record SetupProgress(SetupStep Step, double? Fraction = null);

public enum SetupStatus { NotStarted, Interrupted, WaitingForRestart, Failed, Unconfirmed, Installed }

public sealed record SetupSituation(SetupStatus Status, string Message = "", string? LogPath = null);

public sealed class SetupEngine(
    IStorage storage, IFirmware firmware, ISystemInfo system, ImageDownloader downloader, string dataFolder)
{
    public const string BootEntryName = "FinnOS Setup";
    private const string SetupLabel = "FINNSETUP";
    // Windows keeps writing to its drive while the download runs.
    private const long DownloadMargin = ByteSize.GiB;
    private const string LoaderPath = @"\EFI\BOOT\BOOTX64.EFI";

    private readonly SetupStateStore states = new(dataFolder);

    public Preflight Preflight { get; } = new(storage, firmware, system);

    /// <summary>Checks the PC and leaves room for the download, so the largest size offered still fits after it.</summary>
    public PreflightReport Check() =>
        Preflight.Run(ImageDownloader.GetRemaining(Release.Current, dataFolder) + DownloadMargin);

    /// <summary>Works out where a previous run left off.</summary>
    public SetupSituation GetSituation()
    {
        var state = states.Load();
        if (state is null) return new(SetupStatus.NotStarted);
        if (state.Stage != SetupStage.ReadyToRestart) return new(SetupStatus.Interrupted);

        var disk = storage.GetDisk(state.DiskId);
        var setup = disk.Partitions.SingleOrDefault(p => p.Id == state.SetupPartitionId);
        // Without the setup partition there is no result to read. FinnOS boot files
        // mean it may be installed, and an installed system must never be undone.
        if (setup is null)
            return new(Directory.Exists(FinnBootFolder(disk)) ? SetupStatus.Installed : SetupStatus.Interrupted);
        string folder = Path.Combine(storage.GetVolumePath(setup), HandoffFiles.Folder);
        string resultPath = Path.Combine(folder, "result.txt");
        // Setup can finish and still fail to save its result, so only the user can tell.
        var unreported = Directory.Exists(FinnBootFolder(disk)) ? SetupStatus.Unconfirmed : SetupStatus.WaitingForRestart;
        if (!File.Exists(resultPath)) return new(unreported);

        string log = Path.Combine(dataFolder, "install.log");
        string source = Path.Combine(folder, "install.log");
        if (File.Exists(source)) File.Copy(source, log, overwrite: true);
        return HandoffResult.Parse(File.ReadAllText(resultPath)) switch
        {
            { Succeeded: true } done => new(SetupStatus.Installed, done.Warning, log),
            { } failed => new(SetupStatus.Failed, failed.Message, log),
            null => new(unreported, LogPath: log),
        };
    }

    public async Task PrepareAsync(long finnSize, IProgress<SetupProgress> progress, SetupCancellation cancel)
    {
        progress = new Throttle(progress);
        progress.Report(new(SetupStep.Download, 0));
        string image = await Task.Run(() => downloader.DownloadAsync(Release.Current, dataFolder,
            new Relay<double>(f => progress.Report(new(SetupStep.Download, f))), cancel.Token), cancel.Token);
        await Task.Run(() => ChangeDisk(image, finnSize, progress, cancel), CancellationToken.None);
    }

    internal void ChangeDisk(
        string image, long finnSize, IProgress<SetupProgress> progress, SetupCancellation cancel)
    {
        if (states.Load() is not null) throw new SetupException("An earlier setup has to be undone first.");
        // The PC may have changed during a long download.
        var report = Preflight.Run();
        if (!report.CanInstall || finnSize > report.Limits!.Maximum)
            throw new SetupException("This PC changed since it was checked. Start again.");

        var windows = report.Windows!;
        var state = new SetupState
        {
            DiskId = report.Disk.Id,
            WindowsPartitionId = windows.Partition.Id,
            OriginalWindowsSize = windows.Partition.Size,
            Layout = LayoutPlanner.Create(windows, finnSize),
            FastStartupWasOn = system.FastStartup,
        };
        cancel.Commit();
        states.Save(state);
        try
        {
            Apply(state, report.Disk, image, progress);
        }
        catch (Exception failure)
        {
            string reason = failure is SetupException ? failure.Message : $"Setup stopped: {failure.Message}";
            try
            {
                Undo();
            }
            catch (Exception undo)
            {
                throw new SetupException(
                    $"{reason} The disk space could not be returned to Windows yet: {undo.Message}", failure);
            }
            throw new SetupException($"{reason} The disk was put back as it was.", failure);
        }
    }

    private void Apply(SetupState state, DiskInfo disk, string image, IProgress<SetupProgress> progress)
    {
        var layout = state.Layout;
        // Fast Startup hibernates Windows, which would lose data if FinnOS opened its drive.
        system.FastStartup = false;

        progress.Report(new(SetupStep.Shrink));
        storage.Resize(WindowsPartition(disk, state), layout.WindowsSize);

        progress.Report(new(SetupStep.Partition));
        var setup = storage.CreatePartition(disk, layout.SetupOffset, layout.SetupSize, PartitionInfo.BasicData);
        state = state with { SetupPartitionId = setup.Id };
        states.Save(state);
        var root = storage.CreatePartition(disk, layout.FinnOffset, layout.FinnSize, PartitionInfo.LinuxFilesystem);
        state = state with { FinnPartitionId = root.Id };
        states.Save(state);
        storage.ClearSignatures(disk, root);
        storage.FormatFat32(setup, SetupLabel);

        string target = storage.GetVolumePath(setup);
        using (var source = storage.MountImage(image))
            CopyImage(source.Root, target, new Relay<double>(f => progress.Report(new(SetupStep.Copy, f))));

        var current = storage.GetDisk(disk.Id);
        VerifyLayout(disk, current, state);
        WriteHandoff(target, current, root, setup);

        progress.Report(new(SetupStep.Startup));
        SelectForNextStartup(state, current);
    }

    private void SelectForNextStartup(SetupState state, DiskInfo disk)
    {
        var setup = disk.Partitions.SingleOrDefault(p => p.Id == state.SetupPartitionId)
            ?? throw new SetupException("The setup partition could not be found.");
        setup = setup with { Number = storage.GetTableSlot(disk, setup) };
        RemoveBootEntry(state);
        ushort entry = firmware.AddEntry(EfiLoadOption.Create(BootEntryName, setup, disk.SectorSize, LoaderPath));
        // Saved first: once the request is made, any restart may install FinnOS.
        states.Save(state with { BootEntry = entry, Stage = SetupStage.ReadyToRestart });
        firmware.RequestOneTimeBoot(entry);
    }

    /// <summary>Selects setup for the next startup again, in case an earlier restart did not reach it.</summary>
    public void SelectForNextStartup()
    {
        if (states.Load() is not { Stage: SetupStage.ReadyToRestart } state)
            throw new SetupException("FinnOS is not ready to install.");
        SelectForNextStartup(state, storage.GetDisk(state.DiskId));
    }

    /// <summary>
    /// Removes everything setup created and gives the space back to Windows. When setup
    /// reported no result, the user has to confirm that FinnOS does not work.
    /// </summary>
    public void Undo(bool confirmed = false)
    {
        var state = states.Load() ?? throw new SetupException("There is nothing to undo.");
        var status = GetSituation().Status;
        if (status == SetupStatus.Installed) throw new SetupException("FinnOS is already installed.");
        if (status == SetupStatus.Unconfirmed && !confirmed) throw new SetupException("FinnOS may be installed.");
        var disk = storage.GetDisk(state.DiskId);
        var finn = FindFinn(disk, state);
        var setup = FindSetup(disk, state);
        states.Save(state with { Stage = SetupStage.Preparing });
        RemoveBootEntry(state);
        // Setup only starts on a PC without this folder, so it can only be ours.
        string boot = FinnBootFolder(disk);
        if (Directory.Exists(boot)) Directory.Delete(boot, recursive: true);
        if (finn is not null) storage.Delete(finn);
        if (setup is not null) storage.Delete(setup);
        // Windows may round the size it can reach.
        if (Grow(state, state.OriginalWindowsSize) < state.OriginalWindowsSize - ByteSize.MiB)
            throw new SetupException(
                "Windows could not get all of its space back. Remove any partition made after it, then try Undo again.");
        system.FastStartup = state.FastStartupWasOn;
        states.Clear();
    }

    /// <summary>Removes the temporary setup files after a successful installation.</summary>
    public void Finish(bool confirmed = false)
    {
        var status = GetSituation().Status;
        if (status != SetupStatus.Installed && !(status == SetupStatus.Unconfirmed && confirmed))
            throw new SetupException("FinnOS is not installed yet.");
        var state = states.Load()!;
        var setup = FindSetup(storage.GetDisk(state.DiskId), state);
        // Before anything else, so a failure here leaves Finish ready to try again.
        DeleteDownload();
        RemoveBootEntry(state);
        if (setup is not null) storage.Delete(setup);
        Grow(state, long.MaxValue);
        states.Clear();
    }

    private void DeleteDownload()
    {
        try
        {
            File.Delete(Path.Combine(dataFolder, Release.Current.FileName));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            throw new SetupException(
                "The FinnOS download is in use and could not be deleted. Close the program using it, then try again.", e);
        }
    }

    private string FinnBootFolder(DiskInfo disk) =>
        Path.Combine(storage.GetVolumePath(disk.Efi!), "EFI", "FinnOS");

    private void RemoveBootEntry(SetupState state)
    {
        if (state.BootEntry is { } entry) firmware.RemoveEntry(entry, BootEntryName);
    }

    private static PartitionInfo? FindFinn(DiskInfo disk, SetupState state) => FindCreated(
        disk, state.FinnPartitionId, PartitionInfo.LinuxFilesystem, state.Layout.FinnOffset, state.Layout.FinnSize);

    private static PartitionInfo? FindSetup(DiskInfo disk, SetupState state) => FindCreated(
        disk, state.SetupPartitionId, PartitionInfo.BasicData, state.Layout.SetupOffset, state.Layout.SetupSize);

    // The identifier is missing only if setup was interrupted right after creating the
    // partition. Its type, place and size always have to match.
    private static PartitionInfo? FindCreated(DiskInfo disk, Guid? id, Guid type, long offset, long size)
    {
        var found = disk.Partitions.SingleOrDefault(p => p.Id == id)
            ?? disk.Partitions.SingleOrDefault(p => p.Offset == offset);
        if (found is null) return null;
        if ((id is not null && found.Id != id) || (found.Type, found.Offset, found.Size) != (type, offset, size))
            throw new SetupException("The disk was changed outside this app, so nothing was removed.");
        return found;
    }

    /// <summary>Grows Windows as far as it can, up to the size given, and returns its new size.</summary>
    private long Grow(SetupState state, long size)
    {
        var windows = WindowsPartition(storage.GetDisk(state.DiskId), state);
        size = Math.Min(size, storage.GetMaximumSize(windows));
        if (size <= windows.Size) return windows.Size;
        storage.Resize(windows, size);
        return size;
    }

    private static PartitionInfo WindowsPartition(DiskInfo disk, SetupState state) =>
        disk.Partitions.SingleOrDefault(p => p.Id == state.WindowsPartitionId)
        ?? throw new SetupException("The Windows partition could not be found.");

    private static void VerifyLayout(DiskInfo before, DiskInfo after, SetupState state)
    {
        long[] created = [state.Layout.SetupOffset, state.Layout.FinnOffset];
        var expected = before.Partitions.Where(p => p.Id != state.WindowsPartitionId)
            .Select(p => (p.Id, p.Type, p.Offset, p.Size)).ToHashSet();
        var actual = after.Partitions.Where(p => p.Id != state.WindowsPartitionId && !created.Contains(p.Offset))
            .Select(p => (p.Id, p.Type, p.Offset, p.Size)).ToHashSet();
        var windows = WindowsPartition(after, state);
        if (!expected.SetEquals(actual) || windows.End > state.Layout.SetupOffset ||
            windows.Offset != WindowsPartition(before, state).Offset)
            throw new SetupException("The disk layout is not what setup expected.");
    }

    private static void WriteHandoff(string target, DiskInfo disk, PartitionInfo root, PartitionInfo setup)
    {
        string entries = Path.Combine(target, "loader", "entries");
        string folder = Path.Combine(target, HandoffFiles.Folder);
        Directory.CreateDirectory(entries);
        Directory.CreateDirectory(folder);
        File.WriteAllText(Path.Combine(target, "loader", "loader.conf"), HandoffFiles.LoaderConfiguration());
        File.WriteAllText(Path.Combine(entries, "finnos-setup.conf"), HandoffFiles.LoaderEntry(setup.Id));
        File.WriteAllText(Path.Combine(folder, "finnos-setup.sh"), HandoffFiles.Script());
        File.WriteAllText(Path.Combine(folder, "plan.conf"), HandoffFiles.Plan(disk, disk.Efi!.Id, root.Id, setup.Id));
    }

    private static readonly string[] ImageFiles =
    [
        @"EFI\BOOT\BOOTX64.EFI",
        @"finn\boot\x86_64\vmlinuz-linux",
        @"finn\boot\x86_64\initramfs-linux.img",
        @"finn\x86_64\airootfs.sfs",
        @"finn\x86_64\airootfs.sha512",
    ];

    private static void CopyImage(string source, string target, IProgress<double> progress)
    {
        long total = ImageFiles.Sum(f => new FileInfo(Path.Combine(source, f)).Length);
        long done = 0;
        byte[] buffer = new byte[4 * ByteSize.MiB];
        foreach (string file in ImageFiles)
        {
            string output = Path.Combine(target, file);
            Directory.CreateDirectory(Path.GetDirectoryName(output)!);
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            using (var from = File.OpenRead(Path.Combine(source, file)))
            using (var to = File.Create(output))
            {
                int read;
                while ((read = from.Read(buffer)) > 0)
                {
                    to.Write(buffer, 0, read);
                    hash.AppendData(buffer, 0, read);
                    done += read;
                    progress.Report((double)done / total);
                }
                to.Flush(flushToDisk: true);
            }
            using var copy = File.OpenRead(output);
            if (!SHA256.HashData(copy).AsSpan().SequenceEqual(hash.GetHashAndReset()))
                throw new SetupException("The setup files were not copied correctly. The drive may be failing.");
        }
    }

    // Data arrives in thousands of small blocks. Redrawing for each one stalls the app.
    private sealed class Throttle(IProgress<SetupProgress> target) : IProgress<SetupProgress>
    {
        private SetupProgress? last;

        public void Report(SetupProgress value)
        {
            if (last?.Step == value.Step && last.Fraction is { } before && value.Fraction is { } now &&
                now < 1 && now - before < 0.005) return;
            last = value;
            target.Report(value);
        }
    }

    // Progress<T> posts to a captured context, which could reorder reports made here.
    private sealed class Relay<T>(Action<T> action) : IProgress<T>
    {
        public void Report(T value) => action(value);
    }
}
