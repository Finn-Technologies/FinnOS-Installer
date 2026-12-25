using System.Globalization;

namespace FinnOS.Installer.Core;

public static class ByteSize
{
    public const long MiB = 1L << 20;
    public const long GiB = 1L << 30;

    public static long AlignDown(long value) => value / MiB * MiB;
    public static long AlignUp(long value) => (value + MiB - 1) / MiB * MiB;

    public static string Format(long bytes) => bytes >= GiB
        ? string.Create(CultureInfo.CurrentCulture, $"{bytes / (double)GiB:0.#} GB")
        : string.Create(CultureInfo.CurrentCulture, $"{bytes / (double)MiB:0} MB");
}
