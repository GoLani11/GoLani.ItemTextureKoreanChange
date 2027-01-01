using System.Collections.Immutable;
using System.Text.Json.Serialization;

namespace GoLani.TextureCore;

public sealed record RuntimeManifest(int Version, string Mode, ImmutableArray<TextureEntry> Textures)
{
    public const string Passthrough = "passthrough";
    public const string TestPattern = "testpattern";
    public const string Localized = "localized";
    public static ImmutableArray<string> Properties { get; } = ["_MainTex", "_BumpMap", "_SpecMap"];

    [JsonIgnore] public string ContentFingerprint => ManifestLoader.Fingerprint(this);
}

public sealed record TextureEntry(
    string Name, string Cab, string PathId, int Width, int Height, string Format, int MipCount,
    [property: JsonPropertyName("sRGB")] bool SRgb, string File, string OriginalSha256,
    string PayloadSha256, ImmutableArray<Binding> Bindings)
{
    [JsonIgnore] public string Key => $"{Cab}:{PathId}";
}

public sealed record Binding(string TemplateId, string Role, string RendererPath, int MaterialSlot,
    string MaterialName, string Shader, string Property);
