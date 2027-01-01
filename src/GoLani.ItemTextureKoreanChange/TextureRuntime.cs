using BepInEx.Logging;
using EFT.InventoryLogic;
using GoLani.ItemTextureKoreanChange.Hooks;
using GoLani.ItemTextureKoreanChange.Rendering;
using GoLani.ItemTextureKoreanChange.Textures;
using GoLani.TextureCore;
using UnityEngine;
using GameTask = Il2CppSystem.Threading.Tasks.Task<UnityEngine.GameObject>;

namespace GoLani.ItemTextureKoreanChange;

internal sealed class TextureRuntime
{
    private sealed record Context(string Id, string? Role, string Method);
    private sealed record Pending(GameTask Task, Context Context, long Started);
    private readonly List<Pending> pending = new();
    private readonly Dictionary<int, (GameObject Root, Context Context)> models = new();
    private readonly Dictionary<int, long> returned = new();
    private long sequence;
    private readonly ManualLogSource log;
    private readonly BindingMatcher matcher;
    private readonly TextureRegistry registry;
    private readonly TextureApplier applier;
    public IconInvalidation Icons { get; }

    public TextureRuntime(string folder, string dataFolder, RuntimeManifest manifest,
        PluginConfig config, ManualLogSource log)
    {
        this.log = log;
        matcher = new BindingMatcher(manifest);
        registry = new TextureRegistry(dataFolder, config.MaxCacheMegabytes * 1048576L, log);
        if (config.Mode != PluginMode.ObserveOnly) registry.ValidateFiles(manifest);
        applier = new TextureApplier(matcher, registry, config, log);
        Icons = new IconInvalidation(folder, manifest.ContentFingerprint,
            config.Mode != PluginMode.ObserveOnly && config.AutoClearIconCacheOnChange, log);
    }

    private Context? GetContext(Item? item, string method)
    {
        if (item?.StringTemplateId is not { } id || !matcher.Targets(id)) return null;
        string? role = method switch
        {
            "CreateItemUsablePrefab" or "CreateItemUsablePrefabAsync" => "UsePrefab",
            "CreateLootPrefab" or "CreateCleanLootPrefab" or "CreateCleanLootPrefabAsync" => "Prefab",
            _ => null
        };
        return new Context(id, role, method);
    }

    public void Created(Item item, GameObject root, string method)
    {
        if (root && GetContext(item, method) is { } context) Apply(root, context);
    }

    public void Started(Item item, GameTask task, string method)
    {
        if (task == null || GetContext(item, method) is not { } context) return;
        pending.Add(new Pending(task, context, ++sequence));
        Drain();
    }

    private void Apply(GameObject root, Context context)
    {
        int id = root.GetInstanceID();
        if (models.TryGetValue(id, out var existing) &&
            (existing.Context.Id != context.Id || existing.Context.Role != context.Role))
            applier.Release(root);
        models[id] = (root, context);
        applier.Apply(root, context.Id, context.Role, context.Method);
    }

    private void Drain()
    {
        // Never block on a task or marshal a managed continuation into IL2CPP.
        for (int i = pending.Count - 1; i >= 0; i--)
        {
            var request = pending[i];
            try
            {
                if (!request.Task.IsCompleted) continue;
                if (request.Task.IsCompletedSuccessfully)
                {
                    var root = request.Task.Result;
                    if (root && returned.GetValueOrDefault(root.GetInstanceID()) < request.Started)
                        Apply(root, request.Context);
                }
                else log.LogWarning($"{request.Context.Method} did not complete successfully");
            }
            catch (Exception ex) { log.LogWarning($"Async texture hook failed: {ex}"); }
            pending.RemoveAt(i);
        }
        if (pending.Count == 0) returned.Clear();
    }

    public void BeforeIcon(GameObject model, string method)
    {
        Drain();
        if (model && models.TryGetValue(model.GetInstanceID(), out var saved) && saved.Root == model)
            applier.Apply(model, saved.Context.Id, saved.Context.Role, method);
    }

    public void ResetPool(GameObject root, bool returning = true)
    {
        if ((models.Count == 0 && pending.Count == 0) || !root) return;
        int id = root.GetInstanceID();
        // Checkout may be the very operation a pending factory request awaited.
        // Only a return invalidates an older task for the same GameObject.
        if (returning && pending.Count != 0) returned[id] = ++sequence;
        // A pooled container can own tracked child models without being a target itself.
        models.Remove(id);
        foreach (var (child, saved) in models.ToArray())
        {
            if (saved.Root && !saved.Root.transform.IsChildOf(root.transform)) continue;
            models.Remove(child);
            if (returning && pending.Count != 0) returned[child] = sequence;
        }
        applier.Release(root);
    }

    public void Tick()
    {
        if (pending.Count != 0) Drain();
        if (Time.frameCount % 120 != 0) return;
        foreach (var (id, saved) in models.ToArray())
            if (!saved.Root) models.Remove(id);
        applier.Release(onlyDestroyed: true);
    }

    public void Unload()
    {
        pending.Clear();
        returned.Clear();
        models.Clear();
        applier.Release();
        registry.Unload();
    }
}
