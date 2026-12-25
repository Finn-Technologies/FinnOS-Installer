using System.ComponentModel;
using System.Runtime.InteropServices;

namespace FinnOS.Installer.Core;

public interface IFirmware
{
    bool IsUefi { get; }
    bool IsSecureBootOn { get; }
    ushort AddEntry(byte[] loadOption);
    void RequestOneTimeBoot(ushort entry);
    void RemoveEntry(ushort entry, string description);
}

public sealed partial class Firmware : IFirmware
{
    private const string GlobalVariable = "{8BE4DF61-93CA-11D2-AA0D-00E098032B8C}";
    private const uint Persistent = 7; // non-volatile, boot service and runtime access
    private const int NotFound = 203;

    public Firmware() => EnablePrivilege();

    public bool IsUefi => GetFirmwareType(out int type) && type == 2;

    public bool IsSecureBootOn => Read("SecureBoot") is [1, ..];

    public ushort AddEntry(byte[] loadOption)
    {
        // High numbers keep clear of the ones firmware assigns itself.
        for (int number = 0x1FFF; number >= 0x1000; number--)
        {
            if (Read(Name(number)) is not null) continue;
            Write(Name(number), loadOption);
            if (Read(Name(number)) is not { } stored || !stored.AsSpan().SequenceEqual(loadOption))
                throw new SetupException("This PC's firmware did not save the startup entry.");
            return (ushort)number;
        }
        throw new SetupException("This PC's firmware has no room for a startup entry.");
    }

    // BootNext applies to one startup only. BootOrder stays as it is, so Windows
    // starts again whenever the installation does not finish.
    public void RequestOneTimeBoot(ushort entry) => Write("BootNext", BitConverter.GetBytes(entry));

    public void RemoveEntry(ushort entry, string description)
    {
        // Another tool may have reused the number since. Its startup choice is not ours to clear.
        if (Read(Name(entry)) is not { } option || EfiLoadOption.Description(option) != description) return;
        if (Read("BootNext") is { Length: 2 } next && BitConverter.ToUInt16(next) == entry) Write("BootNext", []);
        Write(Name(entry), []);
    }

    private static string Name(int number) => $"Boot{number:X4}";

    private static byte[]? Read(string name)
    {
        byte[] buffer = new byte[8192];
        uint length = GetFirmwareEnvironmentVariable(name, GlobalVariable, buffer, (uint)buffer.Length);
        if (length > 0) return buffer[..(int)length];
        int error = Marshal.GetLastPInvokeError();
        return error == NotFound ? null : throw new Win32Exception(error);
    }

    private static void Write(string name, byte[] value)
    {
        if (!SetFirmwareEnvironmentVariableEx(name, GlobalVariable, value, (uint)value.Length, Persistent))
            throw new SetupException("This PC's firmware refused a startup change.",
                new Win32Exception(Marshal.GetLastPInvokeError()));
    }

    private static void EnablePrivilege()
    {
        if (!OpenProcessToken(-1, 0x28, out nint token)) throw new Win32Exception(Marshal.GetLastPInvokeError());
        try
        {
            var privileges = new TokenPrivileges { Count = 1, Attributes = 2 };
            if (!LookupPrivilegeValue(null, "SeSystemEnvironmentPrivilege", out privileges.Luid) ||
                !AdjustTokenPrivileges(token, false, in privileges, 0, 0, 0) ||
                Marshal.GetLastPInvokeError() != 0)
                throw new Win32Exception(Marshal.GetLastPInvokeError());
        }
        finally
        {
            CloseHandle(token);
        }
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct TokenPrivileges
    {
        public uint Count;
        public long Luid;
        public uint Attributes;
    }

    [LibraryImport("kernel32", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool GetFirmwareType(out int type);

    [LibraryImport("kernel32", EntryPoint = "GetFirmwareEnvironmentVariableW", SetLastError = true, StringMarshalling = StringMarshalling.Utf16)]
    private static partial uint GetFirmwareEnvironmentVariable(string name, string guid, [Out] byte[] buffer, uint size);

    [LibraryImport("kernel32", EntryPoint = "SetFirmwareEnvironmentVariableExW", SetLastError = true, StringMarshalling = StringMarshalling.Utf16)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool SetFirmwareEnvironmentVariableEx(string name, string guid, byte[] value, uint size, uint attributes);

    [LibraryImport("advapi32", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool OpenProcessToken(nint process, uint access, out nint token);

    [LibraryImport("advapi32", EntryPoint = "LookupPrivilegeValueW", SetLastError = true, StringMarshalling = StringMarshalling.Utf16)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool LookupPrivilegeValue(string? system, string name, out long luid);

    [LibraryImport("advapi32", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool AdjustTokenPrivileges(nint token, [MarshalAs(UnmanagedType.Bool)] bool disableAll,
        in TokenPrivileges state, uint length, nint previous, nint returned);

    [LibraryImport("kernel32")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool CloseHandle(nint handle);
}
