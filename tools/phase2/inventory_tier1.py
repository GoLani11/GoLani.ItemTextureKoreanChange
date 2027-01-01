"""Run with python -m tools.phase2.inventory_tier1. All SPT access is read-only."""
import argparse
import re
from collections import Counter, defaultdict
from math import gcd
from pathlib import Path

import numpy as np
from PIL import Image

from tools.extraction import Layout
from tools.inventory import DEFAULT_ROOT, scan
from tools.inventory.catalog import read_json, select_items
from tools.output import WORKSPACE, output_dir, write_json
from tools.phase1 import PRESET
from .sheets import contacts
from .state_db import synchronize

CATEGORIES = {"Stimulator": "stims", "Medical": "meds", "Drugs": "meds", "MedKit": "meds",
              "Food": "food_drinks", "Drink": "food_drinks"}
SJ6_BOX = (448, 588, 844, 740)
SECONDARY = {"_BumpMap", "_SpecMap", "_SpecTex"}
DONE = {v["templateId"]: v["targets"] for v in PRESET.values()}


def discover(items):
    nodes = {k: v["_name"] for k, v in items.items()
             if v["_type"] == "Node" and v["_name"] in CATEGORIES}
    if set(nodes.values()) != CATEGORIES.keys():
        raise ValueError(f"Missing category nodes: {CATEGORIES.keys() - set(nodes.values())}")
    selected = {}
    for key in select_items(items, (), nodes):
        item = items[key]
        if not ((item.get("_props", {}).get("Prefab") or {}).get("path") or "").strip():
            continue
        parent = item["_parent"]
        while parent not in nodes:  # select_items already verified ancestry
            parent = items[parent]["_parent"]
        category = CATEGORIES[nodes[parent]]
        if nodes[parent] == "Drugs" and "morphine" in item["_name"].lower():
            category = "stims"
        selected[key] = category
    return nodes, selected


def extensionless(windows):
    for p in windows.rglob("*"):
        if not p.suffix and p.is_file():
            with p.open("rb") as stream:
                if stream.read(8) == b"UnityFS\0":
                    yield p.relative_to(windows).as_posix()


def exclusion(name, hits):
    if all(b["shader"] == "Custom/Additive" for b in hits):
        return "Additive muzzle flash"
    if re.search(r"fishpiece|_piece_|_substance_|_olivier_|^item_galette_LOD|^item_snacks_LOD", name, re.I):
        return "Loose food or filling"
    if re.search(r"^patron_|_scissors_|_stapler_|_spoon_", name, re.I):
        return "Ammunition or metal tool"
    if name == "item_bandage_LOD0_diff":
        return "Shared loose dressing"
    return None


def index(report, categories):
    """Group only identical images. Retain separate CAB identities and material edges."""
    items, textures = report["templates"], report["textures"]
    for key, item in items.items():
        item.update(category=categories[key], status="phase1_done" if key in DONE else "discovered",
                    packaging=[], secondaryMaps={})
    by_texture, maps = defaultdict(list), defaultdict(set)
    for b in report["bindings"]:
        key, prop = b["texture"], b["property"]
        by_texture[key].append(b)
        if prop in SECONDARY:
            maps[b["material"]].add(key)
            items[b["templateId"]]["secondaryMaps"].setdefault(prop, set()).add(key)
    groups = defaultdict(list)
    excluded = []
    for key, tex in textures.items():
        hits = by_texture[key]
        tex.update(properties=sorted({b["property"] for b in hits}),
                   sharing="shared" if len(tex["sharedByTemplates"]) > 1 else "item_unique",
                   status="discovered")
        main = [b for b in hits if b["property"] == "_MainTex"]
        if not main:
            continue
        if reason := exclusion(tex["name"], main):
            excluded.append(dict(texture=key, name=tex["name"], reason=reason))
            continue
        tex["secondaryMaps"] = sorted({m for b in main for m in maps[b["material"]]})
        tex["status"] = ("phase1_done" if any(tex["name"] in DONE.get(b["templateId"], ())
                                             for b in main) else "extracted")
        for b in main:
            item = items[b["templateId"]]
            if key not in item["packaging"]:
                item["packaging"].append(key)
            if item["status"] == "discovered":
                item["status"] = "extracted"
        groups[tuple(tex[f] for f in ("sha256", "width", "height", "format", "sRGB"))].append(key)
    report["excluded"] = excluded
    for item in items.values():
        for prop, keys in item["secondaryMaps"].items():
            item["secondaryMaps"][prop] = sorted(keys)
    return groups.values(), by_texture


def describe_maps(textures, keys):
    return [dict(texture=k, **{f: textures[k][f] for f in
                ("name", "properties", "sharing", "sharedByTemplates")}) for k in keys]


def label(image, reference, stem, same_uv, out):
    """Compare border and interior separately. Bright paper alone includes full wraps."""
    w, h = image.size
    def scaled(box):
        return tuple(round(i * scale / 1024) for i, scale in zip(box, (w, h, w, h)))

    crop = image.crop(scaled(SJ6_BOX)).resize(reference.size)
    rgb = np.asarray(crop, dtype=float)
    close = np.abs(rgb - np.asarray(reference)).mean(axis=2) < 12
    border = np.ones_like(close)
    border[4:-5, 5:-5] = False
    score = float(close[border].mean())
    white = float((rgb.min(axis=2) > 150).mean())
    bounds = same_uv and score >= .70 and white >= .60
    printed = bounds and close.mean() >= .80
    # The central island varies from a small vertical strip to a full wrap.
    # Capture outlying text even when the reference rectangle fails.
    if bounds:
        box, angle = SJ6_BOX, 90
    elif "obdolbos" in stem.lower():
        box, angle = (407, 477, 898, 1024), 0
    elif "morphine" in stem.lower():
        box, angle = (600, 598, 694, 771), 90
    else:
        box = (408, 584, 895, 778)
        angle = 90 if "P22" in stem or "3bTG" in stem else 0
    box = scaled(box)
    detail = image.crop(box)
    path = f"stims_labels/{stem}.png"
    upright = f"stims_labels/upright/{stem}.png"
    zoom = detail.resize((detail.width * 2, detail.height * 2), Image.Resampling.LANCZOS)
    zoom.rotate(-90, expand=True).save(out / path)
    reading = zoom.rotate(angle, expand=True)
    reading.save(out / upright)
    return dict(matchesSJ6Bounds=bool(bounds), matchesSJ6Print=bool(printed), cropBox=box,
                whiteFraction=round(white, 4), borderAgreement=round(score, 4),
                pixelAgreement=round(float(close.mean()), 4), crop=path, rotationCCW=-90,
                upright=upright, uprightCCW=angle), reading


def previews(inv, out, groups, bindings):
    report = inv.report
    textures, items = report["textures"], report["templates"]
    tiles = defaultdict(list)
    audit, families, used = [], defaultdict(list), set()

    def decode(key):
        return Layout.from_texture(textures[key]).preview(inv.payloads[key]).convert("RGB")

    sj = next(k for k in bindings if textures[k]["name"] == "stimulator_SJ6")
    reference = decode(sj).crop(SJ6_BOX)
    for keys in groups:
        tex = textures[keys[0]]
        name, w, h = tex["name"], tex["width"], tex["height"]
        stem = re.sub(r'[^\w.+() -]', "_", name).strip(". ")
        if not stem or stem.casefold() in used:
            stem += "_" + tex["sha256"][:12]
        used.add(stem.casefold())
        path = f"originals/{stem}.rgb.png"
        image = decode(keys[0])
        image.save(out / path, compress_level=2)
        hits = [b for k in keys for b in bindings[k] if b["property"] == "_MainTex"]
        owners = sorted({b["templateId"] for b in hits if b["role"] == "Prefab"}
                        or {b["templateId"] for b in hits})
        short = " / ".join(sorted({items[u]["locales"]["en"]["ShortName"] or items[u]["name"]
                                  for u in owners}))
        caption = (short, name, f"{w} × {h}")
        thumb = image.copy()
        thumb.thumbnail((256, 256), Image.Resampling.LANCZOS)
        for category in {items[u]["category"] for u in owners}:
            tiles[category].append((thumb, *caption))
        secondary = sorted({m for k in keys for m in textures[k]["secondaryMaps"]})
        divisor = gcd(w, h)
        signature = (w, h, *secondary) if secondary else (w, h, keys[0])
        families[signature].extend(keys)
        for key in keys:
            textures[key].update(preview=path, aspect=[w//divisor, h//divisor])
        if "stims" not in {items[u]["category"] for u in owners}:
            continue
        same_uv = image.size == (1024, 1024) and secondary == textures[sj]["secondaryMaps"]
        layout, reading = label(image, reference, stem, same_uv, out)
        tiles["stims_labels"].append((reading, *caption))
        for u in owners:
            audit.append(dict(templateId=u, names={lang: loc["Name"] for lang, loc in
                                                   items[u]["locales"].items()},
                              textures=keys, **{f: tex[f] for f in
                              ("name", "width", "height", "format", "mipCount", "sRGB")},
                              secondaryMaps=describe_maps(textures, secondary),
                              sameSJ6MapsAndSize=same_uv, **layout,
                              references=[dict(templateId=v, role=role) for v, role in
                                          sorted({(b["templateId"], b["role"]) for b in hits})]))
    report["uvCandidates"] = [dict(width=sig[0], height=sig[1], textures=keys,
                                   secondaryMaps=textures[keys[0]]["secondaryMaps"])
                              for sig, keys in families.items()]
    report["sheets"] = contacts(out, tiles)
    counts = {group: len(rows) for group, rows in tiles.items() if group != "stims_labels"}
    report["summary"] = dict(items=dict(Counter(i["category"] for i in items.values())),
                             previews=counts, uniquePackaging=len(used),
                             packagingObjects=sum(len(g) for g in groups),
                             sj6Bounds=sum(a["matchesSJ6Bounds"] for a in audit),
                             sj6Print=sum(a["matchesSJ6Print"] for a in audit))
    write_json(out / "stims_audit.json", dict(referenceBox=SJ6_BOX, labels=audit))


def build(root=DEFAULT_ROOT):
    if WORKSPACE.resolve().is_relative_to(root.resolve()):
        raise ValueError("Workspace inside SPT")
    nodes, categories = discover(read_json(root / "SPT_Runtime/SPT_Data/database/templates/items.json"))
    windows = root / "EscapeFromTarkov_Data/StreamingAssets/Windows"
    inv = scan(categories.keys(), root=root)
    inv.report.update(nodes=nodes, extensionlessUnityFS=sorted(extensionless(windows)))
    groups, bindings = index(inv.report, categories)
    out = output_dir("phase2")
    for folder in ("originals", "sheets", "stims_labels/upright"):
        output_dir(f"phase2/{folder}")
    previews(inv, out, groups, bindings)
    synchronize(out / "tier1_state.sqlite", inv.report)
    write_json(out / "tier1_inventory.json", inv.report)
    return inv.report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    print(build(parser.parse_args().root)["summary"])
