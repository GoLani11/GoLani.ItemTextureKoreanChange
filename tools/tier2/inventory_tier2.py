"""Read-only Tier 2 discovery. Run python -m tools.tier2.inventory_tier2."""
import argparse
import gc
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from itertools import batched
from pathlib import Path

from PIL import Image

from tools.extraction import Layout
from tools.inventory import DEFAULT_ROOT, Scanner
from tools.inventory.catalog import catalog, read_json, select_items
from tools.output import WORKSPACE, output_dir, write_json
from tools.phase2.inventory_tier1 import extensionless
from tools.phase2.sheets import font, sheet
from tools.tier2.state_db import synchronize

BARTER = "5448eb774bdc2d0a728b4567"
BAR = dict(HouseholdGoods="household", Lubricant="flammable", Battery="energy",
           MedicalSupplies="medical_supplies", Electronics="electronics",
           BuildingMaterial="building", Tool="tools", Jewelry="valuables",
           Other="other", Dogtags="other", Tarko="other", Info="other")
INFO = {"Info", "Money", "Keycard", "Map", "Flyer", "Poster", "Notes", "Tapes",
        "BattlePassDocument", "Document", "Book"}
QUEST = re.compile(r"_(docs|journal|letter|note|map|poster|flyers?|photoalbum|card)(_|$)")


def discover(items):
    if items[BARTER]["_name"] != "BarterItem":
        raise ValueError("Unexpected BarterItem ID")
    nodes = {k: v["_name"] for k, v in items.items() if v["_type"] == "Node"}
    roots = {k for k, name in nodes.items() if name in INFO | {"AmmoBox", "BarterItem"}}
    required = {"AmmoBox", "Info", "Money", "Map", "Keycard"}
    if missing := required - set(nodes.values()):
        raise ValueError(f"Missing nodes {missing}")
    selected = {}
    for key in select_items(items, (), roots):
        parent = items[key]["_parent"]
        while parent not in roots and items[parent]["_parent"] != BARTER:
            parent = items[parent]["_parent"]
        name = nodes[parent]
        category = ("ammo_boxes" if name == "AmmoBox" else
                    "info_money" if name in INFO else BAR[name])
        selected[key] = category
    for key, item in items.items():
        if item["_type"] != "Item" or key in selected:
            continue
        path = (item["_props"].get("Prefab") or {}).get("path") or ""
        # Mixed nodes also contain laptops, cases and keys. Include document and
        # storage-media variants without treating every quest prop as information.
        name = item["_name"].lower()
        if nodes.get(item["_parent"]) in {"QuestItem", "SecretExit"} and (
                QUEST.search(name) or "item_barter_info_" in path or
                ("/infosubject/" in path and not name.startswith(
                    ("item_quest_case_", "item_quest_device_", "item_quest_laptop_")))):
            selected[key] = "info_money"
    used = set()
    for key in selected:
        while (key := items[key].get("_parent")) in nodes and key not in used:
            used.add(key)
    return {k: nodes[k] for k in sorted(used)}, selected


def dependencies(paths, manifest):
    pending, seen = list(paths), set()
    while pending:
        path = pending.pop()
        if path not in seen:
            seen.add(path)
            pending.extend(manifest[path]["Dependencies"])
    return seen


def trace(windows, manifest, templates, report, on_main=None):
    # Bound peak memory even for 4K posters. Merge by CAB/path ID, never by name.
    for batch in batched(templates, 32):
        paths = [p for k in batch for p in templates[k]["prefabs"].values()]
        graph = {p: dict(dependencies=manifest[p]["Dependencies"], cabs=[])
                 for p in sorted(dependencies(paths, manifest))}
        scanner = Scanner(windows, graph)
        for key in batch:
            for role, path in templates[key]["prefabs"].items():
                scanner.prefab(key, role, path)
        report["bundles"].update(graph)
        report["gameObjects"].update(scanner.game_objects)
        report["bindings"].extend(scanner.bindings)
        report["renderers"].extend(scanner.renderers)
        report["textures"].update(scanner.textures)
        if on_main:
            for key in sorted({b["texture"] for b in scanner.bindings if b["property"] == "_MainTex"}):
                on_main(scanner.textures[key], scanner.payloads[key])
        del scanner
        gc.collect()


def collect(root, on_main):
    items = read_json(root / "SPT_Runtime/SPT_Data/database/templates/items.json")
    nodes, selected = discover(items)
    windows, templates, graph = catalog(root, selected, ())
    manifest = read_json(windows / "Windows.json")
    barter = set(select_items(items, (), [BARTER]))
    for key, item in templates.items():
        item.update(category=selected[key], node=nodes[item["parent"]],
                    barterCategory=("other" if selected[key] == "info_money" else selected[key])
                    if key in barter else None)
    report = dict(nodes=nodes, templates=templates, bundles={}, bindings=[], textures={},
                  renderers=[], gameObjects={}, extensionlessUnityFS=sorted(extensionless(windows)))
    trace(windows, manifest, templates, report, on_main)
    assert graph.keys() == report["bundles"].keys()
    targets = {v["bundle"] for v in report["textures"].values()}
    candidates = {}
    for key, item in items.items():
        if key in templates or item["_type"] != "Item":
            continue
        for role in ("Prefab", "UsePrefab"):
            path = (item["_props"].get(role) or {}).get("path")
            if path in manifest and dependencies([path], manifest) & targets:
                candidates.setdefault(key, {"prefabs": {}})["prefabs"][role] = path
    outside = dict(bundles={}, bindings=[], textures={}, renderers=[], gameObjects={})
    trace(windows, manifest, candidates, outside)
    report["externalBindings"] = [b for b in outside["bindings"] if b["texture"] in report["textures"]]
    report["externalOwners"] = {k: items[k]["_name"] for k in sorted(
        {b["templateId"] for b in report["externalBindings"]})}
    return report


def signature(tex):
    return tuple(tex[f] for f in ("sha256", "width", "height", "format", "sRGB"))


def completed(folder):
    done = set()
    manifest = folder / "manifest.localized.json"
    if manifest.is_file():
        done.update(signature(dict(t, sha256=t["originalSha256"]))
                    for t in read_json(manifest)["textures"])
    state = folder / "tier1_state.sqlite"
    if state.is_file():
        textures = read_json(folder / "tier1_inventory.json")["textures"]
        with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True)) as db:
            for key, status in db.execute("SELECT id,status FROM textures"):
                if key in textures and status in {"phase1_done", "qa_passed", "released"}:
                    done.add(signature(textures[key]))
    return done


def extract(root, out):
    done = completed(WORKSPACE / "phase2")
    previews = {}

    def preview(tex, data):
        sig = signature(tex)
        if sig in previews or sig in done:
            return
        stem = re.sub(r"[^\w.-]", "_", tex["name"])[:80]
        path = f"originals/{stem}_{sig[0][:12]}_{tex['width']}x{tex['height']}.rgb.png"
        if tex["format"] in ("RGB24", "RGBA32"):
            mode = "RGB" if tex["format"] == "RGB24" else "RGBA"
            image = Image.frombytes(mode, (tex["width"], tex["height"]), data)
            image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        else:
            image = Layout.from_texture(tex).preview(data)
        image.convert("RGB").save(out / path, compress_level=2)
        previews[sig] = path

    report = collect(root, preview)
    diffuse = {b["texture"] for b in report["bindings"] if b["property"] == "_MainTex"}
    for key, tex in report["textures"].items():
        sig = signature(tex)
        tex["status"] = "tier1_done" if sig in done else "discovered"
        if key in diffuse and sig in previews:
            tex.update(preview=previews[sig], status="extracted")
    return report


# Only the same material's diffuse is evidence of an atlas. An unrelated
# material on the same renderer must not make a secondary map safe.
VARIANTS = re.compile(r"keycard|flash_card|quest_container_case|quest_letter|quest_clothbook")
SECONDARY = {"_SpecMap", "_SpecTex", "_BumpMap", "_NormalMap"}


def classify(owners, items, diffuse):
    if len(owners) == 1:
        return "unique"
    if not owners <= items.keys():
        return "cross_product_shared"
    families = set()
    for key in owners:
        item = items[key]
        path = item["prefabs"].get("Prefab", "")
        match = VARIANTS.search(Path(path).stem)
        families.add("ammo_boxes" if item["category"] == "ammo_boxes" else
                     match.group() if match else path or key)
    if len(families) == 1 or (len({items[k]["category"] for k in owners}) == 1
                              and set.intersection(*(diffuse[k] for k in owners))):
        return "same_family_shared"
    return "cross_product_shared"


def index(report):
    items, textures = report["templates"], report["textures"]
    main, secondary, hits = defaultdict(set), defaultdict(set), defaultdict(list)
    maps = defaultdict(lambda: defaultdict(set))
    for b in report["bindings"]:
        key, prop, mat = b["texture"], b["property"], b["material"]
        hits[key].append(b)
        maps[b["templateId"]][prop].add(key)
        if prop == "_MainTex":
            main[mat].add(signature(textures[key]))
        if prop in SECONDARY:
            secondary[mat].add(key)
    for b in report["externalBindings"]:
        hits[b["texture"]].append(b)
    for key, tex in textures.items():
        refs = hits[key]
        diffuse = defaultdict(set)
        for b in refs:
            diffuse[b["templateId"]].update(main[b["material"]])
        owners = set(diffuse)
        props = {b["property"] for b in refs}
        sharing = classify(owners, items, diffuse)
        tex.update(properties=sorted(props), sharedByTemplates=sorted(owners), sharing=sharing)
        if "_MainTex" in props:
            tex["secondaryMaps"] = sorted({s for b in refs if b["property"] == "_MainTex"
                                           for s in secondary[b["material"]] if s in textures})
            if tex["format"] == "DXT5":
                tex["alphaSharing"] = sharing
    for key, item in items.items():
        packaging = sorted(maps[key]["_MainTex"])
        item.update(packaging=packaging, maps={p: sorted(v) for p, v in maps[key].items()},
                    status="discovered" if not packaging else
                    "tier1_done" if all(textures[k]["status"] == "tier1_done" for k in packaging)
                    else "extracted")


def audit(report, ids):
    textures = report["textures"]
    rows, reverse = {}, defaultdict(list)
    for key in sorted(ids):
        item = report["templates"][key]
        rows[key] = {f: item[f] for f in ("name", "node", "locales", "maps", "status")}
        rows[key]["glossAlpha"] = [k for k in item["packaging"] if "alphaSharing" in textures[k]]
        for k in item["packaging"]:
            reverse[k].append(key)
    images = defaultdict(set)
    for k, users in reverse.items():
        images[signature(textures[k])].update(users)
    return dict(summary=dict(templates=len(rows), diffuseObjects=len(reverse),
                             uniqueDiffuse=len(images)), templates=rows,
                diffuse={k: dict(name=textures[k]["name"], sha256=textures[k]["sha256"],
                                 preview=textures[k].get("preview"), templates=v,
                                 imageCoverage=len(images[signature(textures[k])]))
                         for k, v in reverse.items()})


GROUPS = dict(ammo_boxes=["ammo_boxes"], info_money=["info_money"],
              barter_household_flammable=["household", "flammable"],
              barter_energy_med=["energy", "medical_supplies"],
              barter_electronics=["electronics"], barter_building_tools=["building", "tools"],
              barter_other_valuables=["other", "valuables"])


def caption(items, owners):
    names = sorted({items[k]["locales"]["en"]["ShortName"] or items[k]["name"] for k in owners},
                   key=lambda s: (len(s), s))
    suffix = f" +{len(owners)-1}" if len(owners) > 1 else ""
    label = names[0].strip().replace("\n", " ")
    face = font(17)
    while face.getlength(label + suffix) > 176:
        label = label.rstrip("…")[:-1] + "…"
    return label + suffix


def contacts(report, out, groups):
    items, textures = report["templates"], report["textures"]
    pages = {}
    for title, categories in GROUPS.items():
        users, labels = defaultdict(set), {}
        for category in categories:
            for key in sorted(groups[category]):
                for k in items[key]["packaging"]:
                    tex = textures[k]
                    if path := tex.get("preview"):
                        users[path].add(key)
                        labels.setdefault(path, (category, items[key]["node"], tex["name"], k))
        ordered = sorted(users, key=lambda p: (categories.index(labels[p][0]), *labels[p][1:]))
        for n, paths in enumerate(batched(ordered, 24), 1):
            suffix = f"_{n}" if len(ordered) > 24 or title in ("ammo_boxes", "info_money") else ""
            target = f"sheets/{title}_sheet{suffix}.png"
            tiles = []
            for path in paths:
                name = labels[path][2]
                with Image.open(out / path) as image:
                    size = f"{image.width} × {image.height}"
                    image.thumbnail((256, 256), Image.Resampling.LANCZOS)
                    tiles.append((image.copy(), caption(items, users[path]), name, size))
            sheet(out / target, f"{title.replace('_', ' ').title()}  /  {n}", tiles)
            pages[target] = paths
    report.update(sheets=list(pages), sheetTiles=pages)


def publish(report, out):
    index(report)
    synchronize(out / "tier2_state.sqlite", report)
    groups = defaultdict(set)
    for k, item in report["templates"].items():
        groups[item["category"]].add(k)
        if item["barterCategory"]:
            groups[item["barterCategory"]].add(k)
    audits = {name: audit(report, ids) for name, ids in groups.items()}
    for name in ("ammo_boxes", "info_money"):
        write_json(out / f"{name}_audit.json", audits[name])
    barter = set().union(*(groups[c] for c in BAR.values()))
    summary = {name: row["summary"] for name, row in audits.items()}
    summary["barter"] = audit(report, barter)["summary"]
    summary["total"] = audit(report, report["templates"])["summary"]
    write_json(out / "barter_triage.json", dict(summary=summary["barter"],
               categories={c: audits[c] for c in sorted(set(BAR.values()))}))
    report["summary"] = summary
    contacts(report, out, groups)
    write_json(out / "tier2_inventory.json", report)
    return report


def build(root=DEFAULT_ROOT):
    if WORKSPACE.resolve().is_relative_to(root.resolve()):
        raise ValueError("Workspace inside SPT")
    out = output_dir("tier2")
    for folder in ("originals", "sheets"):
        output_dir(f"tier2/{folder}")
    return publish(extract(root, out), out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    print(build(parser.parse_args().root)["summary"])
