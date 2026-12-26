using FinnOS.Installer.Core;

namespace FinnOS.Installer.Core.Tests;

public sealed class SetupEngineTests : IDisposable
{
    private const long FinnSize = 64 * ByteSize.GiB;
    private readonly FakePc pc = new();
    private readonly SetupEngine engine;
    private readonly IReadOnlyList<PartitionInfo> original;

    public SetupEngineTests()
    {
        engine = pc.CreateEngine();
        original = pc.Table;
    }

    public void Dispose() => pc.Dispose();

    private void Prepare() => engine.ChangeDisk("finnos.iso", FinnSize, new Progress<SetupProgress>(), new SetupCancellation());

    private string SetupFolder => Path.Combine(
        pc.GetVolumePath(pc.Table.Single(p => p.Size == LayoutPlanner.SetupSize)), HandoffFiles.Folder);

    [Fact]
    public void Preparing_only_takes_space_from_the_Windows_partition()
    {
        Prepare();

        var others = original.Where(p => p.DriveLetter != 'C');
        Assert.All(others, p => Assert.Contains(p, pc.Table));
        Assert.Equal(original.Count + 2, pc.Table.Count);
        Assert.Equal(original.Single(p => p.DriveLetter == 'C').Id, pc.Table.Single(p => p.DriveLetter == 'C').Id);
        Assert.Equal((ushort)0x1FFF, pc.BootNext);
        Assert.False(pc.FastStartup);
        Assert.Equal(SetupStatus.WaitingForRestart, engine.GetSituation().Status);
    }

    [Theory]
    [InlineData("grubx64.efi", "\0(,gpt4)/boot/grub\0", false)]
    [InlineData("grubx64.efi", "\0(,gpt2)/boot/grub\0", true)]
    [InlineData("grubx64.efi", "\0(hd0,gpt4)\0", true)]
    [InlineData("grub.cfg", "configfile (hd0,gpt4)/boot/grub/grub.cfg", false)]
    [InlineData("grub.cfg", "search.fs_uuid 1234 root hd0,gpt4", true)]
    public void Refuses_loaders_that_the_new_partition_numbers_would_break(string file, string content, bool ready)
    {
        string folder = Directory.CreateDirectory(Path.Combine(pc.EfiFolder, "EFI", "debian")).FullName;
        File.WriteAllText(Path.Combine(folder, file), content);

        Assert.Equal(ready, engine.Preflight.Run().CanInstall);
        if (ready) return;
        Assert.Throws<SetupException>(Prepare);
        Assert.Equal(original, pc.Table);
    }

    [Fact]
    public void The_largest_size_still_fits_after_the_download()
    {
        long largest = engine.Check().Limits!.Maximum;
        pc.FreeSpace -= Release.Current.Size + ByteSize.GiB / 2;

        engine.ChangeDisk("finnos.iso", largest, new Progress<SetupProgress>(), new SetupCancellation());

        Assert.Equal(SetupStatus.WaitingForRestart, engine.GetSituation().Status);
    }

    [Theory]
    [InlineData("")]
    [InlineData(".part")]
    public void Space_is_not_reserved_twice_for_a_saved_download(string suffix)
    {
        long before = engine.Check().Limits!.Maximum;
        Directory.CreateDirectory(pc.DataFolder);
        using (var file = File.Create(Path.Combine(pc.DataFolder, Release.Current.FileName + suffix)))
            file.SetLength(Release.Current.Size);

        Assert.True(engine.Check().Limits!.Maximum > before);
    }

    [Fact]
    public void The_plan_lists_every_partition()
    {
        Prepare();
        string plan = File.ReadAllText(Path.Combine(SetupFolder, "plan.conf"));
        Assert.All(pc.Table, p => Assert.Contains($"partition={p.Id:D} {p.Offset} {p.Size}\n", plan));
        Assert.DoesNotContain('\r', plan);
    }

    [Theory]
    [InlineData("Resize")]
    [InlineData("CreateSetup")]
    [InlineData("CreateFinn")]
    [InlineData("Format")]
    [InlineData("Mount")]
    [InlineData("AddEntry")]
    [InlineData("BootNext")]
    public void A_failure_at_any_step_restores_the_original_disk(string step)
    {
        pc.FailAt = step;
        Assert.Throws<SetupException>(Prepare);

        Assert.Equal(original, pc.Table);
        Assert.Empty(pc.BootEntries);
        Assert.Null(pc.BootNext);
        Assert.True(pc.FastStartup);
        Assert.Equal(SetupStatus.NotStarted, engine.GetSituation().Status);
    }

    [Fact]
    public void Startup_entry_uses_the_position_in_the_partition_table()
    {
        Prepare();
        engine.SelectForNextStartup();
        var setup = pc.Table.Single(p => p.Size == LayoutPlanner.SetupSize);
        Assert.Equal(5, setup.Number);
        byte[] option = Assert.Single(pc.BootEntries).Value;
        int node = 6 + (SetupEngine.BootEntryName.Length + 1) * 2;
        Assert.Equal(4, BitConverter.ToInt32(option, node + 4));
        Assert.Equal((ushort)0x1FFF, pc.BootNext);
    }

    [Fact]
    public void Undo_restores_the_original_disk_after_a_failed_installation()
    {
        Prepare();
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "status=failed\nmessage=No space\n");
        Directory.CreateDirectory(Path.Combine(pc.EfiFolder, "EFI", "FinnOS"));
        Assert.Equal(new SetupSituation(SetupStatus.Failed, "No space"), engine.GetSituation() with { LogPath = null });

        engine.Undo();

        Assert.Equal(original, pc.Table);
        Assert.False(Directory.Exists(Path.Combine(pc.EfiFolder, "EFI", "FinnOS")));
        Assert.True(File.Exists(Path.Combine(pc.EfiFolder, "EFI", "Microsoft", "Boot", "bootmgfw.efi")));
    }

    [Fact]
    public void Finish_keeps_FinnOS_and_returns_the_setup_space()
    {
        Prepare();
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "status=success\nmessage=Done\nwarning=Check macOS\n");
        Assert.Equal("Check macOS", engine.GetSituation().Message);
        var finn = pc.Table.Single(p => p.Type == PartitionInfo.LinuxFilesystem);
        long before = pc.Table.Single(p => p.DriveLetter == 'C').Size;

        engine.Finish();

        Assert.Contains(finn, pc.Table);
        Assert.Equal(original.Count + 1, pc.Table.Count);
        Assert.True(pc.Table.Single(p => p.DriveLetter == 'C').Size >= before + LayoutPlanner.SetupSize);
        Assert.Equal(SetupStatus.NotStarted, engine.GetSituation().Status);
    }

    [Fact]
    public void An_installed_FinnOS_cannot_be_undone()
    {
        Prepare();
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "status=success\nmessage=Done\n");
        Assert.Throws<SetupException>(() => engine.Undo());
        Assert.Contains(pc.Table, p => p.Type == PartitionInfo.LinuxFilesystem);
    }

    [Fact]
    public void An_installed_FinnOS_survives_a_missing_setup_partition()
    {
        Prepare();
        pc.Delete(pc.Table.Single(p => p.Size == LayoutPlanner.SetupSize));
        Directory.CreateDirectory(Path.Combine(pc.EfiFolder, "EFI", "FinnOS"));
        Assert.Throws<SetupException>(() => engine.Undo());
        Assert.Contains(pc.Table, p => p.Type == PartitionInfo.LinuxFilesystem);
    }

    [Fact]
    public void Undo_leaves_a_partition_it_does_not_recognise()
    {
        Prepare();
        var finn = pc.Table.Single(p => p.Type == PartitionInfo.LinuxFilesystem);
        pc.Resize(finn, finn.Size - ByteSize.GiB);
        Assert.Throws<SetupException>(() => engine.Undo());
        Assert.Contains(pc.Table, p => p.Id == finn.Id);
    }

    private void AddFinnBootFiles() => Directory.CreateDirectory(Path.Combine(pc.EfiFolder, "EFI", "FinnOS"));

    [Fact]
    public void A_missing_result_needs_confirmation_before_FinnOS_is_removed()
    {
        Prepare();
        AddFinnBootFiles();
        Assert.Equal(SetupStatus.Unconfirmed, engine.GetSituation().Status);
        var table = pc.Table;

        Assert.Throws<SetupException>(() => engine.Undo());
        Assert.Throws<SetupException>(() => engine.Finish());
        Assert.Equal(table, pc.Table);
        Assert.True(Directory.Exists(Path.Combine(pc.EfiFolder, "EFI", "FinnOS")));

        engine.Undo(confirmed: true);
        Assert.Equal(original, pc.Table);
    }

    [Fact]
    public void An_unreadable_result_needs_confirmation_too()
    {
        Prepare();
        AddFinnBootFiles();
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "");
        Assert.Equal(SetupStatus.Unconfirmed, engine.GetSituation().Status);

        engine.Finish(confirmed: true);
        Assert.Contains(pc.Table, p => p.Type == PartitionInfo.LinuxFilesystem);
        Assert.Equal(original.Count + 1, pc.Table.Count);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void A_replacement_partition_is_never_deleted(bool replaceFinn)
    {
        Prepare();
        pc.Replace(pc.Table.Single(p => replaceFinn
            ? p.Type == PartitionInfo.LinuxFilesystem : p.Size == LayoutPlanner.SetupSize));
        AddFinnBootFiles();
        var table = pc.Table;

        // Without its setup partition the app treats FinnOS as installed, which blocks Undo as well.
        Assert.Throws<SetupException>(() => engine.Undo(confirmed: true));
        if (!replaceFinn) Assert.Throws<SetupException>(() => engine.Finish());

        Assert.Equal(table, pc.Table);
        Assert.True(Directory.Exists(Path.Combine(pc.EfiFolder, "EFI", "FinnOS")));
    }

    [Fact]
    public void Undo_can_be_repeated_until_Windows_has_all_its_space()
    {
        Prepare();
        var finn = pc.Table.Single(p => p.Type == PartitionInfo.LinuxFilesystem);
        pc.Delete(finn);
        var obstacle = pc.CreatePartition(
            pc.GetWindowsDisk(), finn.Offset + ByteSize.GiB, ByteSize.GiB, PartitionInfo.BasicData);

        Assert.Throws<SetupException>(() => engine.Undo());
        Assert.Contains(obstacle, pc.Table);
        Assert.Equal(SetupStatus.Interrupted, engine.GetSituation().Status);

        pc.Delete(obstacle);
        engine.Undo();
        Assert.Equal(original, pc.Table);
        Assert.Equal(SetupStatus.NotStarted, engine.GetSituation().Status);
    }

    [Fact]
    public void Finish_can_be_repeated_when_the_download_is_in_use()
    {
        Prepare();
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "status=success\n");
        string image = Path.Combine(pc.DataFolder, Release.Current.FileName);
        using (new FileStream(image, FileMode.Create, FileAccess.Write, FileShare.None))
            Assert.Throws<SetupException>(() => engine.Finish());
        Assert.Equal(SetupStatus.Installed, engine.GetSituation().Status);

        engine.Finish();
        Assert.False(File.Exists(image));
        Assert.Equal(SetupStatus.NotStarted, engine.GetSituation().Status);
    }

    [Fact]
    public void Cancelling_first_leaves_the_disk_alone()
    {
        var cancel = new SetupCancellation();
        Assert.True(cancel.TryCancel());
        Assert.Throws<OperationCanceledException>(() =>
            engine.ChangeDisk("finnos.iso", FinnSize, new Progress<SetupProgress>(), cancel));
        Assert.Equal(original, pc.Table);
        Assert.Equal(SetupStatus.NotStarted, engine.GetSituation().Status);
    }

    [Fact]
    public void Cancelling_is_refused_once_the_disk_has_changed()
    {
        var cancel = new SetupCancellation();
        engine.ChangeDisk("finnos.iso", FinnSize, new Progress<SetupProgress>(), cancel);
        Assert.False(cancel.TryCancel());
    }

    [Theory]
    [InlineData(1, 1, true)]
    [InlineData(255, 128, true)]
    [InlineData(0, 1, false)]
    [InlineData(255, 1, false)]
    [InlineData(255, 255, false)]
    public void Only_confirmed_mains_power_counts(byte acLine, byte battery, bool expected) =>
        Assert.Equal(expected, SystemInfo.HasMainsPower(acLine, battery));

    [Fact]
    public void Preflight_blocks_every_unsafe_PC()
    {
        Assert.True(engine.Preflight.Run().CanInstall);
        (string Title, Action Set, Action Clear)[] cases =
        [
            ("Secure Boot", () => pc.IsSecureBootOn = true, () => pc.IsSecureBootOn = false),
            ("Drive encryption", () => pc.IsWindowsEncrypted = true, () => pc.IsWindowsEncrypted = false),
            ("Startup mode", () => pc.IsUefi = false, () => pc.IsUefi = true),
            ("Power", () => pc.IsPluggedIn = false, () => pc.IsPluggedIn = true),
            ("Windows drive", () => pc.NeedsDiskCheck = true, () => pc.NeedsDiskCheck = false),
            ("Memory", () => pc.InstalledMemory = 2 * ByteSize.GiB, () => pc.InstalledMemory = 8 * ByteSize.GiB),
        ];
        foreach (var (title, set, clear) in cases)
        {
            set();
            var report = engine.Preflight.Run();
            Assert.False(report.CanInstall);
            Assert.Equal(title, Assert.Single(report.Checks, c => !c.Passed).Title);
            clear();
        }
    }
}
