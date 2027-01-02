"""Build the remaining five Barter categories from verified offline originals."""
import argparse
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT
from tools.output import output_dir
from tools.tier2 import barter_renderer, build_barter_a
from tools.verification.qa_gate import read, require

SPEC = ROOT / "localization/specs/tier2_barter_b.json"
CATEGORIES = ("electronics", "building", "tools", "other", "valuables")


def inputs(folder):
    groups = read(folder / "barter_triage.json")["categories"]
    audit = {name: groups[name] for name in CATEGORIES}
    inv = read(folder / "tier2_inventory.json")
    doc = read(SPEC)
    specs = doc["textures"]
    names = {}
    for group in audit.values():
        require(set(group["templates"]) == {owner for a in group["diffuse"].values()
                                            for owner in a["templates"]}, "Missing Barter B templates")
        for key, a in group["diffuse"].items():
            tex = inv["textures"][key]
            require(all(tex[field] == a[field] for field in ("name", "sha256", "preview")),
                    f"Barter B audit drift: {key}")
            require(names.setdefault(tex["name"], tex["sha256"]) == tex["sha256"],
                    f"Different atlas under repeated name: {key}")
    require(doc["track"] == "B" and len(names) == 220 and names.keys() == specs.keys(),
            "Barter B spec coverage")
    # The spark plug references a separate, double-resolution copy of the lighter atlas.
    require(specs["lighters_d"] == {"reuse": build_barter_a.SPEC.name}, "Missing lighter reuse")
    lighter = read(build_barter_a.SPEC)["textures"]["lighters_d"]
    specs["lighters_d"] = barter_renderer.project(lighter, (512, 512), (1024, 1024))
    return audit, inv, specs


def objects(audit, inv):
    # NepChrome is an unlettered RGB24 reflection swatch with an RGBA32 companion.
    return {k: t for k, t in build_barter_a.objects(audit, inv).items()
            if t["format"] in ("DXT1", "DXT5")}


def cache(folder, windows):
    from tools.phase2.cache_stims import cache_objects
    audit, inv, _ = inputs(folder)
    sources = objects(audit, inv)
    cache_objects(folder, windows, sources, sources.keys())


def render(folder):
    seen = {"lighters_d"}
    for row in build_barter_a.render_batch(folder, *inputs(folder), family_aliases=True):
        # Distinct CABs can contain the same object name and even identical bytes.
        name = row.entry["name"]
        if name.casefold() in seen:
            row.entry["file"] = f"localized/{name}_{row.entry['cab'][4:16]}.dds"
        seen.add(name.casefold())
        yield row


def build(folder):
    return build_barter_a.write_batch(folder, render(folder), "b")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, help="Offline StreamingAssets/Windows tree")
    args = parser.parse_args()
    folder = output_dir("tier2")
    if args.windows:
        cache(folder, args.windows)
    build(folder)
