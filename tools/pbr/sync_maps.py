"""Inventory-locked Phase 1 PBR extraction, synthesis and decoded previews."""
import sys
from hashlib import sha256
from pathlib import Path

from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.inventory.catalog import read_json
from tools.output import output_dir
from tools.pbr.gloss import localize_gloss
from tools.pbr.normals import FACES, emboss, encode_normals, rms, tangent, vectors
from tools.phase1 import BINDING, FIELDS, IDS

NORMAL = "item_alyonka_LOD0_nrm"
MAPS = {
    "item_alyonka_LOD0_gloss": "item_alyonka_LOD0_diff",
    "item_milk_LOD0_gloss": "item_milk_LOD0_diff",
    "item_analgin_LOD0_gloss": "item_analgin_LOD0_diff",
    "item_food_sprats_G": "item_food_sprats_D",
    "item_food_sprats_LOD0_gloss": "item_food_sprats_LOD0_diff",
    "item_food_sprats_LOD1_gloss": "item_food_sprats_LOD1_diff",
    NORMAL: "item_alyonka_LOD0_diff",
}


def entries(folder):
    inventory = read_json(folder / "inventory.json")
    primary = {t["name"]: t for t in read_json(folder / "manifest.passthrough.json")["textures"]}
    for name, diffuse in MAPS.items():
        (key, tex), = [(k, t) for k, t in inventory["textures"].items() if t["name"] == name]
        prop = "_BumpMap" if name == NORMAL else "_SpecMap"
        hits = [{f: b[f] for f in BINDING} for b in inventory["bindings"] if b["texture"] == key]
        base = primary[diffuse]
        if (len(tex["sharedByTemplates"]) != 1 or key != f"{tex['cab']}:{tex['pathId']}"
                or hits != [dict(b, property=prop) for b in base["bindings"]]
                or any(tex[f] != base[f] for f in ("width", "height", "mipCount"))
                or tex["format"] != ("DXT5" if name == NORMAL else "DXT1")
                or (name == NORMAL and tex["sRGB"])):
            raise ValueError(f"Unexpected secondary map binding or layout: {name}")
        yield {**{f: tex[f] for f in FIELDS}, "file": f"localized/{name}.dds",
               "originalSha256": tex["sha256"], "bindings": hits}


def extract(folder):
    """Read Unity bundles only on first use. Never silently overwrite an altered original."""
    live = None
    for entry in entries(folder):
        layout = Layout.from_texture(entry)
        path = folder / "originals" / (entry["name"]+".dds")
        if not path.exists():
            if live is None:
                from tools.inventory import scan
                live = scan(IDS.values())
            key = f"{entry['cab']}:{entry['pathId']}"
            raw = live.payloads[key]
            if (any(live.report["textures"][key][f] != entry[f] for f in FIELDS)
                    or sha256(raw).hexdigest() != entry["originalSha256"]):
                raise ValueError(f"Unity source changed: {key}")
            layout.extract(raw, path)
        disk = path.read_bytes()
        if layout.dds(disk[128:]) != disk or sha256(disk[128:]).hexdigest() != entry["originalSha256"]:
            raise ValueError(f"Unexpected PBR original: {path}")
        yield entry, disk[128:]


def synthesize(folder, entry, original, regions):
    layout = Layout.from_texture(entry)
    name = entry["name"]
    diffuse = MAPS[name]
    source = layout.preview(original)
    with Image.open(folder / "originals" / (diffuse+".rgb.png")) as base:
        if name == NORMAL:
            with Image.open(folder / "crops_out/alyonka_chocolate_emboss.png") as crop:
                xy, mask, metrics = emboss(source, base, crop)
            payload = encode_normals(layout, original, xy, mask)
            decoded = vectors(layout.preview(payload))
            for (x, y, r, b), face in zip(FACES, metrics, strict=True):
                error = rms(decoded[y:b, x:r, :2]-xy[y:b, x:r])
                if error > .025:
                    raise ValueError(f"Excess normal encoding error: {error}")
                face["decoded_xy_error"] = error
        else:
            path = folder / "localized" / diffuse
            with Image.open(path.with_suffix(".rgb.png")) as image, Image.open(path.with_suffix(".mask.png")) as coverage:
                canvas, mask, metrics = localize_gloss(source, base, image, coverage, diffuse, regions)
            payload = patch_rgb(layout, original, canvas, mask)
    if payload == original:
        raise ValueError(f"No effective PBR edit: {name}")
    return payload, mask, metrics


def sync_medical(entry, original, diffuse_size, prints):
    from tools.pbr.medical import synchronize

    prop, = {b["property"] for b in entry["bindings"]}
    if prop not in ("_SpecMap", "_BumpMap"):
        raise ValueError("Expected a secondary map")
    return synchronize(Layout.from_texture(entry), original, diffuse_size, prints, prop == "_BumpMap")


def comparison(name, before, after):
    pair = Image.new("RGB", (before.width*2, before.height))
    for x, image in ((0, before), (before.width, after)):
        pair.paste(tangent(image) if name == NORMAL else image.convert("RGB"), (x, 0))
    return pair


if __name__ == "__main__":
    from tools.phase1_build import build
    build(output_dir("phase1"), require_complete=True)
