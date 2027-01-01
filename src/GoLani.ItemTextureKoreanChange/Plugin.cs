using BepInEx;
using BepInEx.Unity.IL2CPP;
using GoLani.ItemTextureKoreanChange.Hooks;
using GoLani.TextureCore;
using HarmonyLib;
using UnityEngine;

namespace GoLani.ItemTextureKoreanChange;

[BepInPlugin(Id, "GoLani Item Texture Korean Change", "0.1.0")]
[BepInProcess("EscapeFromTarkov.exe")]
public sealed class Plugin : BasePlugin
{
    private const string Id = "com.golani.itemtexturekoreanchange";
    private static Plugin? active;
    private readonly Harmony harmony = new(Id);
    private TextureRuntime? runtime;
    private TextureUpdate? pump;
    private int mainThread;

    public override void Load()
    {
        try
        {
            var config = new PluginConfig(Config);
            if (!config.Enabled) return;
            mainThread = Environment.CurrentManagedThreadId;
            string folder = Path.GetDirectoryName(typeof(Plugin).Assembly.Location)!;
            string path = config.ManifestPath(folder);
            var manifest = ManifestLoader.Load(path);
            if (config.ExpectedMode is string expected && manifest.Mode != expected)
                throw new InvalidDataException($"Unexpected mode in {path}");

            runtime = new TextureRuntime(folder, Path.GetDirectoryName(path)!, manifest, config, Log);
            pump = AddComponent<TextureUpdate>();
            PoolHooks.Install(harmony);
            ObjectsFactoryHooks.Install(harmony);
            IconHooks.Install(harmony);
            active = this;
            Log.LogInfo($"Enabled {config.Mode}: {manifest.Textures.Length} textures from {path}, " +
                        $"fingerprint={manifest.ContentFingerprint}");
        }
        catch (Exception ex)
        {
            Log.LogError($"Item texture plugin disabled: {ex}");
            Unload();
        }
    }

    internal static void Run(Action<TextureRuntime> action)
    {
        var plugin = active;
        if (plugin?.runtime is not { } current) return;
        try
        {
            if (plugin.mainThread != Environment.CurrentManagedThreadId)
            {
                plugin.Log.LogWarning("Skipped off-main-thread texture hook");
                return;
            }
            action(current);
        }
        catch (Exception ex) { plugin.Log.LogWarning($"Texture hook skipped: {ex}"); }
    }

    public override bool Unload()
    {
        active = null;
        try { harmony.UnpatchSelf(); }
        catch (Exception ex) { Log.LogWarning(ex); }
        try { if (pump != null) UnityEngine.Object.Destroy(pump); }
        catch (Exception ex) { Log.LogWarning(ex); }
        try { runtime?.Unload(); }
        catch (Exception ex) { Log.LogWarning(ex); }
        pump = null;
        runtime = null;
        return true;
    }
}

public sealed class TextureUpdate(IntPtr pointer) : MonoBehaviour(pointer)
{
    public void Update() => Plugin.Run(static runtime => runtime.Tick());
}
