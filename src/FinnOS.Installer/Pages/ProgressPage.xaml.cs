using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;

namespace FinnOS.Installer.Pages;

public sealed partial class ProgressPage : Page
{
    private static readonly string[] StepNames =
        ["Download and verify FinnOS", "Make space next to Windows", "Create the FinnOS partition", "Copy setup files", "Prepare the restart"];

    private readonly CancellationTokenSource cancellation = new();
    private readonly List<(FontIcon Icon, TextBlock Text)> rows = [];
    private InstallChoice choice = null!;

    public ProgressPage()
    {
        InitializeComponent();
        foreach (string name in StepNames)
        {
            var icon = new FontIcon { FontSize = 16, Width = 20 };
            var text = new TextBlock { Text = name };
            var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12 };
            row.Children.Add(icon);
            row.Children.Add(text);
            Steps.Children.Add(row);
            rows.Add((icon, text));
        }
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        choice = (InstallChoice)e.Parameter;
        try
        {
            await App.Engine.PrepareAsync(choice.FinnSize, new Progress<SetupProgress>(Show), cancellation.Token);
            App.Window.IsBusy = false;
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
            App.Window.IsBusy = false;
        }
    }

    private void Show(SetupProgress progress)
    {
        bool changesDisk = progress.Step != SetupStep.Download;
        App.Window.IsBusy = changesDisk;
        Cancel.Visibility = changesDisk ? Visibility.Collapsed : Visibility.Visible;
        Detail.Text = changesDisk ? "Keep the PC on. This can take several minutes." : "Nothing on the disk layout changes until the download is verified.";
        for (int i = 0; i < rows.Count; i++)
        {
            bool done = i < (int)progress.Step, current = i == (int)progress.Step;
            rows[i].Icon.Glyph = done ? "\uE73E" : current ? "\uE768" : "\uEA3A";
            rows[i].Icon.Foreground = (Brush)Application.Current.Resources[
                done ? "SystemFillColorSuccessBrush" : current ? "AccentTextFillColorPrimaryBrush" : "TextFillColorTertiaryBrush"];
            rows[i].Text.Style = (Style)Application.Current.Resources[current ? "BodyStrongTextBlockStyle" : "BodyTextBlockStyle"];
        }
        // Verification reports nothing, so a full bar would look stuck.
        Bar.IsIndeterminate = progress.Fraction is null or >= 1;
        Bar.Value = (progress.Fraction ?? 0) * 100;
    }

    private void ShowFailure(string message)
    {
        Heading.Text = "FinnOS could not be prepared";
        Detail.Text = message;
        Bar.IsIndeterminate = false;
        Bar.ShowError = true;
        Cancel.Content = "Start again";
        Cancel.Visibility = Visibility.Visible;
        Cancel.Click -= OnCancel;
        Cancel.Click += (_, _) => App.Window.Show(typeof(CheckPage));
    }

    private void OnCancel(object sender, RoutedEventArgs e) => cancellation.Cancel();
}
