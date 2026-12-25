using System.Runtime.InteropServices;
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
        try
        {
            ProtectedFolder.Create(DataFolder);
        }
        catch (Exception error) when (error is SetupException or IOException or UnauthorizedAccessException)
        {
            MessageBox(0, $"FinnOS Installer cannot use its folder safely, so it did not start.\n\n{DataFolder}\n{error.Message}",
                "FinnOS Installer", 0x10);
            Exit();
            return;
        }
        var http = new HttpClient { Timeout = Timeout.InfiniteTimeSpan };
        http.DefaultRequestHeaders.UserAgent.ParseAdd("FinnOS-Installer");
        Engine = new SetupEngine(
            new WindowsStorage(), new Firmware(), new SystemInfo(), new ImageDownloader(http), DataFolder);
        Window = new MainWindow();
        Window.Activate();
    }

    [DllImport("user32", CharSet = CharSet.Unicode)]
    private static extern int MessageBox(nint owner, string text, string caption, uint type);

    public static void Log(Exception error)
    {
        // Until the engine exists the folder has not been secured.
        if (Engine is null) return;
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
