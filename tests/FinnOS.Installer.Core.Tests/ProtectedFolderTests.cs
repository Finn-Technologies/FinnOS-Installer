using System.Security.AccessControl;
using System.Security.Principal;

namespace FinnOS.Installer.Core.Tests;

public sealed class ProtectedFolderTests : IDisposable
{
    private readonly string root = Directory.CreateTempSubdirectory("finnos-folder-").FullName;
    private string Target => Path.Combine(root, "FinnOS Installer");
    private string State => Path.Combine(Target, "state.json");

    public void Dispose() => Directory.Delete(root, recursive: true);

    [Fact]
    public void Files_planted_before_the_first_run_are_not_used()
    {
        Directory.CreateDirectory(Target);
        File.WriteAllText(State, "forged");

        ProtectedFolder.Create(Target);

        Assert.Empty(Directory.GetFileSystemEntries(Target));
        Assert.Single(Directory.GetDirectories(root, "*.untrusted-*"));
    }

    [Fact]
    public void A_folder_other_users_can_write_to_is_not_used()
    {
        ProtectedFolder.Create(Target);
        File.WriteAllText(State, "forged");
        var folder = new DirectoryInfo(Target);
        var security = folder.GetAccessControl();
        security.AddAccessRule(new FileSystemAccessRule(
            new SecurityIdentifier(WellKnownSidType.BuiltinUsersSid, null), FileSystemRights.Write, AccessControlType.Allow));
        folder.SetAccessControl(security);

        ProtectedFolder.Create(Target);

        Assert.False(File.Exists(State));
    }

    [Fact]
    public void Its_own_files_survive_the_next_run()
    {
        ProtectedFolder.Create(Target);
        File.WriteAllText(State, "saved");
        ProtectedFolder.Create(Target);
        Assert.Equal("saved", File.ReadAllText(State));
    }
}
