"""Build the 19 Track B injector diffuse chains from inventory-locked originals."""
import re
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image

from tools.compositing.crop_manager import ROOT, TYPE
from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.output import output_dir
from tools.phase1 import BINDING, FIELDS
from tools.phase2.stim_renderer import compose, faces
from tools.verification.qa_gate import check_png, payload, read, require

RESERVED = {"item_stimulator_obdolbos_d", "stimulator_obdolbos2_d"}
MAPS = {"_SpecMap": "item_morphine_LOD0_gloss", "_BumpMap": "item_morphine_LOD0_nrm"}


def batch(folder):
    inventory = read(folder / "tier1_inventory.json")
    audit = {a["name"]: a for a in read(folder / "stims_audit.json")["labels"]}
    regions = defaultdict(list)
    for spec in read(ROOT / "localization/specs/phase2_stims.json")["regions"]:
        require(spec["track"] == TYPE, "Expected only Track B regions")
        regions[spec["source_texture"]].append(spec)
    require(len(regions) == 19 and set(audit) == set(regions) | RESERVED | {"stimulator_SJ6"},
            "Incomplete or unexpected injector set")
    ids = {audit[n]["templateId"] for n in regions}
    borrowed = {audit[n]["templateId"] for n in RESERVED}
    require(len(ids) == 19, "Duplicate injector template")
    textures = inventory["textures"]
    maps = {}
    for prop, name in MAPS.items():
        key, = [k for k, t in textures.items() if t["name"] == name]
        maps[prop] = key
        require(textures[key]["properties"] == [prop] and ids <= set(textures[key]["sharedByTemplates"]),
                f"Unexpected secondary binding: {name}")
    for template in ids:
        require(inventory["templates"][template]["secondaryMaps"] ==
                {prop: [key] for prop, key in maps.items()}, f"Unexpected extra map: {template}")
    for name, specs in regions.items():
        a = audit[name]
        first = specs[0]
        require(first["box"] == a["cropBox"] and first["rotate_to_upright_deg"] == -a["uprightCCW"],
                f"Audit orientation mismatch: {name}")
        keys = a["textures"]
        tex = textures[keys[0]]
        require(name == tex["name"] and Layout.from_texture(tex) == Layout(1024, 1024, "DXT5", 11, True),
                f"Unexpected layout: {name}")
        # 2A2's container and loot bundles have distinct CABs but one identical payload.
        for key in keys:
            other = textures[key]
            require(key == f"{other['cab']}:{other['pathId']}" and other["properties"] == ["_MainTex"]
                    and set(other["secondaryMaps"]) == set(maps.values())
                    and all(tex[f] == other[f] for f in ("name", "sha256"))
                    and Layout.from_texture(tex) == Layout.from_texture(other), f"Map drift: {name}")
        bindings = []
        for b in inventory["bindings"]:
            if b["texture"] in keys and (b["templateId"] in ids or
                    (name == "stimulator_SJ1" and b["templateId"] in borrowed and b["role"] == "UsePrefab")):
                require(b["property"] == "_MainTex", f"Wrong property: {name}")
                bindings.append({f: b[f] for f in BINDING})
        require(any(b["role"] == "Prefab" and b["templateId"] == a["templateId"] for b in bindings),
                f"Missing loot binding: {name}")
        stem = re.sub("[^A-Za-z0-9_-]+", "_", name)
        entry = {**{f: tex[f] for f in FIELDS}, "file": f"localized/{stem}.dds",
                 "originalSha256": tex["sha256"], "bindings": bindings}
        yield entry, specs, a


def original(folder, entry, specs, audit):
    layout = Layout.from_texture(entry)
    path = folder / "originals" / (entry["name"] + ".dds")
    raw = payload(path, layout, entry["originalSha256"])
    base = layout.preview(raw).convert("RGB")
    check_png(path.with_suffix(".rgb.png"), base)
    crop = base.crop(specs[0]["box"])
    zoom = crop.resize((crop.width*2, crop.height*2), Image.Resampling.LANCZOS)
    for field, angle in (("crop", -90), ("upright", audit["uprightCCW"])):
        check_png(folder / audit[field], zoom.rotate(angle, expand=True))
    return layout, raw, base


def build(folder):
    fonts = faces(folder.parent / "phase1")
    (folder / "localized").mkdir(exist_ok=True)
    entries = []
    for entry, specs, audit in batch(folder):
        layout, raw, base = original(folder, entry, specs, audit)
        canvas, mask = compose(base, specs, fonts)
        data = patch_rgb(layout, raw, canvas, mask)
        path = folder / entry["file"]
        path.write_bytes(layout.dds(data))
        mask.save(path.with_suffix(".mask.png"))
        layout.preview(data).convert("RGB").save(path.with_suffix(".rgb.png"))
        entry["payloadSha256"] = sha256(data).hexdigest()
        entries.append(entry)
        print(entry["name"], len(entry["bindings"]), "bindings")
    return entries


if __name__ == "__main__":
    build(output_dir("phase2"))
