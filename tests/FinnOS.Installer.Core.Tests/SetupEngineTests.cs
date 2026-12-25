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

    private void Prepare() => engine.ChangeDisk("finnos.iso", FinnSize, new Progress<SetupProgress>());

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
        File.WriteAllText(Path.Combine(SetupFolder, "result.txt"), "status=success\nmessage=Done\n");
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
        Assert.Throws<SetupException>(engine.Undo);
        Assert.Contains(pc.Table, p => p.Type == PartitionInfo.LinuxFilesystem);
    }

    [Fact]
    public void An_installed_FinnOS_survives_a_missing_setup_partition()
    {
        Prepare();
        pc.Delete(pc.Table.Single(p => p.Size == LayoutPlanner.SetupSize));
        Directory.CreateDirectory(Path.Combine(pc.EfiFolder, "EFI", "FinnOS"));
        Assert.Throws<SetupException>(engine.Undo);
        Assert.Contains(pc.Table, p => p.Type == PartitionInfo.LinuxFilesystem);
    }

    [Fact]
    public void Undo_leaves_a_partition_it_does_not_recognise()
    {
        Prepare();
        var finn = pc.Table.Single(p => p.Type == PartitionInfo.LinuxFilesystem);
        pc.Resize(finn, finn.Size - ByteSize.GiB);
        Assert.Throws<SetupException>(engine.Undo);
        Assert.Contains(pc.Table, p => p.Id == finn.Id);
    }

    [Fact]
    public void Preflight_blocks_every_unsafe_PC()
    {
        Assert.True(engine.Preflight.Run().CanInstall);
        (string Title, Action Set, Action Clear)[] cases =
        [
            ("Secure Boot", () => pc.IsSecureBootOn = true, () => pc.IsSecureBootOn = false),
            ("Drive encryption", () => pc.IsWindowsEncrypted = true, () => pc.IsWindowsEncrypted = false),
            ("Startup mode", () => pc.IsUefi = false, () => pc.IsUefi = true),
            ("Power", () => pc.IsOnBattery = true, () => pc.IsOnBattery = false),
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
