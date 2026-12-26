using System.Diagnostics;
using System.Management;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace FinnOS.Installer.Core;

public interface ISystemInfo
{
    bool IsX64 { get; }
    long InstalledMemory { get; }
    bool IsPluggedIn { get; }
    bool IsWindowsEncrypted { get; }
    bool NeedsDiskCheck { get; }
    bool FastStartup { get; set; }
}

public sealed partial class SystemInfo : ISystemInfo
{
    private const string PowerKey = @"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Power";
    private static string SystemDrive => Path.GetPathRoot(Environment.SystemDirectory)![..2];

    public bool IsX64 => RuntimeInformation.OSArchitecture == Architecture.X64;

    public long InstalledMemory
    {
        get
        {
            var status = new MemoryStatus { Length = (uint)Marshal.SizeOf<MemoryStatus>() };
            if (!GlobalMemoryStatusEx(ref status))
                throw new SetupException("Windows could not report how much memory this PC has.");
            return (long)status.TotalPhysical;
        }
    }

    public bool IsPluggedIn => GetSystemPowerStatus(out var status) && HasMainsPower(status.AcLine, status.Battery);

    // Some desktops report an unknown power line, but without a battery they can only be plugged in.
    internal static bool HasMainsPower(byte acLine, byte battery) =>
        acLine == 1 || (acLine == 255 && battery == 128);

    public bool NeedsDiskCheck
    {
        get
        {
            using var search = new ManagementObjectSearcher(
                $"SELECT DirtyBitSet FROM Win32_Volume WHERE DriveLetter = '{SystemDrive}'");
            return search.Get().Cast<ManagementObject>().Any(v => v["DirtyBitSet"] is true);
        }
    }

    public bool IsWindowsEncrypted
    {
        get
        {
            try
            {
                using var search = new ManagementObjectSearcher(@"root\CIMV2\Security\MicrosoftVolumeEncryption",
                    $"SELECT * FROM Win32_EncryptableVolume WHERE DriveLetter = '{SystemDrive}'");
                foreach (var volume in search.Get().Cast<ManagementObject>())
                {
                    using var result = volume.InvokeMethod("GetConversionStatus", null, null);
                    if (Convert.ToUInt32(result["ReturnValue"]) != 0 || Convert.ToUInt32(result["ConversionStatus"]) != 0)
                        return true;
                }
                return false;
            }
            catch (ManagementException e) when (e.ErrorCode is ManagementStatus.InvalidNamespace)
            {
                return false; // BitLocker is not part of this Windows installation.
            }
        }
    }

    public bool FastStartup
    {
        get => Registry.GetValue(PowerKey, "HiberbootEnabled", 0) is 1;
        set => Registry.SetValue(PowerKey, "HiberbootEnabled", value ? 1 : 0, RegistryValueKind.DWord);
    }

    public static void Restart(bool toFirmware)
    {
        using var process = Process.Start(new ProcessStartInfo(
            Path.Combine(Environment.SystemDirectory, "shutdown.exe"), toFirmware ? "/r /fw /t 0" : "/r /t 0")
            { CreateNoWindow = true })!;
        process.WaitForExit();
        if (process.ExitCode != 0)
            throw new SetupException(toFirmware
                ? "Windows could not open the firmware settings. Open them with the key shown when the PC starts."
                : "Windows could not restart. Restart it from the Start menu.");
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PowerStatus
    {
        public byte AcLine, Battery, Percent, Saver;
        public int Life, FullLife;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatus
    {
        public uint Length, Load;
        public ulong TotalPhysical, FreePhysical, TotalPageFile, FreePageFile, TotalVirtual, FreeVirtual, FreeExtended;
    }

    [LibraryImport("kernel32")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool GlobalMemoryStatusEx(ref MemoryStatus status);

    [LibraryImport("kernel32")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool GetSystemPowerStatus(out PowerStatus status);
}
