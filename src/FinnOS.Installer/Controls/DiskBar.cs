using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace FinnOS.Installer.Controls;

/// <summary>Shows how the disk is shared between Windows, FinnOS and everything else.</summary>
public sealed partial class DiskBar : Grid
{
    public void Show(long windows, long finn, long other)
    {
        Height = 72;
        ColumnSpacing = 4;
        Children.Clear();
        ColumnDefinitions.Clear();
        Add("Windows", windows, "ControlStrongFillColorDefaultBrush", "TextFillColorPrimaryBrush", tinted: true);
        Add("FinnOS", finn, "AccentFillColorDefaultBrush", "TextOnAccentFillColorPrimaryBrush");
        Add("Other", other, "ControlStrongFillColorDefaultBrush", "TextFillColorPrimaryBrush", tinted: true);
        AutomationProperties.SetName(this,
            $"Windows {ByteSize.Format(windows)}, FinnOS {ByteSize.Format(finn)}, other {ByteSize.Format(other)}");
    }

    private void Add(string name, long size, string fill, string text, bool tinted = false)
    {
        if (size <= 0) return;
        // Small partitions stay visible but do not have room for a label.
        ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(size, GridUnitType.Star), MinWidth = 6 });
        var segment = new Grid { CornerRadius = new CornerRadius(6) };
        segment.Children.Add(new Border
        {
            Background = (Brush)Application.Current.Resources[fill],
            Opacity = tinted ? 0.25 : 1,
        });
        segment.Children.Add(Label(name, size, (Brush)Application.Current.Resources[text]));
        ToolTipService.SetToolTip(segment, $"{name}: {ByteSize.Format(size)}");
        SetColumn(segment, ColumnDefinitions.Count - 1);
        Children.Add(segment);
    }

    private static StackPanel Label(string name, long size, Brush brush)
    {
        var label = new StackPanel { Padding = new Thickness(12, 0, 4, 0), VerticalAlignment = VerticalAlignment.Center };
        label.Children.Add(new TextBlock
        {
            Text = name, Foreground = brush, Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"],
            TextWrapping = TextWrapping.NoWrap,
        });
        label.Children.Add(new TextBlock
        {
            Text = ByteSize.Format(size), Foreground = brush, TextWrapping = TextWrapping.NoWrap,
            Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
        });
        label.SizeChanged += (_, e) => label.Opacity = e.NewSize.Width < 84 ? 0 : 1;
        return label;
    }
}
