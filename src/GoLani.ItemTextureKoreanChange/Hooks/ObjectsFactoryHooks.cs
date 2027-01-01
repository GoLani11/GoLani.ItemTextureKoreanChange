using System.Reflection;
using EFT;
using EFT.CameraControl;
using EFT.InventoryLogic;
using HarmonyLib;
using UnityEngine;
using GameTask = Il2CppSystem.Threading.Tasks.Task<UnityEngine.GameObject>;

namespace GoLani.ItemTextureKoreanChange.Hooks;

internal static class ObjectsFactoryHooks
{
    public static void Install(Harmony harmony)
    {
        void Hook(string name, string patch, params Type[] args)
        {
            var target = AccessTools.DeclaredMethod(typeof(ObjectsFactory), name, args);
            if (target is null || target.ReturnType != (patch == nameof(Created) ? typeof(GameObject) : typeof(GameTask)))
                throw new MissingMethodException(typeof(ObjectsFactory).FullName, name);
            harmony.Patch(target, postfix: new HarmonyMethod(typeof(ObjectsFactoryHooks), patch));
        }

        Hook("CreateItem", nameof(Created), typeof(Item), typeof(bool));
        Hook("CreateItem", nameof(Created), typeof(Item), typeof(ECameraType), typeof(IPlayer), typeof(bool));
        Hook("CreateLootPrefab", nameof(Created), typeof(Item), typeof(ECameraType), typeof(IPlayer));
        Hook("CreateCleanLootPrefab", nameof(Created), typeof(Item), typeof(ECameraType), typeof(IPlayer));
        Hook("CreateItemUsablePrefab", nameof(Created), typeof(Item), typeof(IPlayer));
        Hook("CreateCleanLootPrefabAsync", nameof(Started), typeof(Item), typeof(IPlayer));
        Hook("CreateItemUsablePrefabAsync", nameof(Started), typeof(Item), typeof(IPlayer));
        Hook("CreateItemAsync", nameof(Started), typeof(Item), typeof(ECameraType), typeof(IPlayer),
            typeof(bool), typeof(Diz.Jobs.YieldDelegate), typeof(Il2CppSystem.Threading.CancellationToken));
        // PopOrCreate and both InstantiateWithoutPool overloads lack an Item.
        // The enclosing item factory supplies the authoritative template instead.
    }

    private static void Created(Item __0, GameObject __result, MethodBase __originalMethod) =>
        Plugin.Run(runtime => runtime.Created(__0, __result, __originalMethod.Name));

    private static void Started(Item __0, GameTask __result, MethodBase __originalMethod) =>
        Plugin.Run(runtime => runtime.Started(__0, __result, __originalMethod.Name));
}
