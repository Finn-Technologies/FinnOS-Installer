using System.Diagnostics;
using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class StatusPage : Page
{
    private SetupSituation situation = null!;

    public StatusPage() => InitializeComponent();

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        situation = (SetupSituation)e.Parameter;
        switch (situation.Status)
        {
            case SetupStatus.WaitingForRestart:
                Show("\uE777", "AccentTextFillColorPrimaryBrush", "Restart to install FinnOS",
                    "Save your work, then restart. FinnOS installs by itself and the PC restarts again when it is done. " +
                    "If anything goes wrong, Windows starts as usual.", "Restart now");
                break;
            case SetupStatus.Installed:
                Undo.Visibility = Visibility.Collapsed;
                Show("\uE73E", "SystemFillColorSuccessBrush", "FinnOS is installed",
                    "Choose FinnOS or Windows each time the PC starts. Finish removes the temporary setup files and gives " +
                    $"{ByteSize.Format(LayoutPlanner.SetupSize)} back to Windows.", "Finish");
                break;
            case SetupStatus.Failed:
                Undo.Visibility = Visibility.Collapsed;
                Show("\uE783", "SystemFillColorCriticalBrush", "FinnOS was not installed",
                    "Windows is still in place. Undo removes the FinnOS partitions and gives the space back to Windows.", "Undo");
                Problem.Title = "Setup stopped";
                Problem.Message = situation.Message;
                Problem.IsOpen = true;
                break;
            default:
                Undo.Visibility = Visibility.Collapsed;
                Show("\uE7BA", "SystemFillColorCautionBrush", "Setup was interrupted",
                    "Undo removes what was prepared and gives the space back to Windows. Then you can start again.", "Undo");
                break;
        }
        Log.Visibility = File.Exists(situation.LogPath) ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Show(string glyph, string brush, string heading, string detail, string action)
    {
        Icon.Glyph = glyph;
        Icon.Foreground = (Brush)Application.Current.Resources[brush];
        Heading.Text = heading;
        Detail.Text = detail;
        Primary.Content = action;
    }

    private async void OnPrimary(object sender, RoutedEventArgs e)
    {
        switch (situation.Status)
        {
            case SetupStatus.WaitingForRestart:
                await RunAsync(() =>
                {
                    App.Engine.SelectForNextStartup();
                    SystemInfo.Restart(toFirmware: false);
                });
                break;
            case SetupStatus.Installed:
                if (await RunAsync(App.Engine.Finish)) ShowFinished();
                break;
            default:
                await UndoAsync();
                break;
        }
    }

    private async void OnUndo(object sender, RoutedEventArgs e) => await UndoAsync();

    private async Task UndoAsync()
    {
        if (await RunAsync(App.Engine.Undo)) App.Window.Show(typeof(CheckPage));
    }

    private void ShowFinished()
    {
        Heading.Text = "All done";
        Detail.Text = "Restart whenever you want to try FinnOS.";
        Buttons.Visibility = Visibility.Collapsed;
    }

    private async Task<bool> RunAsync(Action action)
    {
        Problem.IsOpen = false;
        SetBusy(true);
        try
        {
            await Task.Run(action);
            return true;
        }
        catch (Exception error)
        {
            App.Log(error);
            Problem.Title = "That did not work";
            Problem.Message = error.Message;
            Problem.IsOpen = true;
            return false;
        }
        finally
        {
            SetBusy(false);
        }
    }

    private void SetBusy(bool busy)
    {
        App.Window.IsBusy = busy;
        Primary.IsEnabled = Undo.IsEnabled = !busy;
        Busy.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
    }

    private void OnOpenLog(object sender, RoutedEventArgs e) =>
        Process.Start(new ProcessStartInfo("notepad.exe", $"\"{situation.LogPath}\""));
}
