"""Build the paired Phase 0 DDS sets and their runtime manifests."""

import argparse
from hashlib import sha256
from pathlib import Path
from typing import Iterator

from tools.extraction import Layout
from tools.inventory import DEFAULT_ROOT, SAMPLES, Inventory, scan
from tools.inventory.catalog import Record
from tools.output import output_dir, write_json
from . import patch_rgb
from .pattern import MALGUN, marker

# Select packaging only, not every _MainTex in an animation (FX, fish, can parts).
TARGETS = {
    "TarCola": ("item_tarcola_LOD0_diff",),
    "RatCola": ("item_ratcola_LOD0_diff",),
    "Sprats": ("item_food_sprats_D", "item_food_sprats_LOD0_diff", "item_food_sprats_LOD1_diff"),
    "Analgin": ("item_analgin_LOD0_diff",),
    "SJ6": ("stimulator_SJ6",),
}


def targets(inventory: Inventory) -> Iterator[tuple[str, Record, list[Record]]]:
    report = inventory.report
    for item, names in TARGETS.items():
        for name in names:
            hits = [b for b in report["bindings"] if b["templateId"] == SAMPLES[item]
                    and b["property"] == "_MainTex" and report["textures"][b["texture"]]["name"] == name]
            keys = {b["texture"] for b in hits}
            if len(keys) != 1:
                raise ValueError(f"Expected one {item} _MainTex named {name}, found {len(keys)}")
            key = keys.pop()
            if any(b["texture"] == key and b["property"] != "_MainTex" for b in report["bindings"]):
                raise ValueError(f"{name} is also bound as a non-diffuse texture")
            yield key, report["textures"][key], hits


def build(inventory: Inventory, out: Path, font: Path = MALGUN) -> None:
    manifests: dict[str, Record] = {}
    for mode in ("passthrough", "testpattern"):
        (out / mode).mkdir(parents=True, exist_ok=True)
        manifests[mode] = {"version": 1, "mode": mode, "textures": []}
    write_json(out / "inventory.json", inventory.report)
    for key, tex, hits in targets(inventory):
        layout = Layout.from_texture(tex)
        original = inventory.payloads[key]
        name = tex["name"]
        image, mask = marker(layout.preview(original), name, font)
        patched = patch_rgb(layout, original, image, mask)
        if patched == original:
            raise ValueError(f"No blocks changed for {name}")
        mask.save(out / "testpattern" / f"{name}.mask.png")
        bindings = [{field: b[field] for field in ("templateId", "role", "rendererPath",
                                                   "materialSlot", "materialName", "shader", "property")}
                    for b in hits]
        for mode, data in (("passthrough", original), ("testpattern", patched)):
            relative = f"{mode}/{name}.dds"
            layout.extract(data, out / relative)
            manifests[mode]["textures"].append({
                **{field: tex[field] for field in ("name", "cab", "pathId", "width", "height",
                                                   "format", "mipCount", "sRGB")},
                "file": relative, "originalSha256": tex["sha256"],
                "payloadSha256": sha256(data).hexdigest(), "bindings": bindings,
            })
        print(f"{name} {layout.width}x{layout.height} {layout.format}, "
              f"{layout.mip_count} mips, {len(hits)} bindings")
    for mode, manifest in manifests.items():
        write_json(out / f"manifest.{mode}.json", manifest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--font", type=Path, default=MALGUN)
    args = parser.parse_args()
    build(scan(SAMPLES.values(), root=args.root), output_dir("phase0"), args.font)


if __name__ == "__main__":
    main()
