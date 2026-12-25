using System.ComponentModel;
using System.Runtime.InteropServices;

namespace FinnOS.Installer.Core;

/// <summary>Free space for a volume without a drive letter, which DriveInfo cannot open.</summary>
internal static partial class VolumeSpace
{
    public static long GetFree(string path) => GetDiskFreeSpaceEx(path, out long available, out _, out _)
        ? available
        : throw new Win32Exception(Marshal.GetLastPInvokeError());

    [LibraryImport("kernel32", EntryPoint = "GetDiskFreeSpaceExW", SetLastError = true, StringMarshalling = StringMarshalling.Utf16)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool GetDiskFreeSpaceEx(string path, out long available, out long total, out long free);
}
