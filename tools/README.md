# Phase 0 texture tools

Run from the repository root with Python 3.13, UnityPy 1.25.0, texture2ddecoder 1.0.6,
etcpak 0.9.15, Pillow 12.2, NumPy 2.4, opencv-python-headless 4.13 and pytest 9.
The default input is `D:\SPT`. Both CLIs accept an alternate installation via `--root`.
The Phase 0 command uses Windows Malgun Gothic Bold. Supply another Korean font via `--font`.

```powershell
python -m tools.inventory --template 5c0e531d86f7747fa23f4d42 --out sj6
python -m tools.inventory --category 5448e8d64bdc2dce718b4568 --out drinks
python -m tools.compression.phase0
python -m pytest tests/test_phase0.py -q
```

Inventory selectors are repeatable and combined. Without selectors the inventory
uses all five samples. The category selector includes descendant items.
`sharedByTemplates` covers the selected set only. The scanner resolves exact
GameObject references from the prefab root, including the usable container's
`_weaponObject` and `_weaponObjectSimple`. It fails on ambiguous prefab roots.
UnityPy's blob reader is temporarily replaced while loading bundles. Avoid
concurrent third-party UnityPy reads in the same process during this step.

## Runtime contract

The Phase 0 command builds `workspace/phase0/inventory.json`, two manifests and
their corresponding directories. Select **one** manifest per run. The schema is
[`runtime.schema.json`](../schemas/runtime.schema.json).

- `file` is relative to the manifest directory. Use only the DDS files listed.
- Match bindings using template ID, prefab role, renderer path, zero-based
  material slot, material, shader and property. Paths start at the actual
  model root, which may be a generated prefab linked from a container.
- `cab` and `pathId` identify the serialized source. Path IDs are signed
  64-bit decimal strings to preserve precision across JSON implementations.
- Phase 0 DDS files use 128-byte DXT1/DXT5 headers. Verify dimensions,
  FourCC, mip count and payload length. Both hashes use SHA-256 on the
  compressed mip chain **excluding** the header. `originalSha256` identifies
  the Unity source bytes. `payloadSha256` identifies the selected output.
- Keep Unity row order. Supply the payload to a matching Texture2D using
  the listed mip count and `linear = !sRGB`. Upload with mip regeneration
  disabled. DDS viewers may show the raw image upside down.
- RGB, alpha and mask PNGs use upright image coordinates. The patcher flips
  RGB and mask together. Every 4×4 block with mask coverage can change RGB.
  BC3 alpha stays byte-identical even inside those blocks. BC1 editing is
  designed for opaque diffuse maps.

Integration tests use the saved offline inventories, DDS files and Malgun Gothic Bold.
They generate new files under pytest's temporary directory. For synthetic
tests only, run `python -m pytest tests/test_units.py`.

## Phase 1

Install jsonschema 4 and fonttools 4 in the Python environment or with
`pip install --target work/.phase1-deps jsonschema fonttools`. The tools and
pytest automatically try this local directory after installed packages.
Run from the repository root.

```powershell
python -m tools.phase1
python -m tools.audit_fonts
python -m pytest tests/test_phase1.py -q
```

The extraction command accepts `--root` and reads the eight IDs and packaging
targets from [the Phase 1 preset](../localization/presets/phase1.json).
Preset names preserve source whitespace. The inventory reads live locales.
Shared-map warnings cover these eight templates only.

After extraction, `workspace/phase1/originals/` contains ten packaging maps and two
inspection-only diffuse maps with upright previews. RatCola's borrowed Ice
Green cup and tab use only the metal region (UV0 V 0.103–0.401 and 0.204–0.341
with unit scale and zero offset on the audited build). The Sprats fish piece
has no label. Neither enters the schema-validated passthrough manifest.
The runtime reads byte-identical copies in `passthrough/`.
The font audit checks both U+AC00 and U+D55C per face, including collection
indices. Categories are estimates based on family names and font metadata.

### Phase 1 localization from saved originals

Run these commands at the repository root with the dependencies above. The
two commands use the saved Phase 1 manifest, original DDS and RGB files, and
font audit. On the first complete build, missing secondary DDS files are
read from the local SPT bundles and verified against `inventory.json`.
Subsequent builds and QA work offline.

```powershell
python tools/compositing/crop_manager.py
python tools/phase1_build.py
```

The [glossary](../localization/glossary/phase1_glossary.json) separates UI
names from packaging copy. The [region specs](../localization/specs/phase1_specs.json)
use original PNG coordinates, exclusive right and bottom edges and clockwise
positive rotations. The exported `workspace/phase1/crops_in/crops_manifest.json`
also gives the rotated, scaled `upright_edit_boxes` and a prompt per PNG.
Maintain framing and keep the replacement glyphs within those bounds.
Use the same filename in `workspace/phase1/crops_out/` for an approved opaque
PNG. Export leaves approvals alone.

The default build leaves missing Track A regions unchanged and always uses
the typeset SJ6. Add `--compare-sj6` to use an approved SJ6 instead. To require
all 12 standard Track A inputs before rebuilding, run
`python tools/phase1_build.py --require-complete`. Review the pending list,
actual fonts and per-mip counts in `verification.localized.json`. The
`localized/` directory contains decoded RGB, original-left comparisons,
binary change masks and the DDS files. Only the DDS files and
`manifest.localized.json` are runtime inputs. Set the plugin's General Mode
to `Localized` for that manifest.

The compositor feathers inward and protects whole base-level blocks around
keep rectangles. Raw RGB is unchanged beyond the masks. Compression can
affect adjacent pixels in the same 4×4 block. The builder verifies protected
pixels after decoding, unchanged blocks at every mip and every diffuse BC3
alpha block. The Sprats lid, curved lettering and both bands use individual
feature mappings from LOD1 onto the two smaller atlases.

Complete builds add six BC1 gloss chains and the linear Alyonka DXT5nm
chain. The latter stores X in alpha and Y in green, with red fixed at 255
and blue following green. Only the four interior faces receive new normals.
The seven `pbr_qa/*_compare.png` files show the original on the left and
the decoded replacement on the right, with normals displayed in tangent space.
Per-region gloss deltas and per-face normal measurements are in the QA report.

### Complete build and local staging

After exporting the crops, put the 12 approved JPEGs in
`workspace/phase1/crops_raw/` with the corresponding crop IDs. The aligner
replaces their `crops_out/` PNGs. Its control points are calibrated for this
batch. Inspect registration again when replacing a JPEG.

```powershell
python tools/compositing/align_crops.py
python tools/phase1_build.py --require-complete
python tools/verification/qa_gate.py
python tools/packaging/stage_phase1.py
python -m pytest -q
```

The alignment report records exclusive crop bounds, scales, inverse control
points, source hashes and normalized correlations on fixed landmarks. Scores
are measured before repairing clipped repeats. The gate requires a mean of at
least 0.85 per crop and 0.70 per anchor. The foil fit must converge to less
than 0.45 editing pixels per landmark. The gate replays registration and
composition, validates the manifest against the original bindings and checks
all DDS bytes, masks and previews. Inspect `qa_report.json`,
`qa_contact_sheet.png` and `qa_mips/*_mips.png` under `workspace/phase1/`.
The strips show the stored mip levels 0 through 3 at native size. Check
legibility and text visually. Correlation measures registration, not spelling.

Staging reruns the gate, then copies the Release DLL, manifest and 17 DDS
files to `dist/phase1/BepInEx/plugins/GoLani.ItemTextureKoreanChange/`.
Rerun staging after rebuilding the DLL. New builds default to Localized.
For an earlier DLL or an existing configuration, set the following in
`BepInEx/config/com.golani.itemtexturekoreanchange.cfg` before launching.

```ini
[General]
Mode = Localized
```

The Python suite replays saved Phase 0 and Phase 1 inventories and
hash-checked DDS payloads by default. Set `GOLANI_OFFLINE=0` to opt into
live inventory scans. Simulated approvals stay in pytest's temporary directory.

Run the localization build before the .NET tests. Building the full plugin
also requires the BepInEx core and game interop assemblies under a reference
root supplied through the MSBuild property `SptRoot`.
