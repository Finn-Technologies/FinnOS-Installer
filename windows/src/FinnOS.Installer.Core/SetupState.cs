using System.Text.Json;
using System.Text.Json.Serialization;

namespace FinnOS.Installer.Core;

public enum SetupStage { Preparing, ReadyToRestart }

/// <summary>
/// Everything needed to undo the preparation. Saved before each disk change so
/// an interrupted run can still be reversed.
/// </summary>
public sealed record SetupState
{
    public SetupStage Stage { get; init; } = SetupStage.Preparing;
    public required Guid DiskId { get; init; }
    public required Guid WindowsPartitionId { get; init; }
    public required long OriginalWindowsSize { get; init; }
    public required InstallLayout Layout { get; init; }
    public required bool FastStartupWasOn { get; init; }
    public Guid? SetupPartitionId { get; init; }
    public Guid? FinnPartitionId { get; init; }
    public ushort? BootEntry { get; init; }
}

public sealed class SetupStateStore(string folder)
{
    private static readonly JsonSerializerOptions Options = new()
    {
        WriteIndented = true,
        Converters = { new JsonStringEnumConverter() },
    };

    private string FilePath => Path.Combine(folder, "state.json");

    public SetupState? Load() => File.Exists(FilePath)
        ? JsonSerializer.Deserialize<SetupState>(File.ReadAllText(FilePath), Options)
          ?? throw new InvalidDataException("The saved setup state is empty.")
        : null;

    public void Save(SetupState state)
    {
        Directory.CreateDirectory(folder);
        string temporary = FilePath + ".new";
        using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write))
        {
            JsonSerializer.Serialize(stream, state, Options);
            stream.Flush(flushToDisk: true);
        }
        File.Move(temporary, FilePath, overwrite: true);
    }

    public void Clear() => File.Delete(FilePath);
}
