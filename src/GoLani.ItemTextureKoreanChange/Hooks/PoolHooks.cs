using EFT.AssetsManager;
using HarmonyLib;
using UnityEngine;

namespace GoLani.ItemTextureKoreanChange.Hooks;

internal static class PoolHooks
{
    public static void Install(Harmony harmony)
    {
        void Hook(string name, string patch, params Type[] args)
        {
            var target = AccessTools.DeclaredMethod(typeof(AssetPoolObject), name, args)
                ?? throw new MissingMethodException(nameof(AssetPoolObject), name);
            harmony.Patch(target, prefix: new HarmonyMethod(typeof(PoolHooks), patch));
        }

        Hook("OnGetFromPool", nameof(Checkout));
        Hook("ReturnToPool", nameof(ResetInstance));
        Hook("ReturnToPool", nameof(ResetObject), typeof(GameObject), typeof(bool));
        Hook("ReturnToPool", nameof(ResetAsset), typeof(AssetPoolObject), typeof(bool));
        Hook("ReturnToPool", nameof(ResetAsset), typeof(AssetPoolObject));
    }

    private static void Checkout(AssetPoolObject __instance) =>
        Plugin.Run(runtime => { if (__instance) runtime.ResetPool(__instance.gameObject, returning: false); });
    private static void ResetInstance(AssetPoolObject __instance) => ResetAsset(__instance);
    private static void ResetAsset(AssetPoolObject __0) =>
        Plugin.Run(runtime => { if (__0) runtime.ResetPool(__0.gameObject); });
    private static void ResetObject(GameObject __0) => Plugin.Run(runtime => runtime.ResetPool(__0));
}
