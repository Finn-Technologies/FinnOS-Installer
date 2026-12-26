namespace FinnOS.Installer.Core;

/// <summary>
/// The FinnOS release this app installs. It is pinned because the hand-off
/// relies on that release's installer, and each new one has to be tested first.
/// </summary>
public sealed record Release(string Version, Uri Url, long Size, string Sha256)
{
    public static readonly Release Current = new(
        "0.0.3",
        new Uri("https://github.com/Finn-Technologies/FinnOS/releases/download/v0.0.3/finnos-v0.0.3-x86_64.iso"),
        2121531392,
        "61b0a6bf42ab337ccbbbcf4a0385f5ba6a37a23c6e4fb6e3836772e4e7aa2129");

    public string FileName => Path.GetFileName(Url.LocalPath);
}
