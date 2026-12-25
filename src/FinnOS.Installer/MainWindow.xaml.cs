using FinnOS.Installer.Pages;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Animation;
using Microsoft.UI.Xaml.Navigation;
using Windows.Graphics;

namespace FinnOS.Installer;

public sealed partial class MainWindow : Window
{
    private const int DesignWidth = 860;
    private const int DesignHeight = 680;
    private const int MinimumWidth = 560;
    private const int MinimumHeight = 480;

    public MainWindow()
    {
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(AppTitleBar);
        AppWindow.TitleBar.PreferredTheme = TitleBarTheme.UseDefaultAppMode;
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "Installer.ico"));
        AppWindow.Closing += (_, e) => 
            e.Cancel = IsBusy || (Pages.Content is ProgressPage page && !page.TryLeave());
        Pages.Loaded += OnLoaded;
        Pages.Navigate(typeof(CheckPage));
    }

    /// <summary>Set while the disk is changing, when closing the app would leave it half done.</summary>
    public bool IsBusy { get; set; }

    public void Show(Type page, object? parameter = null, bool back = false) =>
        Pages.Navigate(page, parameter, new SlideNavigationTransitionInfo
        {
            Effect = back ? SlideNavigationTransitionEffect.FromLeft : SlideNavigationTransitionEffect.FromRight,
        });

    private void OnNavigated(object sender, NavigationEventArgs e) =>
        AppTitleBar.IsBackButtonVisible = e.Content is IBackPage;

    private void OnBackRequested(TitleBar sender, object args) => (Pages.Content as IBackPage)?.GoBack();

    private void OnLoaded(object sender, RoutedEventArgs e)
    {
        Pages.Loaded -= OnLoaded;
        double scale = Pages.XamlRoot.RasterizationScale;
        var area = DisplayArea.GetFromWindowId(AppWindow.Id, DisplayAreaFallback.Primary).WorkArea;
        var size = new SizeInt32(
            Math.Min((int)(DesignWidth * scale), area.Width), Math.Min((int)(DesignHeight * scale), area.Height));
        AppWindow.MoveAndResize(new RectInt32(
            area.X + (area.Width - size.Width) / 2, area.Y + (area.Height - size.Height) / 2, size.Width, size.Height));
        if (AppWindow.Presenter is OverlappedPresenter presenter)
        {
            presenter.PreferredMinimumWidth = Math.Min((int)(MinimumWidth * scale), area.Width);
            presenter.PreferredMinimumHeight = Math.Min((int)(MinimumHeight * scale), area.Height);
        }
    }
}
