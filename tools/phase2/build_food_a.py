"""Hash-locked Track B food and drink batch, including selected PBR chains."""
import argparse
import sys
from hashlib import sha256
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT, TYPE
from tools.phase2 import surfaces
from tools.output import output_dir, write_json
from tools.pbr.food import synchronize
from tools.phase2.build_meds import entry, original, preview, SYNC
from tools.phase2.food_renderer import compose
from tools.phase2.stim_renderer import faces
from tools.verification.qa_gate import check_png, read, require

SPEC = ROOT / "localization/specs/phase2_food_a.json"
ICE = "575062b524597720a31c09a1"
RAT = "60b0f93284c20f0feb453da7"


def catalog(folder):
    spec = read(SPEC)
    inventory = read(folder / "tier1_inventory.json")
    groups = {}
    for key, item in inventory["templates"].items():
        if item["category"] == "food_drinks":
            for k in item["packaging"]:
                groups.setdefault(inventory["textures"][k]["name"], set()).add(k)
    selected = {s["source_texture"] for s in spec["textures"]}
    require(spec["track"] == TYPE and len(selected) == len(spec["textures"]) == 27
            and len({s["templateId"] for s in spec["textures"]}) == 25
            and len(set(spec["no_text"])) == 4 and selected.isdisjoint(spec["no_text"])
            and selected | set(spec["no_text"]) <= groups.keys(), "Incomplete food inventory")
    return inventory, {k: sorted(v) for k, v in groups.items()}, spec


def batch(folder):
    inventory, groups, spec = catalog(folder)
    tex = inventory["textures"]
    for s in spec["textures"]:
        name, owner = s["source_texture"], s["templateId"]
        keys = groups[name]
        diffuse = entry(inventory, keys, "_MainTex")
        ice = name == "item_icegeen_LOD0_diff"
        owners = {ICE, RAT} if ice else {owner}
        require((not ice or owner == ICE) and all(set(tex[k]["sharedByTemplates"]) == owners
                for k in keys), f"Unexpected owners: {name}")
        diffuse["bindings"] = [b for b in diffuse["bindings"] if b["templateId"] == owner]
        require(diffuse["bindings"] and (ice == (s["secondary"] == "shared")), "Unsafe atlas")
        maps = {}
        for key in tex[keys[0]]["secondaryMaps"]:
            t = tex[key]
            prop, = t["properties"]
            sync = prop in SYNC[s["secondary"]]
            require(set(t["sharedByTemplates"]) == owners and
                    t["sharing"] == ("shared" if ice else "item_unique"), f"Sharing drift: {key}")
            if sync:
                materials = {b["material"] for b in inventory["bindings"] if b["texture"] == key}
                primaries = {b["texture"] for b in inventory["bindings"]
                             if b["material"] in materials and b["property"] == "_MainTex"}
                require(not ice and primaries == set(keys), f"Unsafe PBR edit: {name}")
            field = "gloss" if prop == "_SpecMap" else "depth"
            require(sync == any(field in z for z in s["zones"]), f"Incomplete PBR plan: {name}")
            require(prop not in maps, f"Duplicate PBR slot: {name}")
            maps[prop] = (key, entry(inventory, [key], prop), sync)
        require(set(maps) == SYNC["both"], f"Missing PBR slot: {name}")
        yield keys, s, diffuse, maps


def auxiliary(folder):
    inventory, _, spec = catalog(folder)
    owners = {s["templateId"] for s in spec["textures"]}
    linked = {k for owner in owners for maps in inventory["templates"][owner]["secondaryMaps"].values()
              for k in maps}
    packaging = {k for _, _, _, maps in batch(folder) for k, _, _ in maps.values()}
    require(len(linked) == 74 and len(packaging) == 54 and packaging <= linked,
            "Food material inventory drift")
    return sorted(linked - packaging)


def audit(folder):
    inventory, groups, spec = catalog(folder)
    for name in spec["no_text"]:
        layout, raw = original(folder, entry(inventory, groups[name], "_MainTex"))
        check_png(folder / "originals" / (name+".rgb.png"), preview(layout, raw, "_MainTex"))
    rows = []
    for keys, s, item, maps in batch(folder):
        decisions = []
        for prop, (key, t, sync) in maps.items():
            decisions.append(dict(key=key, property=prop, name=t["name"], originalSha256=t["originalSha256"],
                                  action="sync" if sync else "shared" if s["secondary"] == "shared"
                                  else "text_free"))
        rows.append(dict(source=item["name"], templateId=s["templateId"], keys=keys, secondary=decisions))
    other = []
    for key in auxiliary(folder):
        t = inventory["textures"][key]
        prop, = t["properties"]
        original(folder, entry(inventory, [key], prop))
        other.append(dict(key=key, property=prop, name=t["name"], originalSha256=t["sha256"],
                          action="shared" if t["sharing"] == "shared" else "text_free"))
    return dict(packaging=rows, auxiliary=other)


def render(folder):
    fonts = faces(folder.parent / "phase1")
    for _, s, item, maps in batch(folder):
        layout, raw = original(folder, item)
        base = preview(layout, raw, "_MainTex")
        check_png(folder / "originals" / (item["name"]+".rgb.png"), base)
        canvas, mask, prints = compose(base, s, fonts)
        data, mask, _ = surfaces.diffuse(layout, raw, s, canvas, mask, prints)
        yield item, s, layout, raw, data, mask
        for prop, (_, secondary, sync) in sorted(maps.items()):
            layout, raw = original(folder, secondary)  # Verify even skipped maps.
            if sync:
                data, mask = synchronize(layout, raw, prints, prop == "_BumpMap", s["protect"])
                yield secondary, s, layout, raw, data, mask


def build(folder):
    (folder / "localized").mkdir(exist_ok=True)
    write_json(folder / "food_a_audit.json", audit(folder))
    entries = []
    for item, _, layout, raw, data, mask in render(folder):
        require(data != raw, f"Empty edit: {item['name']}")
        path = folder / item["file"]
        path.write_bytes(layout.dds(data))
        mask.save(path.with_suffix(".mask.png"))
        preview(layout, data, item["bindings"][0]["property"]).save(path.with_suffix(".rgb.png"))
        entries.append(dict(item, payloadSha256=sha256(data).hexdigest()))
        print(item["name"], len(item["bindings"]), "bindings")
    return entries


def record(folder, db, mark):
    inventory, groups, spec = catalog(folder)
    for keys, s, _, maps in batch(folder):
        mark(db, "item", s["templateId"], "qa_passed")
        for key in keys + [k for k, _, sync in maps.values() if sync]:
            mark(db, "texture", key, "qa_passed")
    for name in spec["no_text"]:
        for k in groups[name]:
            mark(db, "texture", k, "no_text")
            for key in inventory["textures"][k]["sharedByTemplates"]:
                mark(db, "item", key, "no_text")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-from", type=Path, help="Read-only StreamingAssets/Windows tree")
    args = parser.parse_args()
    folder = output_dir("phase2")
    if args.cache_from:
        from tools.phase2.cache_stims import cache_objects
        inventory, groups, spec = catalog(folder)
        keys = {k for n in spec["no_text"] for k in groups[n]}
        keys.update(auxiliary(folder))
        for primary, _, _, maps in batch(folder):
            keys.update(primary)
            keys.update(k for k, _, _ in maps.values())
        cache_objects(folder, args.cache_from, inventory["textures"], keys)
    build(folder)
