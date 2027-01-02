"""Build audited ammo maps offline. Optionally import hash-locked bundle payloads first."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image

from tools.compositing.crop_manager import ROOT
from tools.compression import patch_alpha, patch_rgb
from tools.extraction import Layout
from tools.output import output_dir, write_json
from tools.pbr.normals import tangent
from tools.phase1 import BINDING, FIELDS
from tools.phase2.stim_renderer import faces
from tools.tier2.ammo_pbr import normal_map, selection, transfer
from tools.tier2.ammo_renderer import compose
from tools.verification.qa_gate import check_png, payload, read, require

SPEC = ROOT / "localization/specs/tier2_ammo.json"
PROPERTIES = {"_BumpMap": "normal", "_SpecMap": "spec"}


@dataclass
class Product:
    key: str
    entry: dict
    spec: dict
    layout: Layout
    raw: bytes
    data: bytes
    mask: Image.Image
    alpha: Image.Image | None
    metrics: list


def inputs(folder):
    audit = read(folder / "ammo_boxes_audit.json")
    inventory = read(folder / "tier2_inventory.json")
    doc = read(SPEC)
    specs = doc["textures"]
    require(doc["track"] == "B" and len(specs) == len(audit["diffuse"]) == 45 and
            set(specs) == {a["name"] for a in audit["diffuse"].values()}, "Ammo spec coverage")
    require(len(audit["templates"]) == 229 and
            {i for a in audit["diffuse"].values() for i in a["templates"]} == audit["templates"].keys(),
            "Ammo template coverage")
    return audit, inventory, specs


def cache(folder, windows):
    from tools.phase2.cache_stims import cache_objects
    audit, inventory, _ = inputs(folder)
    textures = inventory["textures"]
    keys = set(audit["diffuse"])
    keys.update(s for k in audit["diffuse"] for s in textures[k]["secondaryMaps"])
    cache_objects(folder, windows, textures, keys)


def source(folder, tex):
    layout = Layout.from_texture(tex)
    path = folder / "originals" / (tex["name"] + ".dds")
    return layout, payload(path, layout, tex["sha256"])


def preview(layout, data, prop):
    image = layout.preview(data)
    return tangent(image) if prop == "_BumpMap" else image.convert("RGB")


def render(folder):
    audit, inv, specs = inputs(folder)
    fonts = faces(folder.parent / "phase1")
    textures = inv["textures"]
    bindings = defaultdict(list)
    for b in inv["bindings"]:
        if b["templateId"] in audit["templates"]:
            bindings[b["texture"]].append({f: b[f] for f in BINDING})

    def entry(key, prop):
        tex = textures[key]
        name = tex["name"]
        require(tex["properties"] == [prop] and tex["sharing"] != "cross_product_shared" and
                {b["templateId"] for b in bindings[key]} == set(tex["sharedByTemplates"]) and
                all(b["property"] == prop for b in bindings[key]), f"Unsafe binding {name}")
        return {**{f: tex[f] for f in FIELDS}, "file": f"localized/{name}.dds",
                "originalSha256": tex["sha256"], "bindings": bindings[key]}

    for key, a in audit["diffuse"].items():
        tex = textures[key]
        name = a["name"]
        spec = specs[name]
        layout, raw = source(folder, tex)
        base = layout.preview(raw)
        check_png(folder / a["preview"], base.convert("RGB"))
        require(tex["sha256"] == a["sha256"] and tex["name"] == name and
                set(tex["sharedByTemplates"]) == set(a["templates"]), f"Audit mismatch {name}")
        if "no_text" in spec:
            continue
        guide = base
        if spec.get("hidden"):
            sibling, = [v for v in audit["diffuse"].values() if v["name"] == spec["guide"]]
            with Image.open(folder / sibling["preview"]) as im:
                guide = im.convert("RGB")
        canvas, mask, prints = compose(base, guide, spec, fonts, name)
        data = raw if spec.get("hidden") else patch_rgb(layout, raw, canvas, mask)
        alpha, alpha_mask, stats = transfer(base.getchannel("A"), prints, spec, "alpha")
        if alpha is not None:
            data = patch_alpha(layout, data, alpha, alpha_mask)
        yield Product(key, entry(key, "_MainTex"), spec, layout, raw, data, mask, alpha_mask, stats)
        expected = {p for p, c in PROPERTIES.items() if selection(spec, c)}
        for other in tex["secondaryMaps"]:
            secondary = textures[other]
            prop, = secondary["properties"]
            if prop not in expected:
                continue
            expected.remove(prop)
            alt, original = source(folder, secondary)
            require((alt.width, alt.height) == base.size, f"UV mismatch {name}")
            if prop == "_SpecMap":
                gloss, area, stats = transfer(alt.preview(original), prints, spec, "spec")
                output = patch_rgb(alt, original, gloss, area)
            else:
                output, area, stats = normal_map(alt, original, prints, spec)
            yield Product(other, entry(other, prop), spec, alt, original, output, area, None, stats)
        require(not expected, f"Missing maps {name}: {expected}")


def build(folder):
    (folder / "localized").mkdir(exist_ok=True)
    entries = []
    for row in render(folder):
        e = row.entry
        path = folder / e["file"]
        require(row.data != row.raw, f"No edits {path}")
        path.write_bytes(row.layout.dds(row.data))
        row.mask.save(path.with_suffix(".mask.png"))
        if row.alpha is not None:
            row.alpha.save(path.with_suffix(".alpha.mask.png"))
        preview(row.layout, row.data, e["bindings"][0]["property"]).save(path.with_suffix(".rgb.png"))
        entries.append(dict(e, payloadSha256=sha256(row.data).hexdigest()))
        print(e["name"], len(e["bindings"]))
    write_json(folder / "manifest.ammo.json", dict(version=1, mode="localized", textures=entries))
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, help="Offline StreamingAssets/Windows root")
    folder = output_dir("tier2")
    args = parser.parse_args()
    if args.windows:
        cache(folder, args.windows)
    build(folder)
