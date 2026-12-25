using FinnOS.Installer.Core;
using Microsoft.UI.Xaml;

namespace FinnOS.Installer;

public partial class App : Application
{
    private static readonly string DataFolder = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "FinnOS Installer");

    private static Mutex? instance;

    public App()
    {
        InitializeComponent();
        UnhandledException += (_, e) => Log(e.Exception);
    }

    public static MainWindow Window { get; private set; } = null!;

    public static SetupEngine Engine { get; private set; } = null!;

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        instance = new Mutex(true, @"Global\FinnOS.Installer", out bool first);
        if (!first)
        {
            Exit();
            return;
        }
        ProtectedFolder.Create(DataFolder);
        var http = new HttpClient { Timeout = Timeout.InfiniteTimeSpan };
        http.DefaultRequestHeaders.UserAgent.ParseAdd("FinnOS-Installer");
        Engine = new SetupEngine(
            new WindowsStorage(), new Firmware(), new SystemInfo(), new ImageDownloader(http), DataFolder);
        Window = new MainWindow();
        Window.Activate();
    }

    public static void Log(Exception error)
    {
        try
        {
            Directory.CreateDirectory(DataFolder);
            File.AppendAllText(Path.Combine(DataFolder, "app.log"), $"{DateTimeOffset.Now:O} {error}\n\n");
        }
        catch (IOException)
        {
            // A log that cannot be written must not hide the error it describes.
        }
    }
}
