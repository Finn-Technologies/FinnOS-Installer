using FinnOS.Installer.Core;

namespace FinnOS.Installer.Core.Tests;

public class LayoutPlannerTests
{
    private static WindowsVolume Windows(long offset, long size, long free, long minimum) =>
        new(new PartitionInfo(3, Guid.NewGuid(), PartitionInfo.BasicData, offset, size, 'C'), free, minimum);

    [Theory]
    [InlineData(0)]
    [InlineData(4096)]
    [InlineData(1048575)]
    public void Partitions_stay_inside_the_old_Windows_partition(long misalignment)
    {
        var windows = Windows(ByteSize.MiB + misalignment, 300 * ByteSize.GiB + 512, 200 * ByteSize.GiB, 80 * ByteSize.GiB);
        var limits = LayoutPlanner.GetLimits(windows);
        foreach (long size in new[] { limits.Minimum, limits.Suggested, limits.Maximum })
        {
            var layout = LayoutPlanner.Create(windows, size);
            Assert.True(layout.WindowsSize >= windows.MinimumSize);
            Assert.True(windows.Partition.Offset + layout.WindowsSize <= layout.SetupOffset);
            Assert.Equal(layout.SetupOffset + layout.SetupSize, layout.FinnOffset);
            Assert.True(layout.FinnOffset + layout.FinnSize <= windows.Partition.End);
            Assert.True(layout.FinnSize >= size);
            Assert.Equal(0, layout.SetupOffset % ByteSize.MiB);
            Assert.Equal(0, layout.FinnOffset % ByteSize.MiB);
        }
    }

    [Fact]
    public void Windows_keeps_free_space_and_unmovable_files()
    {
        var byFree = LayoutPlanner.GetLimits(Windows(0, 500 * ByteSize.GiB, 60 * ByteSize.GiB, 10 * ByteSize.GiB));
        Assert.True(byFree.Maximum <= 47 * ByteSize.GiB);
        var byFiles = LayoutPlanner.GetLimits(Windows(0, 100 * ByteSize.GiB, 90 * ByteSize.GiB, 60 * ByteSize.GiB));
        Assert.True(byFiles.Maximum <= 37 * ByteSize.GiB);
    }

    [Fact]
    public void A_full_disk_is_refused()
    {
        var windows = Windows(0, 100 * ByteSize.GiB, 25 * ByteSize.GiB, 80 * ByteSize.GiB);
        Assert.False(LayoutPlanner.GetLimits(windows).IsPossible);
        Assert.Throws<ArgumentOutOfRangeException>(() => LayoutPlanner.Create(windows, LayoutPlanner.MinimumFinnSize));
    }
}
