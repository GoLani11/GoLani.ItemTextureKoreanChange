using System.Collections.Immutable;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.Json.Serialization.Metadata;
using System.Text.RegularExpressions;

namespace GoLani.TextureCore;

public static class ManifestLoader
{
    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        // Computed [JsonIgnore] properties must also be rejected as input keys.
        TypeInfoResolver = new DefaultJsonTypeInfoResolver().WithAddedModifier(info =>
        {
            for (int i = info.Properties.Count - 1; i >= 0; i--)
                if (info.Properties[i] is { Get: null, Set: null }) info.Properties.RemoveAt(i);
        }),
        RespectRequiredConstructorParameters = true,
        RespectNullableAnnotations = true,
        AllowDuplicateProperties = false,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow
    };

    public static RuntimeManifest Load(string path) => Parse(File.ReadAllText(path));

    public static RuntimeManifest Parse(string json)
    {
        RuntimeManifest manifest;
        try
        {
            manifest = JsonSerializer.Deserialize<RuntimeManifest>(json, Options)
                ?? throw new InvalidDataException("Missing manifest");
        }
        catch (JsonException ex)
        {
            throw new InvalidDataException($"Invalid runtime manifest: {ex.Message}", ex);
        }

        if (manifest.Version != 1 ||
            manifest.Mode is not (RuntimeManifest.Passthrough or RuntimeManifest.TestPattern or RuntimeManifest.Localized) ||
            manifest.Textures.IsDefaultOrEmpty)
            throw new InvalidDataException("Expected a nonempty v1 passthrough, testpattern or localized manifest");

        var keys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var entry in manifest.Textures)
        {
            if (entry is null || string.IsNullOrWhiteSpace(entry.Name) ||
                !Regex.IsMatch(entry.Cab, @"^CAB-[a-fA-F0-9]{32}\z") ||
                !Regex.IsMatch(entry.PathId, @"^-?[1-9][0-9]*\z") ||
                !long.TryParse(entry.PathId, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out _) ||
                !keys.Add(entry.Key) || entry.Format is not ("DXT1" or "DXT5") ||
                !Regex.IsMatch(entry.File, "^" + manifest.Mode + @"/[A-Za-z0-9_-]+\.dds\z") ||
                !Regex.IsMatch(entry.OriginalSha256, @"^[a-f0-9]{64}\z") ||
                !Regex.IsMatch(entry.PayloadSha256, @"^[a-f0-9]{64}\z") ||
                entry.Bindings.IsDefaultOrEmpty)
                throw new InvalidDataException($"Invalid or duplicate texture entry: {entry?.Name}");
            DdsReader.PayloadSize(entry.Width, entry.Height, entry.MipCount, entry.Format);

            foreach (var binding in entry.Bindings)
            {
                if (binding is null || !Regex.IsMatch(binding.TemplateId, @"^[a-f0-9]{24}\z") ||
                    binding.Role is not ("Prefab" or "UsePrefab") || binding.MaterialSlot < 0 ||
                    binding.RendererPath.Split('/').Any(string.IsNullOrWhiteSpace) ||
                    string.IsNullOrWhiteSpace(binding.MaterialName) || string.IsNullOrWhiteSpace(binding.Shader) ||
                    !RuntimeManifest.Properties.Contains(binding.Property) ||
                    (binding.Property == "_BumpMap" && entry.SRgb))
                    throw new InvalidDataException($"Invalid binding for {entry.Name}");
            }
        }
        _ = new BindingMatcher(manifest); // Reject ambiguous normalized bindings at load time.
        return manifest;
    }

    internal static string Fingerprint(RuntimeManifest manifest)
    {
        var canonical = manifest.Textures.OrderBy(t => t.Key, StringComparer.Ordinal)
            .Select(t => t with
            {
                Bindings = t.Bindings.OrderBy(b => JsonSerializer.Serialize(b, Options), StringComparer.Ordinal)
                    .ToImmutableArray()
            });
        var data = JsonSerializer.SerializeToUtf8Bytes(new { manifest.Mode, Textures = canonical }, Options);
        return Convert.ToHexStringLower(SHA256.HashData(data));
    }
}
