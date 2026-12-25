using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class ReviewPage : Page
{
    private InstallChoice choice = null!;

    public ReviewPage() => InitializeComponent();

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        choice = (InstallChoice)e.Parameter;
        long before = choice.Report.Windows!.Partition.Size;
        WindowsText.Text = $"Shrinks from {ByteSize.Format(before)} to {ByteSize.Format(before - choice.FinnSize)}. " +
            $"Setup also borrows {ByteSize.Format(LayoutPlanner.SetupSize)} until FinnOS is installed.";
        FinnText.Text = $"Version {Release.Current.Version} is downloaded ({ByteSize.Format(Release.Current.Size)}) " +
            $"and installed in its own {ByteSize.Format(choice.FinnSize)} partition.";
    }

    private void OnAgreedChanged(object sender, RoutedEventArgs e) => Start.IsEnabled = Agreed.IsChecked == true;

    private void OnBack(object sender, RoutedEventArgs e) => App.Window.Show(typeof(SpacePage), choice);

    private void OnStart(object sender, RoutedEventArgs e) => App.Window.Show(typeof(ProgressPage), choice);
}
