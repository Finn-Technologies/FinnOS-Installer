using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;

namespace FinnOS.Installer.Pages;

public sealed record CheckRow(CheckResult Check)
{
    public string Glyph => Check.Passed ? "\uE73E" : "\uE783";

    public Brush Brush => (Brush)Application.Current.Resources[
        Check.Passed ? "SystemFillColorSuccessBrush" : "SystemFillColorCriticalBrush"];

    public string HelpText => Check.Help == CheckHelp.FirmwareSettings ? "Restart to firmware settings" : "Open Settings";

    public Visibility HelpVisibility => Check.Help == CheckHelp.None ? Visibility.Collapsed : Visibility.Visible;
}
