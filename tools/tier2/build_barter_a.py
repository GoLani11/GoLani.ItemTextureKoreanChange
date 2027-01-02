"""Offline Track B build for the first four Barter categories."""
import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT
from tools.compression import patch_rgb
from tools.output import output_dir, write_json
from tools.phase1 import BINDING, FIELDS
from tools.phase2.stim_renderer import faces
from tools.tier2 import barter_renderer as renderer
from tools.tier2.ammo_pbr import selection
from tools.tier2.build_ammo import Product, PROPERTIES, preview, source
from tools.verification.qa_gate import check_png, read, require

SPEC = ROOT / "localization/specs/tier2_barter_a.json"
CATEGORIES = ("household", "flammable", "energy", "medical_supplies")


def inputs(folder):
    categories = read(folder / "barter_triage.json")["categories"]
    audit = {k: categories[k] for k in CATEGORIES}
    inv = read(folder / "tier2_inventory.json")
    doc = read(SPEC)
    specs = doc["textures"]
    names = []
    for group in audit.values():
        require(set(group["templates"]) == {item for a in group["diffuse"].values()
                                            for item in a["templates"]}, "Missing barter templates")
        for key, row in group["diffuse"].items():
            tex = inv["textures"][key]
            names.append(tex["name"])
            require(all(tex[field] == row[field] for field in ("name", "sha256", "preview")),
                    f"Barter audit drift: {key}")
    require(doc["track"] == "B" and len(names) == len(specs) == 78 and set(names) == set(specs),
            "Barter spec coverage")
    return audit, inv, specs


def cached(tex):
    # Identically named objects may originate in different CABs.
    return dict(tex, name=tex["name"]+"_"+tex["sha256"][:12])


def objects(audit, inv):
    textures = inv["textures"]
    return {k: cached(textures[k]) for group in audit.values() for main in group["diffuse"]
            for k in (main, *textures[main]["secondaryMaps"])}


def cache(folder, windows):
    from tools.phase2.cache_stims import cache_objects
    audit, inv, _ = inputs(folder)
    sources = objects(audit, inv)
    cache_objects(folder, windows, sources, sources.keys())


def render(folder):
    yield from render_batch(folder, *inputs(folder))


def render_batch(folder, audit, inv, specs, *, family_aliases=False):
    fonts = faces(folder.parent / "phase1")
    textures = inv["textures"]
    bindings = defaultdict(list)
    for b in inv["bindings"]:
        bindings[b["texture"], b["property"]].append({f: b[f] for f in BINDING})

    def entry(key, prop, owners):
        tex = textures[key]
        name = tex["name"]
        slots = bindings[key, prop]
        bound = {b["templateId"] for b in slots}
        if family_aliases and tex["sharing"] == "same_family_shared":
            require(set(owners) <= bound, f"Missing family binding {name}")
            owners = bound
        require(set(owners) == bound, f"Unsafe binding {name}")
        if tex["sharing"] == "cross_product_shared":
            # The external quest alias shares the prefab. Never bind its template.
            require(prop == "_MainTex" and (family_aliases or
                    (name == "Item_barter_flam_amg10_D" and owners == ["699f09de81a6c812900a77b7"])),
                    f"Cross-product binding {name}")
        else:
            require(set(owners) == set(tex["sharedByTemplates"]), f"Missing owner {name}")
        return {**{f: tex[f] for f in FIELDS}, "file": f"localized/{name}.dds",
                "originalSha256": tex["sha256"], "bindings": slots}

    for group in audit.values():
        for key, a in group["diffuse"].items():
            tex = textures[key]
            name = tex["name"]
            spec = specs[name]
            if "no_text" in spec and tex["format"] == "RGB24":
                continue
            layout, raw = source(folder, cached(tex))
            base = layout.preview(raw)
            check_png(folder / a["preview"], base.convert("RGB"))
            if "no_text" in spec:
                continue
            owners = a["templates"]
            canvas, mask, prints, spec = renderer.compose(base, spec, fonts, name)
            data = patch_rgb(layout, raw, canvas, mask)
            data, _, alpha, stats = renderer.material(layout, data, base, prints, spec, "alpha")
            yield Product(key, entry(key, "_MainTex", owners), spec, layout, raw, data, mask, alpha, stats)
            expected = {p for p, c in PROPERTIES.items() if selection(spec, c)}
            for k in tex["secondaryMaps"]:
                secondary = textures[k]
                for prop in expected.intersection(secondary["properties"]):
                    expected.remove(prop)
                    alt, raw = source(folder, cached(secondary))
                    image = alt.preview(raw)
                    mapped = renderer.project(spec, base.size, image.size)
                    fields = list(renderer.register(prints, mapped, image.size))
                    if prop == "_SpecMap":
                        data, mask, alpha, stats = renderer.material(alt, raw, image, fields, mapped, "spec")
                    else:
                        data, mask, stats = renderer.normal(alt, raw, image, fields, mapped)
                        alpha = None
                    yield Product(k, entry(k, prop, owners), mapped, alt, raw, data, mask, alpha, stats)
            require(not expected, f"Missing material for {name}: {expected}")


def build(folder):
    return write_batch(folder, render(folder), "a")


def write_batch(folder, products, batch):
    dest = folder / "localized"
    dest.mkdir(exist_ok=True)
    reserved = {e["file"].casefold() for root, filename in
                [(folder.parent / "phase2", "manifest.localized.json"), (folder, "manifest.ammo.json")]
                for e in read(root / filename)["textures"]}
    entries = []
    if batch == "b":
        reserved.update(e["file"].casefold() for e in read(folder / "manifest.barter_a.json")["textures"])
    for row in products:
        e = row.entry
        path = folder / e["file"]
        require(e["file"].casefold() not in reserved and row.data != row.raw, f"Invalid output {path}")
        reserved.add(e["file"].casefold())
        path.write_bytes(row.layout.dds(row.data))
        row.mask.save(path.with_suffix(".mask.png"))
        if row.alpha is not None:
            row.alpha.save(path.with_suffix(".alpha.mask.png"))
        preview(row.layout, row.data, e["bindings"][0]["property"]).save(path.with_suffix(".rgb.png"))
        entries.append(dict(e, payloadSha256=sha256(row.data).hexdigest()))
    write_json(folder / f"manifest.barter_{batch}.json", dict(version=1, mode="localized", textures=entries))
    print(f"Barter {batch.upper()}: {len(entries)} DDS")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, help="Import verified originals from offline bundles")
    args = parser.parse_args()
    folder = output_dir("tier2")
    if args.windows:
        cache(folder, args.windows)
    build(folder)
