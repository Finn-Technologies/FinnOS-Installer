using System.Net;
using System.Security.Cryptography;
using FinnOS.Installer.Core;

namespace FinnOS.Installer.Core.Tests;

public class FormatTests
{
    [Fact]
    public void The_firmware_entry_matches_the_UEFI_layout()
    {
        var partition = new PartitionInfo(5, new Guid("00112233-4455-6677-8899-aabbccddeeff"),
            PartitionInfo.BasicData, 2048 * 512, 4096 * 512, null);
        byte[] option = EfiLoadOption.Create("Hi", partition, 512, @"\A");
        Assert.Equal(
            "01000000" + "3800" + "480069000000" +
            "04012A00" + "05000000" + "0008000000000000" + "0010000000000000" +
            "33221100554477668899AABBCCDDEEFF" + "0202" +
            "04040A00" + "5C0041000000" + "7FFF0400", Convert.ToHexString(option));
        Assert.Equal("Hi", EfiLoadOption.Description(option));
    }

    [Theory]
    [InlineData("status=success\nmessage=ok\n", true)]
    [InlineData("status=failed\r\nmessage=a=b\r\n", false)]
    public void Results_are_read(string text, bool succeeded) =>
        Assert.Equal(succeeded, HandoffResult.Parse(text)!.Succeeded);

    [Fact]
    public void A_truncated_result_is_not_a_success() => Assert.Null(HandoffResult.Parse("status=succ"));

    [Fact]
    public async Task Downloads_resume_and_reject_damaged_files()
    {
        byte[] content = RandomNumberGenerator.GetBytes(3 << 20);
        var release = new Release("1", new Uri("https://example.test/a.iso"), content.Length,
            Convert.ToHexString(SHA256.HashData(content)));
        string folder = Directory.CreateTempSubdirectory("finnos-download-").FullName;
        try
        {
            string partial = Path.Combine(folder, "a.iso.part");
            File.WriteAllBytes(partial, content[..1000]);
            var server = new Server(content);
            var downloader = new ImageDownloader(new HttpClient(server));
            string path = await downloader.DownloadAsync(release, folder, new Progress<double>(), default);
            Assert.Equal(content, File.ReadAllBytes(path));
            Assert.Equal(1000, server.LastOffset);

            File.Delete(path);
            var wrong = release with { Sha256 = new string('0', 64) };
            await Assert.ThrowsAsync<SetupException>(() =>
                downloader.DownloadAsync(wrong, folder, new Progress<double>(), default));
            Assert.Empty(Directory.GetFiles(folder));
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Theory]
    [InlineData(1000, true)]
    [InlineData(0, false)]
    public async Task A_stalled_download_resumes_only_while_it_makes_progress(int bytesPerConnection, bool completes)
    {
        byte[] content = RandomNumberGenerator.GetBytes(3000);
        var release = new Release("1", new Uri("https://example.test/a.iso"), content.Length,
            Convert.ToHexString(SHA256.HashData(content)));
        string folder = Directory.CreateTempSubdirectory("finnos-download-").FullName;
        try
        {
            var downloader = new ImageDownloader(
                new HttpClient(new Server(content, bytesPerConnection)), TimeSpan.FromMilliseconds(200));
            var download = downloader.DownloadAsync(release, folder, new Progress<double>(), default)
                .WaitAsync(TimeSpan.FromSeconds(20));
            if (completes) Assert.Equal(content, File.ReadAllBytes(await download));
            else await Assert.ThrowsAsync<SetupException>(() => download);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    private sealed class StallingStream(byte[] data) : MemoryStream(data)
    {
        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancel = default)
        {
            if (Position == Length) await Task.Delay(Timeout.Infinite, cancel);
            return await base.ReadAsync(buffer, cancel);
        }
    }

    private sealed class Server(byte[] content, int? stallAfter = null) : HttpMessageHandler
    {
        public long LastOffset { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
        {
            LastOffset = request.Headers.Range?.Ranges.Single().From ?? 0;
            return Task.FromResult(new HttpResponseMessage(LastOffset > 0 ? HttpStatusCode.PartialContent : HttpStatusCode.OK)
            {
                Content = stallAfter is { } count && LastOffset + count < content.Length
                    ? new StreamContent(new StallingStream(content[(int)LastOffset..((int)LastOffset + count)]))
                    : new ByteArrayContent(content[(int)LastOffset..]),
            });
        }
    }
}
