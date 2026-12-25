using System.Security.AccessControl;
using System.Security.Principal;

namespace FinnOS.Installer.Core.Tests;

public sealed class ProtectedFolderTests : IDisposable
{
    private readonly string root = Directory.CreateTempSubdirectory("finnos-folder-").FullName;
    private string Target => Path.Combine(root, "FinnOS Installer");
    private string State => Path.Combine(Target, "state.json");

    private static readonly SecurityIdentifier Users = new(WellKnownSidType.BuiltinUsersSid, null);

    private void Allow(FileSystemRights rights)
    {
        var folder = new DirectoryInfo(Target);
        var security = folder.GetAccessControl();
        security.AddAccessRule(new FileSystemAccessRule(Users, rights, AccessControlType.Allow));
        folder.SetAccessControl(security);
    }

    public void Dispose() => Directory.Delete(root, recursive: true);

    [AdministratorFact]
    public void Files_planted_before_the_first_run_are_not_used()
    {
        Directory.CreateDirectory(Target);
        File.WriteAllText(State, "forged");

        ProtectedFolder.Create(Target);

        Assert.Empty(Directory.GetFileSystemEntries(Target));
        Assert.Single(Directory.GetDirectories(root, "*.untrusted-*"));
    }

    [AdministratorFact]
    public void A_folder_other_users_can_write_to_is_not_used()
    {
        ProtectedFolder.Create(Target);
        File.WriteAllText(State, "forged");
        Allow(FileSystemRights.Write);

        ProtectedFolder.Create(Target);

        Assert.False(File.Exists(State));
    }

    [AdministratorFact]
    public void Read_access_for_others_is_removed_without_losing_files()
    {
        ProtectedFolder.Create(Target);
        File.WriteAllText(State, "saved");
        Allow(FileSystemRights.ReadAndExecute);

        ProtectedFolder.Create(Target);

        Assert.Equal("saved", File.ReadAllText(State));
        Assert.DoesNotContain(new DirectoryInfo(Target).GetAccessControl()
            .GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>(),
            rule => rule.IdentityReference.Equals(Users));
    }

    [AdministratorFact]
    public void Its_own_files_survive_the_next_run()
    {
        ProtectedFolder.Create(Target);
        File.WriteAllText(State, "saved");
        ProtectedFolder.Create(Target);
        Assert.Equal("saved", File.ReadAllText(State));
    }
}

/// <summary>Only administrators can make a folder that the Administrators group owns.</summary>
internal sealed class AdministratorFactAttribute : FactAttribute
{
    public AdministratorFactAttribute()
    {
        // CI always runs these, so they cannot be skipped there unnoticed.
        if (!Environment.IsPrivilegedProcess && Environment.GetEnvironmentVariable("CI") is null)
            Skip = "Needs an administrator terminal.";
    }
}
