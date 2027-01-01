using System.Text.Json;
using BepInEx.Logging;
using GoLani.ItemTextureKoreanChange.Textures;
using GoLani.TextureCore;
using UnityEngine;
using Object = UnityEngine.Object;

namespace GoLani.ItemTextureKoreanChange.Rendering;

internal sealed class TextureApplier(BindingMatcher matcher, TextureRegistry registry, PluginConfig config,
    ManualLogSource log)
{
    private sealed record Override(string Property, Texture2D Source, Texture2D Replacement, string Key);
    private sealed record Change(Renderer Renderer, int Slot, Material Original, Material? OwnedMaterial,
        List<Override> Overrides);
    private readonly Dictionary<(int Renderer, int Slot), Change> changes = new();

    public void Apply(GameObject root, string templateId, string? role, string method)
    {
        foreach (var renderer in root.GetComponentsInChildren<Renderer>(true))
        {
            if (!renderer) continue;
            try
            {
                string path = RendererPath(root.transform, renderer.transform);
                var materials = renderer.sharedMaterials;
                for (int slot = 0; slot < materials.Length; slot++)
                {
                    try { ApplySlot(root, templateId, role, method, renderer, path, slot, materials[slot]); }
                    catch (Exception ex) { log.LogWarning($"{method} {templateId} {path}[{slot}]: {ex}"); }
                }
            }
            catch (Exception ex) { log.LogWarning($"{method} {templateId}: {ex}"); }
        }
    }

    private static string RendererPath(Transform root, Transform node)
    {
        var parts = new Stack<string>();
        while (true)
        {
            string name = node.name;
            parts.Push(name);
            // Container prefabs may wrap the instantiated weapon model.
            if (node == root || name.EndsWith(".generated", StringComparison.Ordinal) ||
                name.EndsWith(".generated(Clone)", StringComparison.Ordinal) ||
                name.EndsWith(".generated (Clone)", StringComparison.Ordinal)) break;
            node = node.parent;
            if (!node) throw new InvalidOperationException("Renderer left its prefab");
        }
        return string.Join('/', parts);
    }

    private void ApplySlot(GameObject root, string templateId, string? role, string method,
        Renderer renderer, string path, int slot, Material material)
    {
        var global = new MaterialPropertyBlock();
        var local = new MaterialPropertyBlock();
        renderer.GetPropertyBlock(global);
        renderer.GetPropertyBlock(local, slot);
        var key = (renderer.GetInstanceID(), slot);
        if (changes.TryGetValue(key, out var change))
        {
            if (change.OwnedMaterial != null
                ? material == change.OwnedMaterial &&
                  change.Overrides.All(p => material.GetTexture(p.Property) == p.Replacement)
                : material == change.Original && change.Overrides.All(p => local.GetTexture(p.Property) == p.Replacement))
                return;
            Restore(change);
            changes.Remove(key);
            material = renderer.sharedMaterials[slot];
            renderer.GetPropertyBlock(local, slot);
        }
        if (!material || !material.shader) return;
        var matches = new List<(string Property, Texture2D Source, TextureEntry Entry)>();
        foreach (string property in RuntimeManifest.Properties)
        {
            if (!material.HasProperty(property)) continue;
            var source = material.GetTexture(property)?.TryCast<Texture2D>();
            if (source == null || !source) continue;
            string shader = material.shader.name;
            string name = source.name;
            int width = source.width, height = source.height;
            TextureEntry? Find(string candidate) => matcher.Match(new TextureContext(
                new Binding(templateId, candidate, path, slot, material.name, shader, property), name, width, height));

            // CreateItem handles both roles. Require a unique full match if no role was specified.
            var prefab = role is null or "Prefab" ? Find("Prefab") : null;
            var usable = role is null or "UsePrefab" ? Find("UsePrefab") : null;
            var entry = prefab is not null && usable is not null ? null : prefab ?? usable;
            if (config.VerboseDiagnostics || config.Mode == PluginMode.ObserveOnly)
            {
                log.LogInfo(JsonSerializer.Serialize(new
                {
                    method, templateId, prefabName = root.name, rendererPath = path, slot,
                    role = role ?? (usable != null ? "UsePrefab" : prefab != null ? "Prefab" : null),
                    materialName = material.name, shader, property, texName = name,
                    format = source.format.ToString(), width, height, mipCount = source.mipmapCount,
                    source.isReadable, source.isDataSRGB, hasRendererMpb = !global.isEmpty,
                    hasSlotMpb = !local.isEmpty, matchedEntry = entry?.Key
                }));
            }
            if (entry is null || config.Mode == PluginMode.ObserveOnly) continue;

            // Do not compete with a different texture override. Setting an indexed block
            // masks a renderer-wide block, so leave both blocks alone in that case.
            if (global.HasProperty(property) ||
                (local.HasProperty(property) && (local.GetTexture(property) != source || !global.isEmpty)))
            {
                log.LogWarning($"Existing {property} override at {path}[{slot}], leaving it in place");
                continue;
            }
            matches.Add((property, source, entry));
        }
        if (matches.Count == 0) return;

        // A single transaction per slot, including partial acquisition failures.
        var overrides = new List<Override>(matches.Count);
        Material? clone = null;
        try
        {
            if (!global.isEmpty) clone = new Material(material);
            foreach (var (property, source, entry) in matches)
            {
                var replacement = registry.Acquire(entry, source);
                overrides.Add(new Override(property, source, replacement, entry.Key));
                if (clone != null) clone.SetTexture(property, replacement);
                else local.SetTexture(property, replacement);
            }
            // Track ownership before publishing to the native renderer.
            changes.Add(key, new Change(renderer, slot, material, clone, overrides));
            if (clone != null)
            {
                var materials = renderer.sharedMaterials;
                materials[slot] = clone;
                renderer.sharedMaterials = materials;
                if (renderer.sharedMaterials[slot] != clone || overrides.Any(p => clone.GetTexture(p.Property) != p.Replacement))
                    throw new InvalidOperationException("Material replacement was not retained");
            }
            else
            {
                renderer.SetPropertyBlock(local, slot);
                renderer.GetPropertyBlock(local, slot);
                if (overrides.Any(p => local.GetTexture(p.Property) != p.Replacement))
                    throw new InvalidOperationException("Texture override was not retained");
            }
        }
        catch
        {
            if (changes.TryGetValue(key, out var installed))
            {
                Restore(installed);
                changes.Remove(key);
            }
            else
            {
                if (clone != null) Object.Destroy(clone);
                foreach (var p in overrides) registry.Release(p.Key);
            }
            throw;
        }
    }

    // Restore only if our override is still installed. A fresh read preserves
    // unrelated properties other systems may have added after application.
    private void Restore(Change change)
    {
        var renderer = change.Renderer;
        if (renderer)
        {
            var materials = renderer.sharedMaterials;
            if (change.Slot < materials.Length)
            {
                if (change.OwnedMaterial != null)
                {
                    if (materials[change.Slot] == change.OwnedMaterial)
                    {
                        materials[change.Slot] = change.Original;
                        renderer.sharedMaterials = materials;
                    }
                }
                else
                {
                    var current = new MaterialPropertyBlock();
                    renderer.GetPropertyBlock(current, change.Slot);
                    var material = materials[change.Slot];
                    bool dirty = false;
                    foreach (var p in change.Overrides)
                    {
                        if (current.GetTexture(p.Property) != p.Replacement) continue;
                        var original = material && material.HasProperty(p.Property)
                            ? material.GetTexture(p.Property) : p.Source;
                        current.SetTexture(p.Property, original ?? p.Source);
                        dirty = true;
                    }
                    if (dirty) renderer.SetPropertyBlock(current, change.Slot);
                }
            }
        }
        if (change.OwnedMaterial != null) Object.Destroy(change.OwnedMaterial);
        foreach (var p in change.Overrides) registry.Release(p.Key);
    }

    public void Release(GameObject? root = null, bool onlyDestroyed = false)
    {
        foreach (var (key, change) in changes.ToArray())
        {
            try
            {
                if (change.Renderer && (onlyDestroyed ||
                    (root != null && !change.Renderer.transform.IsChildOf(root.transform)))) continue;
                Restore(change);
                changes.Remove(key);
            }
            catch (Exception ex) { log.LogWarning($"Could not restore {key}: {ex}"); }
        }
    }
}
