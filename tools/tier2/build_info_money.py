"""Track B for cards, currency, documents, tapes and posters from the offline audit."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT
from tools.output import output_dir, write_json
from tools.tier2 import build_barter_a as barter, build_barter_b
from tools.tier2.build_ammo import preview
from tools.verification.qa_gate import read, require

SPEC = ROOT / "localization/specs/tier2_info_money.json"


def key(entry):
    return entry["cab"] + ":" + entry["pathId"]


def inputs(folder):
    audit = read(folder / "info_money_audit.json")
    inv = read(folder / "tier2_inventory.json")
    doc = read(SPEC)
    specs = doc["textures"]
    prior = read(build_barter_b.SPEC)["textures"]
    overlaps = set().union(*(g["diffuse"] for g in
                             read(folder / "barter_triage.json")["categories"].values()))
    names = {}
    owners = set()
    for k, row in audit["diffuse"].items():
        tex = inv["textures"][k]
        name = tex["name"]
        require(all(row[f] == tex[f] for f in ("name", "preview", "sha256")) and
                names.setdefault(name, row["sha256"]) == row["sha256"], f"Info audit drift: {k}")
        spec = specs[name]
        require(sum(f in spec for f in ("no_text", "reuse", "zones")) == 1, name)
        require((k in overlaps) == ("reuse" in spec), f"Barter ownership drift: {name}")
        if "reuse" in spec:
            require(spec["reuse"] == build_barter_b.SPEC.name and name in prior, name)
        elif "zones" in spec:
            require(spec["zones"] and spec["protect"], f"Missing label or protection: {name}")
        owners.update(row["templates"])
    require(doc["track"] == "B" and names.keys() == specs.keys() and len(names) == 223 and
            len(audit["diffuse"]) == 352 and owners == audit["templates"].keys() and
            len(owners) == 362, "Incomplete info/money coverage")
    return audit, inv, specs


def cache(folder, windows):
    from tools.phase2.cache_stims import cache_objects
    audit, inv, _ = inputs(folder)
    sources = barter.objects({"info": audit}, inv)
    cache_objects(folder, windows, sources, sources.keys())


def protected_blocks(row):
    """Project keeps and masked-out overprint to complete BC blocks at every mip."""
    layout, spec, mask = row.layout, row.spec, row.mask
    hidden = np.zeros((layout.height, layout.width), bool)
    for z in spec["zones"]:
        if z.get("preserve"):
            x, y, r, b = z["box"]
            hidden[y:b, x:r] = True
    # Include only fully excluded BC blocks. A panel boundary can cut a
    # block which still contains a visible part of the replacement label.
    def occupied(pixels):
        return pixels[::-1].reshape(layout.height//4, 4, -1, 4).any((1, 3))
    excluded = occupied(hidden) & ~occupied(np.asarray(mask, bool))
    if any(z.get("preserve") == "marker" for z in spec["zones"]):
        # Sanitar's blue ink extends past the print panels and across BC boundaries.
        rgb = np.asarray(layout.preview(row.raw), np.int16)
        excluded |= occupied(rgb[:, :, 2] - rgb[:, :, 0] > 13)
    v, u = np.nonzero(excluded)
    for mip, level in enumerate(layout.levels()):
        blocks = np.zeros(((level.height+3)//4, (level.width+3)//4), bool)
        blocks[v >> mip, u >> mip] = True
        stride = 4 << mip
        for x, y, r, b in spec["protect"]:
            blocks[(layout.height-b)//stride:(layout.height-y+stride-1)//stride,
                   x//stride:(r+stride-1)//stride] = True
        yield level, blocks.ravel()


def preserve_mips(row):
    # A tiny mip can contain a portrait and lettering in the same BC block.
    # The keep region wins, including both parts of a BC3 block.
    data = bytearray(row.data)
    for level, frozen in protected_blocks(row):
        def blocks(buf):
            return np.frombuffer(buf, np.uint8, level.size, level.offset).reshape(len(frozen), -1)
        blocks(data)[frozen] = blocks(row.raw)[frozen]
    row.data = bytes(data)


def previous(folder):
    return [e for root, filename in ((folder.parent / "phase2", "manifest.localized.json"),
                                     (folder, "manifest.ammo.json"), (folder, "manifest.barter_a.json"),
                                     (folder, "manifest.barter_b.json"))
            for e in read(root / filename)["textures"]]


def render(folder):
    audit, inv, specs = inputs(folder)
    prior = previous(folder)
    seen = {key(e) for e in prior}
    files = {e["file"].casefold() for e in prior}
    diffuse = {k: a for k, a in audit["diffuse"].items() if "zones" in specs[a["name"]]}
    # The two mailers use the same physical gloss object. Only the common
    # address form is present in that channel. Check both readings agree.
    produced = {}
    for row in barter.render_batch(folder, {"info": {"diffuse": diffuse}}, inv, specs,
                                   family_aliases=True):
        e = row.entry
        require(row.key not in seen, f"Prior texture collision: {row.key}")
        preserve_mips(row)
        digest = sha256(row.data).hexdigest()
        if row.key in produced:
            require(produced[row.key] == digest, f"Conflicting shared print: {row.key}")
            continue
        produced[row.key] = digest
        if e["file"].casefold() in files:
            e["file"] = f"localized/{e['name']}_{e['cab'][4:16]}.dds"
        require(e["file"].casefold() not in files and row.data != row.raw, f"Invalid output: {e['file']}")
        files.add(e["file"].casefold())
        yield row


def build(folder):
    entries = []
    for row in render(folder):
        e = row.entry
        path = folder / e["file"]
        dds = row.layout.dds(row.data)
        if not path.exists() or path.read_bytes() != dds:
            path.write_bytes(dds)
        save_preview(row.mask, path.with_suffix(".mask.png"))
        if row.alpha is not None:
            save_preview(row.alpha, path.with_suffix(".alpha.mask.png"))
        save_preview(preview(row.layout, row.data, e["bindings"][0]["property"]),
                     path.with_suffix(".rgb.png"))
        entries.append(dict(e, payloadSha256=sha256(row.data).hexdigest()))
    write_json(folder / "manifest.info_money.json", dict(version=1, mode="localized", textures=entries))
    print(f"Info/money {len(entries)} DDS", flush=True)
    return entries


def save_preview(image, path):
    if path.exists():
        try:
            barter.check_png(path, image)
            return
        except (ValueError, OSError):
            pass
    image.save(path, compress_level=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, help="Offline StreamingAssets/Windows tree")
    args = parser.parse_args()
    folder = output_dir("tier2")
    if args.windows:
        cache(folder, args.windows)
    build(folder)
