"""Final illustrated packaging, two graffiti syringes and registered PBR maps."""
import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from tools.compositing.crop_manager import ROOT
from tools.compression import patch_rgb
from tools.output import output_dir, write_json
from tools.pbr.food import synchronize
from tools.phase2 import build_food_a
from tools.phase2 import surfaces
from tools.phase2.build_meds import entry, original, preview
from tools.phase2.illustrated import compose, faces
from tools.verification.qa_gate import check_png, read, require

SPEC = ROOT / "localization/specs/phase2_food_b.json"
CONTAINER = "Item_barter_other_salad_box_1st_person_container_D"
STICKER = "Item_barter_other_salad_box_1st_person_olivier_D"
BORROWED = "stimulator_SJ1"


def catalog(folder):
    inv = read(folder / "tier1_inventory.json")
    tex = inv["textures"]
    names = set(read(build_food_a.SPEC)["ready_track_a"]) | {
        "item_meds_stim_obdolbos_01", "item_meds_stim_obdolbos_02"}
    owners = {k for k, v in inv["templates"].items() if v["name"] in names}
    primary = {k for i in owners for k in inv["templates"][i]["packaging"]}
    secondary = {k for i in owners for group in inv["templates"][i]["secondaryMaps"].values()
                 for k in group}
    # First-person salad has a separate sticker island on the food mesh.
    sticker, = {b["texture"] for b in inv["bindings"] if b["templateId"] in owners
                and tex[b["texture"]]["name"] == STICKER}
    primary.add(sticker)
    groups = defaultdict(list)
    for k in sorted(primary | secondary):
        groups[tex[k]["name"]].append(k)
    specs = read(SPEC)["textures"]
    require(len(owners) == 15 and len(primary) == 20 and len(secondary) == 46
            and {s["source_texture"] for s in specs} == {tex[k]["name"] for k in primary}
            - {CONTAINER, BORROWED} and len(specs) == 17, "Final batch inventory drift")
    return inv, owners, groups, specs


def batch(folder):
    inv, owners, groups, specs = catalog(folder)
    tex = inv["textures"]
    main = defaultdict(set)
    materials = defaultdict(set)
    for b in inv["bindings"]:
        materials[b["texture"]].add(b["material"])
        if b["property"] == "_MainTex":
            main[b["material"]].add(b["texture"])
    for s in specs:
        name = s["source_texture"]
        keys = groups[name]
        # The two YMXC bundles have different CABs for identical chains.
        # Compare their actual companion identities before folding the bindings.
        companions = []
        for k in keys:
            linked = {b["texture"] for b in inv["bindings"] if b["material"] in materials[k]
                      and b["property"] in ("_SpecMap", "_BumpMap")}
            companions.append({tex[j]["name"] for j in linked})
        require(all(c == companions[0] and len(c) in (1, 2) for c in companions), name)
        diffuse = entry(inv, keys[:1], "_MainTex")
        for k in keys[1:]:
            extra = entry(inv, [k], "_MainTex")
            require(all(extra[p] == diffuse[p] for p in ("name", "width", "height", "format",
                        "mipCount", "sRGB", "originalSha256")), "Inconsistent duplicate diffuse")
            diffuse["bindings"].extend(extra["bindings"])
        ids = {b["templateId"] for b in diffuse["bindings"]}
        require(ids <= owners and all(set(tex[k]["sharedByTemplates"]) == ids for k in keys),
                f"Unexpected atlas owners: {name}")
        maps = {}
        for n in sorted(companions[0]):
            group = groups[n]
            prop, = tex[group[0]]["properties"]
            field = "depth" if prop == "_BumpMap" else "gloss"
            sync = any(field in z for z in s["zones"])
            if sync:
                require(len(ids) == 1 and all(tex[k]["sharing"] == "item_unique"
                        and set(tex[k]["sharedByTemplates"]) == ids for k in group)
                        and {p for k in group for m in materials[k] for p in main[m]} == set(keys),
                        f"Unsafe shared PBR edit: {n}")
            require(prop not in maps, f"Multiple {prop} maps for {name}")
            maps[prop] = (group, entry(inv, group, prop), sync)
        yield keys, s, diffuse, maps


def audit(folder):
    inv, owners, groups, _ = catalog(folder)
    tex = inv["textures"]
    rows, synced = [], set()
    for keys, spec, item, maps in batch(folder):
        rows.append(dict(source=item["name"], keys=keys,
                         owners=sorted({b["templateId"] for b in item["bindings"]}),
                         secondary=sorted(k for group, _, _ in maps.values() for k in group)))
        synced.update(k for group, _, sync in maps.values() if sync for k in group)
    secondary = []
    for name, group in groups.items():
        prop, = tex[group[0]]["properties"]
        if prop == "_MainTex" and name not in (CONTAINER, BORROWED):
            continue
        layout, raw = original(folder, entry(inv, group, prop))
        if prop == "_MainTex":
            check_png(folder / "originals" / (name+".rgb.png"), preview(layout, raw, prop))
            continue
        for key in group:
            t = tex[key]
            action = ("sync" if key in synced else "shared" if t["sharing"] == "shared"
                      else "text_free")
            secondary.append(dict(key=key, name=name, property=prop, originalSha256=t["sha256"],
                                  action=action))
    return dict(owners=sorted(owners), packaging=rows, secondary=secondary,
                excluded={CONTAINER: "unprinted plastic", BORROWED: "already localized"})


def render(folder):
    fonts = faces(folder.parent / "phase1")
    for _, spec, item, maps in batch(folder):
        layout, raw = original(folder, item)
        base = preview(layout, raw, "_MainTex")
        check_png(folder / "originals" / (item["name"]+".rgb.png"), base)
        canvas, mask, prints = compose(base, spec, fonts)
        if item["name"] == surfaces.GLASS+"diff":
            _, normal, _ = maps["_BumpMap"]
            nl, nr = original(folder, normal)
            zone, ink = surfaces.glass_print(spec, prints)
            canvas, mask = surfaces.glass_diffuse(base, canvas, mask, zone, ink, nl.preview(nr))
        yield item, spec, layout, raw, patch_rgb(layout, raw, canvas, mask), mask
        for prop, (_, secondary, sync) in sorted(maps.items()):
            if sync:
                layout, raw = original(folder, secondary)
                regions = [[v*512/base.width for v in rect] for rect in spec["protect"]]
                data, mask = synchronize(layout, raw, prints, prop == "_BumpMap", regions)
                yield secondary, spec, layout, raw, data, mask


def build(folder):
    (folder / "localized").mkdir(exist_ok=True)
    write_json(folder / "food_b_audit.json", audit(folder))
    entries = []
    for item, _, layout, raw, data, mask in render(folder):
        require(data != raw, f"Empty edit: {item['name']}")
        path = folder / item["file"]
        path.write_bytes(layout.dds(data))
        mask.save(path.with_suffix(".mask.png"))
        preview(layout, data, item["bindings"][0]["property"]).save(path.with_suffix(".rgb.png"))
        entries.append(dict(item, payloadSha256=sha256(data).hexdigest()))
    return entries


def record(folder, db, mark):
    _, owners, groups, _ = catalog(folder)
    for key in owners:
        mark(db, "item", key, "qa_passed")
    for keys, _, _, maps in batch(folder):
        for key in keys + [k for group, _, sync in maps.values() if sync for k in group]:
            mark(db, "texture", key, "qa_passed")
    for k in groups[CONTAINER]:
        mark(db, "texture", k, "no_text")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-from", type=Path, help="Read-only offline Windows bundle tree")
    args = parser.parse_args()
    folder = output_dir("phase2")
    if args.cache_from:
        from tools.phase2.cache_stims import cache_objects
        inv, _, groups, _ = catalog(folder)
        cache_objects(folder, args.cache_from, inv["textures"], {k for g in groups.values() for k in g})
        layout, raw = original(folder, entry(inv, groups[STICKER], "_MainTex"))
        preview(layout, raw, "_MainTex").save(folder / "originals" / (STICKER+".rgb.png"))
    build(folder)
