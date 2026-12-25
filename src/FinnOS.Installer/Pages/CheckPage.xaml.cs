using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using Windows.System;

namespace FinnOS.Installer.Pages;

public sealed partial class CheckPage : Page
{
    private PreflightReport? report;

    public CheckPage() => InitializeComponent();

    protected override async void OnNavigatedTo(NavigationEventArgs e) => await CheckAsync();

    private async void OnCheckAgain(object sender, RoutedEventArgs e) => await CheckAsync();

    private async Task CheckAsync()
    {
        Results.ItemsSource = null;
        Busy.IsActive = true;
        Next.IsEnabled = false;
        Again.Visibility = Visibility.Collapsed;
        Summary.Text = "Checking this PC";
        try
        {
            var situation = await Task.Run(App.Engine.GetSituation);
            if (situation.Status != SetupStatus.NotStarted)
            {
                App.Window.Show(typeof(StatusPage), situation);
                return;
            }
            report = await Task.Run(App.Engine.Preflight.Run);
            // Problems come first, so they are visible without scrolling.
            Results.ItemsSource = report.Checks.OrderBy(c => c.Passed).Select(c => new CheckRow(c)).ToList();
            Summary.Text = report.CanInstall
                ? "This PC is ready. Windows, your apps and your files stay where they are."
                : "Fix the items below to continue. Nothing on this PC has changed.";
            Next.IsEnabled = report.CanInstall;
        }
        catch (Exception error)
        {
            App.Log(error);
            Summary.Text = $"This PC could not be checked. {error.Message}";
        }
        finally
        {
            Busy.IsActive = false;
        }
        if (!Next.IsEnabled) Again.Visibility = Visibility.Visible;
    }

    private void OnNext(object sender, RoutedEventArgs e) => App.Window.Show(typeof(SpacePage), report);

    private async void OnHelp(object sender, RoutedEventArgs e)
    {
        if ((CheckHelp)((Button)sender).Tag == CheckHelp.EncryptionSettings)
        {
            await Launcher.LaunchUriAsync(new Uri("ms-settings:deviceencryption"));
            return;
        }
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = "Restart to firmware settings?",
            Content = "Save your work first. In the firmware settings, turn Secure Boot off, save, and start Windows. Then open FinnOS Installer again.",
            PrimaryButtonText = "Restart",
            CloseButtonText = "Cancel",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return;
        try
        {
            await Task.Run(() => SystemInfo.Restart(toFirmware: true));
        }
        catch (SetupException error)
        {
            Summary.Text = error.Message;
        }
    }
}
