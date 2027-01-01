# Tier 1 discovery

Run `python -m tools.phase2.inventory_tier1` from the repository root with the existing UnityPy, Pillow, NumPy and Phase 1 dependencies. The default source is `D:\SPT`. An alternate installation can be passed with `--root`. The live integration test checks the default installation against this sprint's baseline.

The inventory indexes extensionless UnityFS headers across Windows and loads the transitive Windows.json dependencies of the selected prefabs. Sharing counts are scoped to Tier 1. The CAB and path ID identify a Unity object. Previews merge objects with identical payloads, dimensions, format and color space. A tile uses the loot prefab's short name when available. The full bindings include borrowed materials in use animations.

## Reading the audit

The UV candidates group equal dimensions and secondary map identities. They are triage hints without mesh UV verification. The injector audit compares the SJ6 rectangle in top-left RGB coordinates with exclusive right and bottom edges. A match requires the same dimensions and maps, at least 60% light pixels and 70% perimeter agreement within 12 mean RGB levels. The printed variant also requires 80% agreement over the whole rectangle. These are image similarity tests. Check the sheet before transferring artwork.

The main label directory contains 2× crops rotated −90° CCW. The upright subdirectory and reading sheet apply individual rotations because the source artwork has mixed orientations. Crop boxes for alternate designs include the surrounding material to avoid clipping text.

## Updating state

Use the state module in a transaction from the project root. For example, to queue the extracted Adrenaline item on track B, using the installed template ID from the inventory:

```python
from contextlib import closing
from tools.output import WORKSPACE
from tools.phase2.state_db import connect, transition

with closing(connect(WORKSPACE / "phase2/tier1_state.sqlite")) as db, db:
    key, = db.execute("SELECT id FROM items WHERE name='item_meds_stim_adrenaline'").fetchone()
    transition(db, "item", key, "ready_track_b")
```

Texture transitions take the kind "texture" and the complete CAB-scoped key. The database is authoritative for manual progress. Rerunning discovery refreshes the JSON snapshot and current item-texture links while retaining historical state rows. Extraction means the RGB preview was written. Unextracted maps and excluded objects remain discovered. Phase 1 flags come from the preset and apply only to its eight items and ten targeted diffuse maps.

## Batch 1 production

Use the existing Tier 1 snapshot and the complete Phase 1 workspace, including
the original DDS files, approved crops and font audit. If only RGB previews
are available for the injectors, run `python -m tools.phase2.cache_stims <windows>`
once with an explicit path to a matching offline StreamingAssets/Windows tree.
The importer verifies CAB, path ID and chain hash for every source, including
both copies of 2A2 and the two inspection-only Morphine maps.

From the repository root, the following commands work from the cache.

```powershell
python -m tools.phase2.build_all
python -m tools.phase2.qa_phase2
python -m pytest -q
dotnet test tests/GoLani.TextureCore.Tests/GoLani.TextureCore.Tests.csproj -c Release
python -m tools.packaging.stage_phase2
```

Inspect `workspace/phase2/qa_stims_compare_1.png` and
`qa_stims_compare_2.png` at full size. Each pair shows the original and
the decoded replacement at 4×. The extra panel below Propital is its body
inscription. Run `python -m tools.phase2.build_all --record-qa` to rebuild,
repeat the gate and record the reviewed batch in one SQLite transaction.
The two Obdolbos entries stay queued for Track A. The inventory test
replays the snapshot by default. Live scans require `GOLANI_OFFLINE=0`.

The [print specifications](../../localization/specs/phase2_stims.json)
store source-space edit and keep rectangles. Text and rule coordinates
are upright, with exclusive right and bottom bounds. The renderer uses
the audited Phase 1 faces plus HYHeadLine and Pyunji for display and pen
lettering. Unchanged titles, units, logos and lot data stay in the source.
The manifest keeps Unity texture names and all matching animation bindings
within the selected templates. Only the 2A2 runtime filename needs punctuation
normalized for the runtime path grammar.

The merged gate replays the Phase 1 checks and requires byte-identical
copies of its 17 DDS files. It reconstructs injector masks and compressed
chains, checks each mip, and compares protected pixels at native resolution.
The report counts BC3 alpha for diffuse maps. The Phase 1 DXT5nm normal
uses alpha as an editable tangent channel and has separate checks.
Staging repeats the gate and verifies all copied files under `dist/phase2`.

## Batch 2 medical packaging

Use `python -m tools.phase2.build_meds --cache-from <windows>` once if the
medical cache is missing. Supply a matching offline StreamingAssets/Windows
directory. The importer checks every CAB, path ID and payload hash. Subsequent
builds, tests and staging use the local cache. The same unified commands above
now cover 45 template IDs and 67 DDS files. The two Sanitar templates reuse
the CMS and IFAK packaging. Both CAT views and both splint layouts have
independent print geometry. The two identical TigzResq loot objects share one
DDS with both bindings.

In [phase2_meds.json](../../localization/specs/phase2_meds.json), each
`box` is in native atlas coordinates. Rotate the crop counterclockwise by
`ccw` before applying its half-open repair, print and protection rectangles.
Print records hold text, four bounds and optional ink and face. Arcs store
text, center, radius, glyph size, angular span in degrees and ink. The
renderer uses 4× glyph masks and returns coverage for PBR synthesis.
`normalOnly` handles the tablet names engraved outside the bottle labels.
The two tablet normals have identical original data in separate Unity objects
and receive different names. The original numeric stamp stays protected.

`workspace/phase2/meds_audit.json` records all 36 secondary decisions.
The gate checks every source chain, including excluded maps, then replays
the 18 diffuse, eight gloss and five normal replacements. The inventory
classifies AI-2, CMS and IFAK secondary maps as shared. Their original
lettering can remain visible in reflections or relief. The shared medical
bandage and loot splint maps are also excluded.

Review `qa_meds_compare_1.png`, `qa_meds_compare_2.png`,
`qa_meds_pbr_compare.png` and `qa_trimadol_fix.png` under
`workspace/phase2`. The normal previews show reconstructed tangent vectors.
Run `python -m tools.phase2.build_all --record-qa` after review to update
SQLite. The five text-free diffuse maps cover four templates. Run
`python -m tools.packaging.stage_phase2` to verify and stage the plugin DLL,
manifest and all 67 DDS files.
