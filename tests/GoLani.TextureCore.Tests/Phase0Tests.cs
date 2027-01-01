using System.Buffers.Binary;
using System.Text.Json.Nodes;
using Xunit;

namespace GoLani.TextureCore.Tests;

public class Phase0Tests
{
    private static readonly string Root = Path.GetFullPath("../../../../../workspace/phase0", AppContext.BaseDirectory);
    private static string FileName(string mode) => Path.Combine(Root, $"manifest.{mode}.json");
    private static RuntimeManifest Load(string mode = "testpattern") => ManifestLoader.Load(FileName(mode));

    [Theory]
    [InlineData("passthrough")]
    [InlineData("testpattern")]
    public void RealChainsMatchManifest(string mode)
    {
        var manifest = Load(mode);
        Assert.Equal(mode, manifest.Mode);
        Assert.Equal(7, manifest.Textures.Length);
        Assert.Equal(7, manifest.Textures.Select(t => t.File).Distinct().Count());
        foreach (var entry in manifest.Textures)
        {
            var image = DdsReader.Read(Path.Combine(Root, entry.File));
            image.Validate(entry);
            Assert.True(image.VerifySha256(entry.PayloadSha256));
            Assert.Equal(128, image.HeaderLength);
            Assert.Null(image.SRgb);
            int size = Enumerable.Range(0, entry.MipCount).Sum(i =>
                Math.Max(1, ((entry.Width >> i) + 3) / 4) * Math.Max(1, ((entry.Height >> i) + 3) / 4)
                * (entry.Format == "DXT1" ? 8 : 16));
            Assert.Equal(size, image.Payload.Length);
            Assert.Throws<InvalidDataException>(() => image.Validate(entry with { Height = 3 }));
            Assert.Throws<InvalidDataException>(() => image.Validate(entry with { PayloadSha256 = new string('0', 64) }));
        }
    }

    [Theory]
    [InlineData(71, "DXT1", false)]
    [InlineData(72, "DXT1", true)]
    [InlineData(77, "DXT5", false)]
    [InlineData(78, "DXT5", true)]
    [InlineData(98, "BC7", false)]
    [InlineData(99, "BC7", true)]
    public void ExtendedHeadersWithOddSizedMips(int dxgi, string format, bool srgb)
    {
        // 7x5, 3x2, 1x1 => 4 + 1 + 1 blocks.
        var bytes = new byte[148 + 6 * (format == "DXT1" ? 8 : 16)];
        void Set(int offset, int value) => BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(offset), value);
        "DDS "u8.CopyTo(bytes);
        Set(4, 124); Set(12, 5); Set(16, 7); Set(28, 3); Set(76, 32); Set(80, 4);
        "DX10"u8.CopyTo(bytes.AsSpan(84));
        Set(128, dxgi); Set(132, 3); Set(140, 1);
        var image = DdsReader.Parse(bytes);
        Assert.Equal(148, image.HeaderLength);
        Assert.Equal(format, image.Format);
        Assert.Equal(srgb, image.SRgb);
        bytes[^1] = 1;
        Assert.Equal(0, image.Payload[^1]);
        Set(128, 100);
        Assert.Throws<InvalidDataException>(() => DdsReader.Parse(bytes));
        Set(128, dxgi); Set(140, 2);
        Assert.Throws<InvalidDataException>(() => DdsReader.Parse(bytes));
        Assert.Throws<InvalidDataException>(() => DdsReader.Parse(bytes[..147]));
    }

    [Fact]
    public void RejectsMalformedDds()
    {
        var bytes = File.ReadAllBytes(Path.Combine(Root, Load().Textures[0].File));
        void Reject(byte[] input, string reason) =>
            Assert.Contains(reason, Assert.Throws<InvalidDataException>(() => DdsReader.Parse(input)).Message);
        Reject(bytes[..127], "header");
        Reject(bytes[..^1], "payload");
        Reject([..bytes, 0], "payload");
        foreach (var (offset, value, reason) in new[] { (0, 0, "magic"), (12, 0, "dimensions"),
                     (28, 12, "mip count"), (28, 0, "mip count"), (28, 10, "payload"), (84, 0, "FourCC") })
        {
            var copy = bytes.ToArray();
            BinaryPrimitives.WriteInt32LittleEndian(copy.AsSpan(offset), value);
            Reject(copy, reason);
        }
    }

    [Fact]
    public void IconCacheChangeIsCommittedOnlyAfterSuccessfulClear()
    {
        var folder = Directory.CreateTempSubdirectory();
        try
        {
            int clears = 0;
            bool Check(string hash) => IconCacheState.ClearIfChanged(folder.FullName, hash, () => clears++);
            var a = Load().ContentFingerprint;
            var b = Load("passthrough").ContentFingerprint;
            Assert.True(Check(a));
            Assert.False(Check(a));
            Assert.Throws<IOException>(() => IconCacheState.ClearIfChanged(folder.FullName, b,
                () => throw new IOException("Simulated cache error")));
            Assert.False(Check(a));
            Assert.True(Check(b));
            Assert.False(Check(b));
            File.WriteAllText(Path.Combine(folder.FullName, ".state.json"), "{");
            Assert.True(Check(b));
            Assert.Equal(3, clears);
        }
        finally { folder.Delete(recursive: true); }
    }

    [Fact]
    public void FingerprintIsOrderIndependentAndContentSensitive()
    {
        var manifest = Load();
        string hash = manifest.ContentFingerprint;
        Assert.Matches("^[a-f0-9]{64}$", hash);
        Assert.NotEqual(hash, Load("passthrough").ContentFingerprint);
        Assert.NotEqual(hash, (manifest with { Mode = "passthrough" }).ContentFingerprint);
        var changed = manifest.Textures[0] with { PayloadSha256 = new string('1', 64) };
        Assert.NotEqual(hash, (manifest with { Textures = manifest.Textures.SetItem(0, changed) }).ContentFingerprint);
        var reversed = manifest.Textures.Reverse().Select(t => t with { Bindings = [..t.Bindings.Reverse()] });
        Assert.Equal(hash, (manifest with { Textures = [..reversed] }).ContentFingerprint);
    }

    [Theory]
    [InlineData("version", "2")]
    [InlineData("mode", "\"custom\"")]
    [InlineData("textures", "[]")]
    [InlineData("extra", "1")]
    [InlineData("contentFingerprint", "1")]
    [InlineData("textures.0.key", "1")]
    [InlineData("textures.0.pathId", "\"9223372036854775808\"")]
    [InlineData("textures.0.file", "\"../bad.dds\"")]
    [InlineData("textures.0.format", "\"BC7\"")]
    [InlineData("textures.0.cab", "null")]
    [InlineData("textures.0.payloadSha256", "\"bad\"")]
    [InlineData("textures.0.bindings.0.property", "\"_Cube\"")]
    [InlineData("textures.0.bindings.0.materialSlot", "-1")]
    [InlineData("textures.0.bindings.0.role", "\"Unknown\"")]
    [InlineData("textures.0.bindings.0.templateId", "\"x\"")]
    public void InvalidManifestIsRejected(string path, string value)
    {
        var json = JsonNode.Parse(File.ReadAllText(FileName("testpattern")))!;
        var keys = path.Split('.');
        var node = json;
        foreach (string key in keys[..^1]) node = key == "0" ? node[0]! : node[key]!;
        node[keys[^1]] = JsonNode.Parse(value);
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(json.ToJsonString()));
    }

    [Fact]
    public void MissingAndAmbiguousBindingsAreRejected()
    {
        var root = JsonNode.Parse(File.ReadAllText(FileName("testpattern")))!;
        var bindings = root["textures"]![0]!["bindings"]!.AsArray();
        bindings.Add(bindings[0]!.DeepClone());
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(root.ToJsonString()));
        bindings.RemoveAt(0);
        bindings[0]!.AsObject().Remove("materialSlot");
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(root.ToJsonString()));
    }

    [Theory]
    [InlineData("passthrough")]
    [InlineData("testpattern")]
    public void ExactContextIsRequiredForEveryBinding(string mode)
    {
        var manifest = Load(mode);
        var matcher = new BindingMatcher(manifest);
        var bindings = manifest.Textures.SelectMany(t => t.Bindings).ToList();
        Assert.Equal(23, bindings.Count);
        Assert.Equal(5, bindings.Select(b => b.TemplateId).Distinct().Count());
        Assert.Equal(3, manifest.Textures.Count(t => t.Name.Contains("sprats")));
        foreach (var entry in manifest.Textures)
        foreach (var b in entry.Bindings)
        {
            var context = new TextureContext(b, entry.Name, entry.Width, entry.Height);
            Assert.Same(entry, matcher.Match(context));
            var path = b.RendererPath.Replace(".generated", "").Replace("/", "(Clone)/") + "(Clone)";
            Assert.Same(entry, matcher.Match(context with { Binding = b with
                { RendererPath = path, MaterialName = b.MaterialName + " (Instance)" } }));
            Assert.Null(matcher.Match(context with { Width = 1 }));
            Assert.Null(matcher.Match(context with { Height = 1 }));
            Assert.Null(matcher.Match(context with { OriginalTextureName = "other" }));
            foreach (var other in new[] { b with { Role = b.Role == "Prefab" ? "UsePrefab" : "Prefab" },
                         b with { MaterialName = "other" }, b with { Shader = "other" },
                         b with { MaterialSlot = 2 }, b with { RendererPath = "other/" + b.RendererPath },
                         b with { Property = "_BumpMap" }, b with { Property = "_SpecMap" } })
                Assert.Null(matcher.Match(context with { Binding = other }));
            foreach (var id in bindings.Select(x => x.TemplateId).Distinct().Where(id => id != b.TemplateId))
                Assert.Null(matcher.Match(context with { Binding = b with { TemplateId = id } }));
        }
        var cola = manifest.Textures.Where(t => t.Name.Contains("cola")).ToList();
        Assert.Equal(2, cola.Count);
        foreach (var t in cola)
        foreach (var b in t.Bindings)
            Assert.Null(matcher.Match(new(b, cola.Single(other => other != t).Name, t.Width, t.Height)));
    }
}
