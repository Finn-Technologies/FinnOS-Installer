using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;

namespace FinnOS.Installer.Pages;

public sealed record CheckRow(CheckResult Check)
{
    public string Glyph => Check.Title switch
    {
        "Processor" => "\uE950",
        "Memory" => "\uE964",
        "Startup mode" => "\uE7E8",
        "Secure Boot" => "\uEA18",
        "Drive encryption" => "\uE72E",
        "Power" => "\uE83E",
        "Windows drive" => "\uE770",
        "Boot partition" => "\uE8B7",
        _ => "\uEDA2",
    };

    public Style StatusStyle => (Style)Application.Current.Resources[
        Check.Passed ? "SuccessIconStyle" : "ErrorIconStyle"];

    public string StatusName => Check.Passed ? "Ready" : "Needs attention";

    public string HelpText => Check.Help == CheckHelp.FirmwareSettings ? "Restart to firmware settings" : "Open Settings";

    public Visibility HelpVisibility => Check.Help == CheckHelp.None ? Visibility.Collapsed : Visibility.Visible;
}
