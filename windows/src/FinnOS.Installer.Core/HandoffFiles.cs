using System.Reflection;
using System.Text;

namespace FinnOS.Installer.Core;

/// <summary>The files that tell the FinnOS live system what to install and where.</summary>
public static class HandoffFiles
{
    public const string Folder = "finnos-setup";

    public static string Plan(DiskInfo disk, Guid efi, Guid root, Guid setup)
    {
        var text = new StringBuilder()
            .Append("version=1\n")
            .Append($"disk={disk.Id:D}\n")
            .Append($"esp={efi:D}\n")
            .Append($"root={root:D}\n")
            .Append($"setup={setup:D}\n");
        foreach (var p in disk.Partitions.OrderBy(p => p.Offset))
            text.Append($"partition={p.Id:D} {p.Offset} {p.Size}\n");
        return text.ToString();
    }

    public static string LoaderConfiguration() => "default finnos-setup.conf\ntimeout 0\neditor no\nconsole-mode max\n";

    public static string LoaderEntry(Guid setup)
    {
        string device = $"/dev/disk/by-partuuid/{setup:D}";
        // The live system runs from RAM, so the setup partition can be released
        // before the installer touches the disk it shares.
        string command = $"mkdir -p /run/finnos-setup/media && mount -o ro {device} /run/finnos-setup/media && " +
                         $"cp -r /run/finnos-setup/media/{Folder} /run/finnos-setup/tool && " +
                         "umount /run/finnos-setup/media && exec bash /run/finnos-setup/tool/finnos-setup.sh";
        return "title   Install FinnOS next to Windows\n" +
               "linux   /finn/boot/x86_64/vmlinuz-linux\n" +
               "initrd  /finn/boot/x86_64/initramfs-linux.img\n" +
               $"options archisobasedir=finn archisodevice={device} copytoram=y checksum=y cow_spacesize=25% " +
               "console=tty0 systemd.firstboot=off systemd.show_status=no quiet loglevel=1 vt.global_cursor_default=0 " +
               $"systemd.run_success_action=none systemd.run_failure_action=none \"systemd.run=/bin/bash -c '{command}'\"\n";
    }

    public static string Script()
    {
        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("finnos-setup.sh")!;
        using var reader = new StreamReader(stream);
        return reader.ReadToEnd().ReplaceLineEndings("\n");
    }
}

public sealed record HandoffResult(bool Succeeded, string Message, string Warning = "")
{
    public static HandoffResult? Parse(string text)
    {
        var values = new Dictionary<string, string>();
        foreach (string line in text.Split('\n'))
            if (line.TrimEnd('\r').Split('=', 2) is [var key, var value]) values[key] = value;
        string message = values.GetValueOrDefault("message", "");
        return values.GetValueOrDefault("status") switch
        {
            "success" => new(true, message, values.GetValueOrDefault("warning", "")),
            "failed" => new(false, message),
            _ => null,
        };
    }
}
