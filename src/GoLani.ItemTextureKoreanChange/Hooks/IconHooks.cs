using BepInEx.Logging;
using EFT.InventoryLogic;
using GoLani.TextureCore;
using HarmonyLib;
using UnityEngine;
using IconBase = IconCreatorBase<EFT.InventoryLogic.Item, ItemIcon>;

namespace GoLani.ItemTextureKoreanChange.Hooks;

internal static class IconHooks
{
    public static void Install(Harmony harmony)
    {
        void Hook(Type type, string method, string patch, params Type[] args)
        {
            var target = AccessTools.DeclaredMethod(type, method, args)
                ?? throw new MissingMethodException(type.FullName, method);
            harmony.Patch(target, prefix: new HarmonyMethod(typeof(IconHooks), patch));
        }

        Hook(typeof(ItemIconCreator), "GetItemIcon", nameof(BeforeLookup),
            typeof(Item), typeof(IntVec2).MakeByRefType(), typeof(bool));
        Hook(typeof(ItemIconCreator), "RenderModel", nameof(BeforeLookup), typeof(Item), typeof(IconBase.SpriteFactory));
        Hook(typeof(ItemIconCreator), "RequestMipZero", nameof(BeforeMip), typeof(GameObject));
        Hook(typeof(IconBase), "CaptureSpriteOfModel", nameof(BeforeCapture),
            typeof(GameObject), typeof(IntVec2).MakeByRefType(), typeof(PreviewPivot));
    }

    // RenderModel starts with an Item, before its model exists. The factory hooks
    // attach that item's context and these prefixes flush same-frame completions.
    private static void BeforeLookup() => Plugin.Run(runtime => runtime.Icons.Check());
    private static void BeforeMip(GameObject __0) =>
        Plugin.Run(runtime => runtime.BeforeIcon(__0, "RequestMipZero"));
    private static void BeforeCapture(GameObject __0) =>
        Plugin.Run(runtime => runtime.BeforeIcon(__0, "CaptureSpriteOfModel"));
}

internal sealed class IconInvalidation(string folder, string fingerprint, bool enabled, ManualLogSource log)
{
    private bool checkedCache;

    public void Check()
    {
        if (checkedCache || !enabled) return;
        string path = ItemIconCache.Path;
        if (string.IsNullOrWhiteSpace(path)) return; // Game has not initialized the cache yet.
        checkedCache = true;
        log.LogInfo($"ItemIconCache.Path={path}");
        if (IconCacheState.ClearIfChanged(folder, fingerprint, ItemIconCache.ClearIconCache))
            log.LogInfo($"Cleared item icons for {fingerprint}");
    }
}
