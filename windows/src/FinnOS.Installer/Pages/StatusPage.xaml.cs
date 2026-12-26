using System.Diagnostics;
using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class StatusPage : Page
{
    private SetupSituation situation = null!;

    public StatusPage() => InitializeComponent();

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        situation = (SetupSituation)e.Parameter;
        ShowSituation();
    }

    private void ShowSituation()
    {
        Undo.Visibility = Visibility.Visible;
        Undo.Content = "Undo";
        switch (situation.Status)
        {
            case SetupStatus.WaitingForRestart:
                Show("RestartIconStyle", "Restart to install FinnOS",
                    "Save your work, then restart. FinnOS installs by itself and the PC restarts again when it is done. " +
                    "If anything goes wrong, Windows starts as usual.", "Restart now");
                break;
            case SetupStatus.Installed:
                Undo.Visibility = Visibility.Collapsed;
                Show("SuccessIconStyle", "FinnOS is installed",
                    "Choose FinnOS or Windows each time the PC starts. Finish removes the temporary setup files and gives " +
                    $"{ByteSize.Format(LayoutPlanner.SetupSize)} back to Windows.", "Finish");
                if (situation.Message != "") ShowProblem(InfoBarSeverity.Warning, "Check your other systems", situation.Message);
                break;
            case SetupStatus.Failed:
                Undo.Visibility = Visibility.Collapsed;
                Show("ErrorIconStyle", "FinnOS was not installed",
                    "Windows is still in place. Undo removes the FinnOS partitions and gives the space back to Windows.", "Undo");
                ShowProblem(InfoBarSeverity.Error, "Setup stopped", situation.Message);
                break;
            case SetupStatus.Unconfirmed:
                Undo.Content = "Remove FinnOS";
                Show("CautionIconStyle", "Check whether FinnOS works",
                    "Setup did not report how it ended. Restart and choose FinnOS in the boot menu. If it starts, come back here and " +
                    "keep it. If it does not start, or there is no menu, remove it to give the space back to Windows.", "Keep FinnOS");
                break;
            default:
                Undo.Visibility = Visibility.Collapsed;
                Show("CautionIconStyle", "Setup was interrupted",
                    "Undo removes what was prepared and gives the space back to Windows. Then you can start again.", "Undo");
                break;
        }
        Log.Visibility = File.Exists(situation.LogPath) ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Show(string icon, string heading, string detail, string action)
    {
        Icon.Style = (Style)Application.Current.Resources[icon];
        Heading.Text = heading;
        Detail.Text = detail;
        Primary.Content = action;
    }

    private void ShowProblem(InfoBarSeverity severity, string title, string message)
    {
        Problem.Severity = severity;
        Problem.Title = title;
        Problem.Message = message;
        Problem.IsOpen = true;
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
                if (await RunAsync(() => App.Engine.Finish())) ShowFinished();
                break;
            case SetupStatus.Unconfirmed:
                if (await RunAsync(() => App.Engine.Finish(confirmed: true))) ShowFinished();
                break;
            default:
                await UndoAsync();
                break;
        }
    }

    private async void OnUndo(object sender, RoutedEventArgs e) => await UndoAsync();

    private async Task UndoAsync()
    {
        bool confirmed = situation.Status == SetupStatus.Unconfirmed;
        if (confirmed && !await ConfirmRemovalAsync()) return;
        if (await RunAsync(() => App.Engine.Undo(confirmed))) App.Window.Show(typeof(CheckPage));
    }

    private async Task<bool> ConfirmRemovalAsync()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Style = (Style)Application.Current.Resources["DefaultContentDialogStyle"],
            Title = "Remove FinnOS?",
            Content = "FinnOS may be installed and working. Removing it deletes FinnOS and everything saved in it. Windows stays as it is.",
            PrimaryButtonText = "Remove",
            CloseButtonText = "Cancel",
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    private void ShowFinished()
    {
        Heading.Text = "All done";
        Detail.Text = "Restart whenever you want to try FinnOS.";
        Footer.Visibility = Visibility.Collapsed;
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
            await RefreshAsync();
            ShowProblem(InfoBarSeverity.Error, "That did not work", error.Message);
            return false;
        }
        finally
        {
            SetBusy(false);
        }
    }

    // A step that failed partway can change what is still possible.
    private async Task RefreshAsync()
    {
        try
        {
            var current = await Task.Run(App.Engine.GetSituation);
            if (current.Status == SetupStatus.NotStarted) return;
            situation = current;
            ShowSituation();
        }
        catch (Exception error)
        {
            App.Log(error);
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
