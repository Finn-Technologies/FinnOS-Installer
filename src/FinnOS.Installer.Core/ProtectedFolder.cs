using System.Security.AccessControl;
using System.Security.Principal;

namespace FinnOS.Installer.Core;

/// <summary>
/// ProgramData lets every user create files. Setup reads disk changes from this folder
/// as an administrator, so only administrators may write to it.
/// </summary>
public static class ProtectedFolder
{
    public static void Create(string path)
    {
        var administrators = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
        var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
        var security = new DirectorySecurity();
        security.SetOwner(administrators);
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        foreach (var account in new[] { administrators, system })
            security.AddAccessRule(new FileSystemAccessRule(account, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        var folder = Directory.CreateDirectory(path);
        folder.SetAccessControl(security);
    }
}
