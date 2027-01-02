"""Build medical Track B chains from hash-locked originals, including PBR."""
import argparse
import sys
from hashlib import sha256
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT, TYPE
from tools.phase2 import surfaces
from tools.extraction import Layout
from tools.output import output_dir, write_json
from tools.pbr import sync_maps
from tools.pbr.normals import tangent
from tools.phase1 import BINDING, FIELDS
from tools.phase2.med_renderer import compose
from tools.phase2.stim_renderer import faces
from tools.verification.qa_gate import check_png, payload, read, require

SPEC = ROOT / "localization/specs/phase2_meds.json"
SYNC = {"both": {"_SpecMap", "_BumpMap"}, "gloss": {"_SpecMap"}, "normal": {"_BumpMap"},
        "shared": set(), "clear": set()}


def catalog(folder):
    spec = read(SPEC)
    inventory = read(folder / "tier1_inventory.json")
    tex = inventory["textures"]
    meds = {k: v for k, v in inventory["templates"].items() if v["category"] == "meds"}
    groups = {}
    for key in sorted({k for v in meds.values() for k in v["packaging"]}):
        name = tex[key]["name"]
        if name != "item_analgin_LOD0_diff":
            groups.setdefault(name, []).append(key)
    names = {s["source_texture"] for s in spec["textures"]}
    require(spec["track"] == TYPE and len(names) == len(spec["textures"]) == 18
            and len(spec["no_text"]) == 5 and len(groups) == 23
            and set(groups) == names | set(spec["no_text"]), "Incomplete medical inventory")
    return inventory, groups, spec


def entry(inventory, keys, prop):
    textures = inventory["textures"]
    first = textures[keys[0]]
    for key in keys:
        t = textures[key]
        require(key == f"{t['cab']}:{t['pathId']}" and t["properties"] == [prop]
                and t["name"] == first["name"] and t["sha256"] == first["sha256"]
                and Layout.from_texture(first) == Layout.from_texture(t)
                and t.get("secondaryMaps") == first.get("secondaryMaps"), f"Source drift: {key}")
    hits = [b for b in inventory["bindings"] if b["texture"] in keys]
    require({b["texture"] for b in hits} == set(keys) and {b["property"] for b in hits} == {prop},
            "Missing medical binding")
    bindings = [{k: b[k] for k in BINDING} for b in hits]
    return {**{k: first[k] for k in FIELDS}, "bindings": bindings,
            "originalSha256": first["sha256"], "file": f"localized/{first['name']}.dds"}


def batch(folder):
    inventory, groups, spec = catalog(folder)
    tex = inventory["textures"]
    for s in spec["textures"]:
        keys = groups[s["source_texture"]]
        diffuse = entry(inventory, keys, "_MainTex")
        maps = {}
        for key in tex[keys[0]]["secondaryMaps"]:
            t = tex[key]
            prop, = t["properties"]
            shared = len(t["sharedByTemplates"]) > 1
            require(shared == (s["secondary"] == "shared") and
                    t["sharing"] == ("shared" if shared else "item_unique"), f"Sharing drift: {key}")
            sync = prop in SYNC[s["secondary"]]
            if sync:
                materials = {b["material"] for b in inventory["bindings"] if b["texture"] == key}
                primaries = {b["texture"] for b in inventory["bindings"]
                             if b["material"] in materials and b["property"] == "_MainTex"}
                require(not shared and primaries == set(keys), f"Unsafe PBR sharing: {key}")
            maps[prop] = (key, entry(inventory, [key], prop), sync)
        require(set(maps) == SYNC["both"], "Incomplete secondary audit")
        yield keys, s, diffuse, maps


def original(folder, item):
    layout = Layout.from_texture(item)
    path = folder / "originals" / (item["name"]+".dds")
    return layout, payload(path, layout, item["originalSha256"])


def preview(layout, data, prop):
    image = layout.preview(data)
    return tangent(image) if prop == "_BumpMap" else image.convert("RGB")


def render(folder):
    fonts = faces(folder.parent / "phase1")
    for _, s, item, maps in batch(folder):
        layout, raw = original(folder, item)
        base = preview(layout, raw, "_MainTex")
        check_png(folder / "originals" / (item["name"]+".rgb.png"), base)
        canvas, mask, prints = compose(base, s["panels"], fonts)
        data, mask, _ = surfaces.diffuse(layout, raw, s, canvas, mask, prints)
        yield item, s, layout, raw, data, mask, 1
        for prop, (_, secondary, sync) in sorted(maps.items()):
            layout, raw = original(folder, secondary)
            if sync:
                data, mask = sync_maps.sync_medical(secondary, raw, base.size, prints)
                yield secondary, s, layout, raw, data, mask, layout.width/base.width


def audit(folder):
    inventory, groups, spec = catalog(folder)
    for name in spec["no_text"]:
        item = entry(inventory, groups[name], "_MainTex")
        layout, raw = original(folder, item)
        check_png(folder / "originals" / (name+".rgb.png"), preview(layout, raw, "_MainTex"))
    return [{"source": s["source_texture"], "keys": keys,
             "secondary": [{"name": m["name"], "property": prop, "key": key,
                            "originalSha256": m["originalSha256"],
                            "action": "sync" if sync else "shared" if s["secondary"] == "shared" else "text_free"}
                           for prop, (key, m, sync) in maps.items()]}
            for keys, s, _, maps in batch(folder)]


def build(folder):
    (folder / "localized").mkdir(exist_ok=True)
    write_json(folder / "meds_audit.json", audit(folder))
    entries = []
    for item, _, layout, raw, data, mask, _ in render(folder):
        require(data != raw, f"Empty edit: {item['name']}")
        path = folder / item["file"]
        path.write_bytes(layout.dds(data))
        mask.save(path.with_suffix(".mask.png"))
        preview(layout, data, item["bindings"][0]["property"]).save(path.with_suffix(".rgb.png"))
        entries.append(dict(item, payloadSha256=sha256(data).hexdigest()))
        print(item["name"], len(item["bindings"]), "bindings")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-from", type=Path, help="Optional offline StreamingAssets/Windows tree")
    args = parser.parse_args()
    folder = output_dir("phase2")
    if args.cache_from:
        from tools.phase2.cache_stims import cache_objects
        inventory, groups, _ = catalog(folder)
        textures = inventory["textures"]
        keys = {k for group in groups.values() for k in group}
        keys.update({m for k in keys for m in textures[k]["secondaryMaps"]})
        cache_objects(folder, args.cache_from, textures, keys)
    build(folder)
