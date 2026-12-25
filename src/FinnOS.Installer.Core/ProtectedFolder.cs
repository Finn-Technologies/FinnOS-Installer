using System.Security.AccessControl;
using System.Security.Principal;

namespace FinnOS.Installer.Core;

/// <summary>
/// ProgramData lets every user create files. Setup reads disk changes from this folder
/// as an administrator, so only administrators may ever have written to it.
/// </summary>
public static class ProtectedFolder
{
    private static readonly SecurityIdentifier Administrators = new(WellKnownSidType.BuiltinAdministratorsSid, null);
    private static readonly SecurityIdentifier LocalSystem = new(WellKnownSidType.LocalSystemSid, null);

    public static void Create(string path)
    {
        // Locking a folder someone else made would not make its contents trustworthy.
        // It is moved as a whole, because deleting could follow links planted inside.
        if (Path.Exists(path) && !IsTrusted(path)) Directory.Move(path, $"{path}.untrusted-{Guid.NewGuid():N}");

        var security = new DirectorySecurity();
        security.SetOwner(Administrators);
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        foreach (var account in new[] { Administrators, LocalSystem })
            security.AddAccessRule(new FileSystemAccessRule(account, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        security.CreateDirectory(path);
        // An existing folder keeps its files, but read access given to others is removed.
        if (IsTrusted(path)) new DirectoryInfo(path).SetAccessControl(security);
        // Creating does nothing if someone made the folder again in the meantime.
        if (!IsTrusted(path)) throw new SetupException("The folder for setup files is not safe to use.");
    }

    // Includes the generic write and full control bits, which FileSystemRights does not name.
    private const FileSystemRights ChangeRights = FileSystemRights.Write | FileSystemRights.Delete |
        FileSystemRights.DeleteSubdirectoriesAndFiles | FileSystemRights.ChangePermissions |
        FileSystemRights.TakeOwnership | (FileSystemRights)0x50000000;

    private static bool IsTrusted(string path)
    {
        var folder = new DirectoryInfo(path);
        if (!folder.Exists || folder.Attributes.HasFlag(FileAttributes.ReparsePoint)) return false;
        var security = folder.GetAccessControl();
        return IsPrivileged(security.GetOwner(typeof(SecurityIdentifier))) &&
            security.GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>()
                .All(rule => rule.AccessControlType == AccessControlType.Deny ||
                    (rule.FileSystemRights & ChangeRights) == 0 || IsPrivileged(rule.IdentityReference));
    }

    private static bool IsPrivileged(IdentityReference? account) =>
        Administrators.Equals(account) || LocalSystem.Equals(account);
}
