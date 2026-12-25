using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace FinnOS.Installer.Controls;

/// <summary>Shows how the disk is shared between Windows, FinnOS and everything else.</summary>
public sealed partial class DiskBar : UserControl
{
    private const double LabelWidth = 100;

    public DiskBar() => InitializeComponent();

    public void Show(long windows, long finn, long other)
    {
        WindowsColumn.Width = new GridLength(windows, GridUnitType.Star);
        FinnColumn.Width = new GridLength(finn, GridUnitType.Star);
        OtherColumn.Width = new GridLength(other, GridUnitType.Star);
        WindowsSize.Text = ByteSize.Format(windows);
        FinnOSSize.Text = ByteSize.Format(finn);
        ToolTipService.SetToolTip(OtherPart, $"System partitions: {ByteSize.Format(other)}");
        AutomationProperties.SetName(this,
            $"Windows {ByteSize.Format(windows)}, FinnOS {ByteSize.Format(finn)}, system partitions {ByteSize.Format(other)}");
    }

    private void OnPartSizeChanged(object sender, SizeChangedEventArgs e) =>
        ((Border)sender).Child.Opacity = e.NewSize.Width < LabelWidth ? 0 : 1;
}
