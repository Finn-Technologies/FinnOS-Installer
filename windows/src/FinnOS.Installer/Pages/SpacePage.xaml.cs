using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class SpacePage : Page, IBackPage
{
    private PreflightReport report = null!;

    public SpacePage() => InitializeComponent();

    private long Chosen => (long)Size.Value * ByteSize.GiB;

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        long? chosen = null;
        if (e.Parameter is InstallChoice choice) (report, chosen) = (choice.Report, choice.FinnSize);
        else report = (PreflightReport)e.Parameter;

        var limits = report.Limits!;
        DiskName.Text = report.Disk.Name;
        DiskSize.Text = ByteSize.Format(report.Disk.Size);
        SizeCard.Description = $"From {ByteSize.Format(limits.Minimum)} to {ByteSize.Format(limits.Maximum)}";
        // Maximum first: a range control clamps its value whenever a bound moves.
        Size.Maximum = Exact.Maximum = limits.Maximum / ByteSize.GiB;
        Size.Minimum = Exact.Minimum = limits.Minimum / ByteSize.GiB;
        Size.Value = (chosen ?? limits.Suggested) / ByteSize.GiB;
        Update();
    }

    private void OnSizeChanged(object sender, RangeBaseValueChangedEventArgs e) => Update();

    private void OnExactChanged(NumberBox sender, NumberBoxValueChangedEventArgs e)
    {
        if (double.IsNaN(e.NewValue)) sender.Value = Size.Value;
        else Size.Value = Math.Round(e.NewValue);
    }

    private void Update()
    {
        if (report is null) return;
        Exact.Value = Size.Value;
        var windows = report.Windows!;
        long windowsSize = windows.Partition.Size - Chosen;
        Bar.Show(windowsSize, Chosen, report.Disk.Size - windows.Partition.Size);
        WindowsKeeps.Text = ByteSize.Format(windowsSize);
        WindowsCard.Description = $"{ByteSize.Format(windows.FreeSpace - Chosen)} of it stays free. " +
            $"Setup also borrows {ByteSize.Format(LayoutPlanner.SetupSize)} until FinnOS is installed.";
    }

    public void GoBack() => App.Window.Show(typeof(CheckPage), Chosen, back: true);

    private void OnNext(object sender, RoutedEventArgs e) =>
        App.Window.Show(typeof(ReviewPage), new InstallChoice(report, Chosen));
}

public sealed record InstallChoice(PreflightReport Report, long FinnSize);
