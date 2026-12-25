using System.Buffers.Binary;
using System.Text;

namespace FinnOS.Installer.Core;

/// <summary>Builds the EFI_LOAD_OPTION structure (UEFI specification, section 3.1.3).</summary>
public static class EfiLoadOption
{
    public static byte[] Create(string description, PartitionInfo partition, int sectorSize, string loaderPath)
    {
        byte[] path = [.. HardDriveNode(partition, sectorSize), .. FilePathNode(loaderPath), 0x7F, 0xFF, 4, 0];
        byte[] name = Encoding.Unicode.GetBytes(description + '\0');
        byte[] option = new byte[6 + name.Length + path.Length];
        BinaryPrimitives.WriteUInt32LittleEndian(option, 1); // LOAD_OPTION_ACTIVE
        BinaryPrimitives.WriteUInt16LittleEndian(option.AsSpan(4), checked((ushort)path.Length));
        name.CopyTo(option, 6);
        path.CopyTo(option, 6 + name.Length);
        return option;
    }

    public static string? Description(ReadOnlySpan<byte> option)
    {
        for (int i = 6; i + 1 < option.Length; i += 2)
            if (option[i] == 0 && option[i + 1] == 0) return Encoding.Unicode.GetString(option[6..i]);
        return null;
    }

    private static byte[] HardDriveNode(PartitionInfo partition, int sectorSize)
    {
        byte[] node = new byte[42];
        node[0] = 4;
        node[1] = 1;
        BinaryPrimitives.WriteUInt16LittleEndian(node.AsSpan(2), 42);
        BinaryPrimitives.WriteUInt32LittleEndian(node.AsSpan(4), (uint)partition.Number);
        BinaryPrimitives.WriteUInt64LittleEndian(node.AsSpan(8), (ulong)(partition.Offset / sectorSize));
        BinaryPrimitives.WriteUInt64LittleEndian(node.AsSpan(16), (ulong)(partition.Size / sectorSize));
        partition.Id.ToByteArray().CopyTo(node, 24);
        node[40] = 2; // GPT
        node[41] = 2; // GUID signature
        return node;
    }

    private static byte[] FilePathNode(string loaderPath)
    {
        byte[] text = Encoding.Unicode.GetBytes(loaderPath + '\0');
        byte[] node = new byte[4 + text.Length];
        node[0] = 4;
        node[1] = 4;
        BinaryPrimitives.WriteUInt16LittleEndian(node.AsSpan(2), checked((ushort)node.Length));
        text.CopyTo(node, 4);
        return node;
    }
}
