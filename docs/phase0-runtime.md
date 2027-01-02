# Phase 0 runtime texture plugin

Build from the repository root with .NET SDK 10 and Python 3.13. Generate the
fixtures with the [Phase 0 tools](../tools/README.md) first. The plugin project
reads the interop assemblies under `D:\SPT\BepInEx`. Set the MSBuild property
`SptRoot` to use another installation.

```powershell
dotnet build -c Release
dotnet test -c Release --no-build
python -m pytest -q
python tools/packaging/stage_phase0.py
```

The script stages one DLL, two manifests and 14 DDS files under
`dist/phase0/BepInEx/plugins/GoLani.ItemTextureKoreanChange/`. It prints the
manual PowerShell copy command. The plugin includes the tested core source.
The game provides all Unity, BepInEx, IL2CPP and EFT assemblies.

## Launch settings

Use `BepInEx/config/com.golani.itemtexturekoreanchange.cfg` under section
`[General]`. Settings take effect on the next launch.

| Key | Default | Effect |
| --- | --- | --- |
| Enabled | true | Install all hooks after validation |
| Mode | Localized | For Phase 0 set TestPattern or Passthrough explicitly. ObserveOnly and Custom remain available. |
| CustomManifestPath | empty | v1 JSON, absolute or relative to the plugin folder |
| VerboseDiagnostics | true | Log target renderer metadata and matched keys |
| AutoClearIconCacheOnChange | true | Invoke the game's icon clear on the first lookup with a new fingerprint |
| MaxCacheMegabytes | 1024 | Limit estimated resident compressed mip data in MiB |

ObserveOnly uses testpattern bindings for diagnostics. It skips DDS uploads,
material and property changes, state writes and cache clearing. Previously cached
icons can still be visible. Passthrough uploads the original compressed payloads.
Custom accepts the same two v1 manifest modes. DDS paths are relative to the
selected manifest. A missing or malformed package disables replacement.
The standalone reader also supports BC7, which the v1 manifest excludes.

## SPT 5.0.0 interop contract

The declarations below were checked against the installed generated assemblies.
The signatures describe patch targets. A live launch is needed to verify native
detours and execution order. `Task` and `CancellationToken` are the IL2CPP
types. `Item` is `EFT.InventoryLogic.Item`, and `ECameraType` is from
`EFT.CameraControl`.

```csharp
// EFT.ObjectsFactory postfixes
GameObject CreateItem(Item, bool)
GameObject CreateItem(Item, ECameraType, IPlayer, bool)
GameObject CreateLootPrefab(Item, ECameraType, IPlayer)
GameObject CreateCleanLootPrefab(Item, ECameraType, IPlayer)
GameObject CreateItemUsablePrefab(Item, IPlayer)
Task<GameObject> CreateItemAsync(Item, ECameraType, IPlayer, bool, Diz.Jobs.YieldDelegate, CancellationToken)
Task<GameObject> CreateCleanLootPrefabAsync(Item, IPlayer)
Task<GameObject> CreateItemUsablePrefabAsync(Item, IPlayer)

// EFT.AssetsManager.AssetPoolObject prefixes
void OnGetFromPool()
void ReturnToPool()
static void ReturnToPool(GameObject, bool)
static void ReturnToPool(AssetPoolObject, bool)
static void ReturnToPool(AssetPoolObject)

// ItemIconCreator prefixes, with IconBase = IconCreatorBase<Item, ItemIcon>
ItemIcon GetItemIcon(Item, in IntVec2, bool)
Task<IconBase.RenderModelResult> RenderModel(Item, IconBase.SpriteFactory)
Task<bool> RequestMipZero(GameObject)

// IconCreatorBase<Item, ItemIcon> prefix
Sprite CaptureSpriteOfModel(GameObject, in IntVec2, PreviewPivot)
```

The inspected `PopOrCreate(ResourceKey, PoolsCategory)` and two static
`InstantiateWithoutPool(IEasyAssets, ResourceKey[, ResourceTypeInfo])` overloads
lack item identity. They are deliberately left unpatched. Only the item factory
can supply `Item.StringTemplateId`. General CreateItem calls require a unique
full-context match across both roles.

RenderModel has no GameObject at entry. Factory postfixes attach the item context
as soon as the model is available. The main-thread update and the two pre-capture
hooks process completed tasks without waiting. Hooks skip off-main-thread calls.
A cache check uses `static string ItemIconCache.Path` and
`static void ItemIconCache.ClearIconCache()`. The plugin writes `.state.json`
in its folder after a successful clear. A missing state counts as first use.

Texture upload uses `Texture2D(int, int, TextureFormat, int, bool)`,
`LoadRawTextureData(IntPtr, int)` with a pinned compressed mip chain, and
`Apply(false, true)`. Both property block levels are read. A renderer-wide
block triggers a per-slot material clone. A competing texture override is skipped.
The localized manifest can bind `_MainTex`, `_SpecMap` and `_BumpMap` to one
slot. They share a single block or clone, each holding one texture reference.
On release the plugin checks ownership and rereads the current slot block.
Unity exposes no single-property removal here, so restoring the source texture
can leave explicit original texture values in the block.

## In-game checks

1. Check BepInEx logs for the enabled mode, fingerprint and any patch or metadata errors.
   ObserveOnly should report the five sample templates without uploading textures.
2. Compare Passthrough with unmodified loot, hands and inventory views. Check
   TarCola and RatCola independently, including their shared normal and specular maps.
3. In TestPattern, inspect all three Sprats textures, SJ6, Analgin and both cans.
   Check LOD changes, pooled reuse, fresh icons, and any other mods using property blocks.
4. Restart with unchanged content and check that there is no second cache clear.
   Change modes and confirm one clear on the next lookup. Check that a changed
   manifest hash or deliberately corrupted DDS in a test copy fails safely.
