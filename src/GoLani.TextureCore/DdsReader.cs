using System.Buffers.Binary;
using System.Numerics;
using System.Security.Cryptography;
using System.Text;

namespace GoLani.TextureCore;

public sealed class DdsImage
{
    private readonly byte[] bytes;

    internal DdsImage(byte[] data, int header, int width, int height, int mips, string format, bool? srgb)
    {
        bytes = data;
        HeaderLength = header;
        Width = width;
        Height = height;
        MipCount = mips;
        Format = format;
        SRgb = srgb;
    }

    public int HeaderLength { get; }
    public int Width { get; }
    public int Height { get; }
    public int MipCount { get; }
    public string Format { get; }
    public bool? SRgb { get; } // Legacy FourCC does not specify transfer function.
    public ReadOnlySpan<byte> Payload => bytes.AsSpan(HeaderLength);

    public bool VerifySha256(string expected) =>
        Convert.ToHexStringLower(SHA256.HashData(Payload)) == expected;

    public void Validate(TextureEntry entry)
    {
        if (Width != entry.Width || Height != entry.Height || MipCount != entry.MipCount ||
            Format != entry.Format || (SRgb.HasValue && SRgb != entry.SRgb))
            throw new InvalidDataException($"{entry.File}: DDS metadata mismatch");
        if (!VerifySha256(entry.PayloadSha256))
            throw new InvalidDataException($"{entry.File}: DDS payload SHA-256 mismatch");
    }
}

public static class DdsReader
{
    public static int PayloadSize(int width, int height, int mips, string format)
    {
        if (width <= 0 || height <= 0)
            throw new InvalidDataException("Invalid DDS dimensions");
        if (mips < 1 || mips > 1 + BitOperations.Log2((uint)Math.Max(width, height)))
            throw new InvalidDataException("Invalid DDS mip count");
        int block = format switch
        {
            "DXT1" => 8, "DXT5" or "BC7" => 16,
            _ => throw new InvalidDataException($"Unsupported DDS format {format}")
        };
        long size = 0;
        for (int i = 0; i < mips; i++)
        {
            size += ((width + 3L) / 4) * ((height + 3L) / 4) * block;
            if (size > int.MaxValue) throw new InvalidDataException("DDS payload too large");
            width = Math.Max(1, width / 2);
            height = Math.Max(1, height / 2);
        }
        return (int)size;
    }

    public static DdsImage Read(string path) => Decode(File.ReadAllBytes(path));
    public static DdsImage Parse(ReadOnlySpan<byte> data) => Decode(data.ToArray());

    private static DdsImage Decode(byte[] data)
    {
        int Field(int offset) => BinaryPrimitives.ReadInt32LittleEndian(data.AsSpan(offset));
        if (data.Length < 128) throw new InvalidDataException("Truncated DDS header");
        if (!data.AsSpan(0, 4).SequenceEqual("DDS "u8)) throw new InvalidDataException("Invalid DDS magic");
        if (Field(4) != 124 || Field(76) != 32 || (Field(80) & 4) == 0)
            throw new InvalidDataException("Invalid DDS header or missing FourCC");
        if (Field(24) is < 0 or > 1 || (Field(112) & 0x20FE00) != 0)
            throw new InvalidDataException("Expected one 2D DDS surface");

        int width = Field(16), height = Field(12), mips = Field(28), header = 128;
        string format = Encoding.ASCII.GetString(data, 84, 4);
        bool? srgb = null;
        if (format == "DX10")
        {
            header = 148;
            if (data.Length < header) throw new InvalidDataException("Truncated DDS DX10 header");
            if (Field(132) != 3 || (Field(136) & 4) != 0 || Field(140) != 1)
                throw new InvalidDataException("Expected one DX10 Texture2D");
            (format, srgb) = Field(128) switch
            {
                71 => ("DXT1", false), 72 => ("DXT1", true),
                77 => ("DXT5", false), 78 => ("DXT5", true),
                98 => ("BC7", false), 99 => ("BC7", true),
                _ => throw new InvalidDataException($"Unsupported DXGI format {Field(128)}")
            };
        }
        else if (format is not ("DXT1" or "DXT5"))
            throw new InvalidDataException($"Unsupported DDS FourCC {format}");

        int expected = PayloadSize(width, height, mips, format);
        if (data.Length - header != expected)
            throw new InvalidDataException($"DDS mip payload expected {expected} bytes, got {data.Length - header}");
        return new DdsImage(data, header, width, height, mips, format, srgb);
    }
}
