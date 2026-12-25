using CommunityToolkit.WinUI.Controls;
using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class ProgressPage : Page
{
    private static readonly (string Name, string Glyph)[] StepNames =
    [
        ("Download and verify FinnOS", "\uE896"),
        ("Make space next to Windows", "\uE740"),
        ("Create the FinnOS partition", "\uEDA2"),
        ("Copy setup files", "\uE8C8"),
        ("Prepare the restart", "\uE777"),
    ];

    private readonly SetupCancellation cancellation = new();
    private bool running;
    private readonly List<SettingsCard> rows = [];
    private InstallChoice choice = null!;
    private SetupStep? shown;

    public ProgressPage()
    {
        InitializeComponent();
        foreach (var (name, glyph) in StepNames)
        {
            var row = new SettingsCard { Header = name, HeaderIcon = new FontIcon { Glyph = glyph } };
            Steps.Children.Add(row);
            rows.Add(row);
        }
    }

    /// <summary>Cancels the download if it is still running. False once the disk is changing.</summary>
    public bool TryLeave() => !running || cancellation.TryCancel();

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        choice = (InstallChoice)e.Parameter;
        running = true;
        try
        {
            await App.Engine.PrepareAsync(choice.FinnSize, new Progress<SetupProgress>(Show), cancellation);
            running = App.Window.IsBusy = false;
            App.Window.Show(typeof(StatusPage), new SetupSituation(SetupStatus.WaitingForRestart));
        }
        catch (OperationCanceledException)
        {
            App.Window.Show(typeof(ReviewPage), choice);
        }
        catch (Exception error)
        {
            App.Log(error);
            ShowFailure(error is SetupException ? error.Message : $"FinnOS could not be prepared. {error.Message}");
        }
        finally
        {
            running = App.Window.IsBusy = false;
        }
    }

    private void Show(SetupProgress progress)
    {
        bool changesDisk = progress.Step != SetupStep.Download;
        App.Window.IsBusy = changesDisk;
        Cancel.Visibility = changesDisk ? Visibility.Collapsed : Visibility.Visible;
        Detail.Text = changesDisk ? "Keep the PC on. This can take several minutes." : "Nothing on the disk layout changes until the download is verified.";
        if (progress.Step != shown) ShowStep(progress.Step);
        // Verification reports nothing, so a full bar would look stuck.
        Bar.IsIndeterminate = progress.Fraction is null or >= 1;
        Bar.Value = (progress.Fraction ?? 0) * 100;
    }

    private void ShowStep(SetupStep step)
    {
        shown = step;
        for (int i = 0; i < rows.Count; i++)
        {
            bool done = i < (int)step, current = i == (int)step;
            FrameworkElement status = current
                ? new ProgressRing { Width = 16, Height = 16, MinWidth = 16, MinHeight = 16 }
                : StatusIcon(done ? "SuccessIconStyle" : "PendingIconStyle");
            AutomationProperties.SetName(status, done ? "Done" : current ? "In progress" : "Waiting");
            rows[i].Content = status;
        }
    }

    private static FontIcon StatusIcon(string style) => new() { Style = (Style)Application.Current.Resources[style] };

    private void ShowFailure(string message)
    {
        Heading.Text = "FinnOS could not be prepared";
        Detail.Text = "";
        Problem.Title = "Setup stopped";
        Problem.Message = message;
        Problem.IsOpen = true;
        if (shown is { } step)
        {
            var status = StatusIcon("ErrorIconStyle");
            AutomationProperties.SetName(status, "Failed");
            rows[(int)step].Content = status;
        }
        Bar.Visibility = Visibility.Collapsed;
        Cancel.Content = "Start again";
        Cancel.IsEnabled = true;
        Cancel.Visibility = Visibility.Visible;
        Cancel.Click -= OnCancel;
        Cancel.Click += (_, _) => App.Window.Show(typeof(CheckPage));
    }

    private void OnCancel(object sender, RoutedEventArgs e)
    {
        if (cancellation.TryCancel()) Cancel.IsEnabled = false;
        else Cancel.Visibility = Visibility.Collapsed;
    }
}
