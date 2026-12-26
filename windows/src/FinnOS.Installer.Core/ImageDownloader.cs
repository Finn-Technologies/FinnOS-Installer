using System.Net;
using System.Net.Http.Headers;
using System.Security.Cryptography;

namespace FinnOS.Installer.Core;

public sealed class ImageDownloader(HttpClient http, TimeSpan? stallLimit = null)
{
    private readonly TimeSpan stallLimit = stallLimit ?? TimeSpan.FromSeconds(30);

    /// <summary>How much disk space the download still needs.</summary>
    public static long GetRemaining(Release release, string folder)
    {
        string target = Path.Combine(folder, release.FileName);
        return Math.Max(0, release.Size - Math.Max(SizeOf(target), SizeOf(target + ".part")));
    }

    /// <summary>Downloads the image, resuming a partial file, and verifies it before returning.</summary>
    public async Task<string> DownloadAsync(
        Release release, string folder, IProgress<double> progress, CancellationToken cancel)
    {
        Directory.CreateDirectory(folder);
        string target = Path.Combine(folder, release.FileName);
        string partial = target + ".part";
        if (File.Exists(target))
        {
            if (await MatchesAsync(target, release, cancel)) return target;
            File.Delete(target);
        }

        await FetchAsync(release, partial, progress, cancel);
        if (!await MatchesAsync(partial, release, cancel))
        {
            File.Delete(partial);
            throw new SetupException("The FinnOS download is damaged. Try again.");
        }
        File.Move(partial, target);
        return target;
    }

    private static async Task<bool> MatchesAsync(string path, Release release, CancellationToken cancel)
    {
        if (new FileInfo(path).Length != release.Size) return false;
        await using var stream = File.OpenRead(path);
        byte[] hash = await SHA256.HashDataAsync(stream, cancel);
        return Convert.ToHexString(hash).Equals(release.Sha256, StringComparison.OrdinalIgnoreCase);
    }

    private async Task FetchAsync(
        Release release, string partial, IProgress<double> progress, CancellationToken cancel)
    {
        while (true)
        {
            long before = SizeOf(partial);
            try
            {
                await FetchOnceAsync(release, partial, progress, cancel);
                return;
            }
            catch (Exception e) when (e is HttpRequestException or IOException
                || e is OperationCanceledException && !cancel.IsCancellationRequested)
            {
                if (SizeOf(partial) > before) continue;
                throw new SetupException("FinnOS could not be downloaded. Check the internet connection and try again.", e);
            }
        }
    }

    private static long SizeOf(string path) => File.Exists(path) ? new FileInfo(path).Length : 0;

    private async Task FetchOnceAsync(
        Release release, string partial, IProgress<double> progress, CancellationToken cancel)
    {
        long done = SizeOf(partial);
        if (done == release.Size) return;
        if (done > release.Size)
        {
            File.Delete(partial);
            done = 0;
        }

        using var request = new HttpRequestMessage(HttpMethod.Get, release.Url);
        if (done > 0) request.Headers.Range = new RangeHeaderValue(done, null);
        using var stall = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        stall.CancelAfter(stallLimit);
        using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, stall.Token);
        response.EnsureSuccessStatusCode();
        bool resumed = response.StatusCode == HttpStatusCode.PartialContent;
        if (!resumed) done = 0;

        await using var source = await response.Content.ReadAsStreamAsync(stall.Token);
        await using var file = new FileStream(partial, resumed ? FileMode.Append : FileMode.Create);
        byte[] buffer = new byte[1 << 20];
        while (true)
        {
            stall.CancelAfter(stallLimit);
            int read = await source.ReadAsync(buffer, stall.Token);
            if (read == 0) break;
            await file.WriteAsync(buffer.AsMemory(0, read), cancel);
            done += read;
            if (done > release.Size) break;
            progress.Report((double)done / release.Size);
        }
    }
}
