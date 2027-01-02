using BepInEx.Configuration;
using GoLani.TextureCore;

namespace GoLani.ItemTextureKoreanChange;

public enum PluginMode { ObserveOnly, Passthrough, TestPattern, Custom, Localized }

internal sealed class PluginConfig(ConfigFile config)
{
    public bool Enabled { get; } = config.Bind("General", "Enabled", true, "Enable on next launch.").Value;
    public PluginMode Mode { get; } = config.Bind("General", "Mode", PluginMode.Localized,
        "Localized loads manifest.localized.json. ObserveOnly logs testpattern bindings without uploading textures or clearing icons.").Value;
    public string CustomManifestPath { get; } = config.Bind("General", "CustomManifestPath", "",
        "Absolute path or path relative to the plugin directory. Use a v1 manifest.").Value;
    public bool VerboseDiagnostics { get; } = config.Bind("General", "VerboseDiagnostics", true,
        "Log renderer and texture metadata for target items.").Value;
    public bool AutoClearIconCacheOnChange { get; } = config.Bind("General", "AutoClearIconCacheOnChange", true,
        "Clear the game's item icon cache once on first use or when the selected content changes.").Value;
    public int MaxCacheMegabytes { get; } = config.Bind("General", "MaxCacheMegabytes", 1024,
        "Maximum estimated GPU MiB for replacement mip chains.").Value;

    public string? ExpectedMode => Mode switch
    {
        PluginMode.Custom when !string.IsNullOrWhiteSpace(CustomManifestPath) => null,
        PluginMode.Passthrough => RuntimeManifest.Passthrough,
        PluginMode.TestPattern or PluginMode.ObserveOnly => RuntimeManifest.TestPattern,
        PluginMode.Localized => RuntimeManifest.Localized,
        _ => throw new InvalidDataException("Invalid Mode or missing CustomManifestPath")
    };

    public string ManifestPath(string folder) => ExpectedMode is string mode
        ? Path.Combine(folder, $"manifest.{mode}.json")
        : Path.GetFullPath(CustomManifestPath, folder);
}
