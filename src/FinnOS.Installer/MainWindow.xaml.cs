using FinnOS.Installer.Pages;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media.Animation;
using Windows.Graphics;

namespace FinnOS.Installer;

public sealed partial class MainWindow : Window
{
    private const int DesignWidth = 860;
    private const int DesignHeight = 680;

    public MainWindow()
    {
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBarArea);
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "Installer.ico"));
        AppWindow.Closing += (_, e) => e.Cancel = IsBusy;
        Pages.Loaded += OnLoaded;
        Pages.Navigate(typeof(CheckPage));
    }

    /// <summary>Set while the disk is changing, when closing the app would leave it half done.</summary>
    public bool IsBusy { get; set; }

    public void Show(Type page, object? parameter = null) =>
        Pages.Navigate(page, parameter, new SlideNavigationTransitionInfo { Effect = SlideNavigationTransitionEffect.FromRight });

    private void OnLoaded(object sender, RoutedEventArgs e)
    {
        Pages.Loaded -= OnLoaded;
        double scale = Pages.XamlRoot.RasterizationScale;
        var area = DisplayArea.GetFromWindowId(AppWindow.Id, DisplayAreaFallback.Primary).WorkArea;
        var size = new SizeInt32(
            Math.Min((int)(DesignWidth * scale), area.Width), Math.Min((int)(DesignHeight * scale), area.Height));
        AppWindow.MoveAndResize(new RectInt32(
            area.X + (area.Width - size.Width) / 2, area.Y + (area.Height - size.Height) / 2, size.Width, size.Height));
    }
}
