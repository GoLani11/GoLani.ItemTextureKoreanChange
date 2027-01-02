"""Verify a complete Phase 1 build from disk against the offline originals."""
import json
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.align_crops import align
from tools.compositing.crop_manager import AI, ROOT, read_specs, upright
from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.output import output_dir, write_json
from tools.pbr import sync_maps
from tools.pbr.normals import FACES, tangent, vectors
from tools.phase1_build import compose, mip_strip, verify
from tools.typography.renderer import font_paths
from jsonschema import validate


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def check_png(path, expected):
    with Image.open(path) as actual:
        require(actual.format == "PNG" and actual.mode == expected.mode and actual.size == expected.size
                and actual.tobytes() == expected.tobytes(), f"Unexpected or stale image: {path}")


def check_alignment(folder, regions):
    approvals = {}
    report = read(folder / "alignment_report.json")
    crops = {r["crop_id"]: r for r in regions if r["track"] == AI}
    require(len(crops) == 12 and report.keys() == crops.keys(), "Incomplete alignment report")
    for key, region in crops.items():
        raw = folder / "crops_raw" / (key+".jpg")
        target = folder / "crops_in" / (key+".png")
        output = folder / "crops_out" / (key+".png")
        with Image.open(folder / "originals" / (region["source_texture"]+".rgb.png")) as base:
            reference = upright(base.convert("RGB"), region)
        scale = region.get("scale", 1)
        if scale != 1:
            reference = reference.resize(tuple(n*scale for n in reference.size), Image.Resampling.LANCZOS)
        check_png(target, reference)
        with Image.open(raw) as source:
            registered, info = align(key, np.asarray(source.convert("RGB")), np.asarray(reference))
        check_png(output, registered)
        info["sha256"] = {p.parent.name: sha256(p.read_bytes()).hexdigest() for p in (raw, target, output)}
        require(json.loads(json.dumps(info)) == report[key], f"Stale alignment record: {key}")
        require(.85 <= info["anchor_ncc"] <= 1 and min(info["scores"]) >= .70,
                f"Low anchor correlation: {key}")
        approvals[key] = output
    return approvals, report


def check_manifest(folder, specs):
    schema = read(ROOT / "schemas/runtime.schema.json")
    original = read(folder / "manifest.passthrough.json")
    localized = read(folder / "manifest.localized.json")
    names = sorted(n for group in specs["textures"].values() for n in group)
    require(len(names) == 10, "Expected ten diffuse textures")
    for manifest, mode in [(original, "passthrough"), (localized, "localized")]:
        validate(manifest, schema)
        if mode == "localized":
            names = sorted(names + list(sync_maps.MAPS))
        require(manifest["mode"] == mode and
                sorted(t["name"] for t in manifest["textures"]) == names, f"Unexpected {mode} texture set")
    require(sorted(p.stem for p in (folder / "localized").glob("*.dds")) == names,
            "Unexpected DDS set on disk")
    by_name = {t["name"]: t for t in original["textures"]}
    by_name.update({t["name"]: t for t in sync_maps.entries(folder)})
    for entry in localized["textures"]:
        name = entry["name"]
        expected = dict(by_name[name], file=f"localized/{name}.dds", payloadSha256=entry["payloadSha256"])
        require(entry == expected and entry["payloadSha256"] != entry["originalSha256"],
                f"Metadata drift or unchanged texture: {name}")
    # Validate the diffuse inputs before using their decoded images and masks.
    return sorted(localized["textures"], key=lambda t: t["name"] in sync_maps.MAPS)


def payload(path, layout, digest):
    data = path.read_bytes()
    chain = data[128:]
    require(layout.dds(chain) == data, f"Noncanonical DDS header: {path}")
    require(sha256(chain).hexdigest() == digest, f"Payload hash mismatch: {path}")
    return chain


def inspect_texture(folder, entry, regions, approvals, fonts):
    name = entry["name"]
    path = folder / entry["file"]
    layout = Layout.from_texture(entry)
    original = payload(folder / "originals" / path.name, layout, entry["originalSha256"])
    localized = payload(path, layout, entry["payloadSha256"])
    before, after = [layout.preview(data).convert("RGB") for data in (original, localized)]
    # Reconstruct coverage from the inputs. A widened or replaced PNG mask
    # must never grant permission to rewrite unrelated blocks.
    canvas, mask, applied = compose(before, name, regions, approvals, [], fonts)
    check_png(path.with_suffix(".mask.png"), mask)
    stats = verify(layout, original, localized, mask)
    protected = Image.new("1", before.size)
    boxes = []
    for region in regions:
        target = region if name == region["source_texture"] else region.get("shared_targets", {}).get(name)
        if target:
            require(applied.get(region["crop_id"]) == region["track"], f"Missing edit on {name}")
            for box in target["keep_regions"]:
                protected.paste(1, tuple(box))
                boxes.append(box)
    diff = np.any(np.asarray(before) != np.asarray(after), axis=2)
    require(not np.any(diff & np.asarray(protected)), f"Protected UV drift: {name}")
    require(localized == patch_rgb(layout, original, canvas, mask), f"Stale or incomplete mip edits: {name}")
    check_png(path.with_suffix(".rgb.png"), after)
    check_png(folder / "qa_mips" / f"{name}_mips.png", mip_strip(layout, localized))
    pair = Image.new("RGB", (2*before.width, before.height))
    pair.paste(before)
    pair.paste(after, (before.width, 0))
    check_png(folder / "localized" / f"{name}_compare.png", pair)
    return {"format": layout.format, "payload_bytes": len(localized), "applied": applied,
            "keep_regions": len(boxes), "protected_pixels": int(np.asarray(protected).sum()),
            "protected_differences": 0, "levels": stats}, after


def inspect_secondary(folder, entry, regions):
    name = entry["name"]
    path = folder / entry["file"]
    layout = Layout.from_texture(entry)
    original = payload(folder / "originals" / path.name, layout, entry["originalSha256"])
    localized = payload(path, layout, entry["payloadSha256"])
    expected, mask, measurements = sync_maps.synthesize(folder, entry, original, regions)
    normal = name == sync_maps.NORMAL
    stats = verify(layout, original, localized, mask, normal=normal)
    require(expected == localized, f"Stale PBR mip chain: {name}")
    check_png(path.with_suffix(".mask.png"), mask)
    before, after = (layout.preview(data) for data in (original, localized))
    check_png(path.with_suffix(".rgb.png"), after.convert("RGB"))
    check_png(folder / "qa_mips" / f"{name}_mips.png", mip_strip(layout, localized))
    check_png(folder / "pbr_qa" / f"{name}_compare.png", sync_maps.comparison(name, before, after))
    if normal:
        allowed = Image.new("1", mask.size)
        for box in FACES:
            allowed.paste(1, box)
            a, b = (np.asarray(img.crop(box)) for img in (before, after))
            require(np.all(b[:, :, 0] == 255) and np.max(abs(b[:, :, 1].astype(int)-b[:, :, 2])) <= 8,
                    "Unexpected DXT5nm RGB packing")
            for channel in (1, 3):
                require(not np.array_equal(a[:, :, channel], b[:, :, channel]), "Unchanged DXT5nm channel")
            old, new = (vectors(img.crop(box))[:, :, :2] for img in (before, after))
            require(abs(np.corrcoef(old.ravel(), new.ravel())[0, 1]) < .15, "Residual stamp correlation")
            require(.9 < new.std()/old.std() < 1.1, "Stamp strength drift")
        require(allowed.tobytes() == mask.tobytes(), "Unexpected stamp mask")
    else:
        diffuse = sync_maps.MAPS[name]
        with Image.open(folder / "localized" / (diffuse+".mask.png")) as coverage:
            require(not np.any(np.asarray(mask) & ~np.asarray(coverage)), "Out-of-mask gloss edit")
    return {"format": layout.format, "payload_bytes": len(localized), "levels": stats,
            "measurements": measurements}, tangent(after) if normal else after.convert("RGB")


def check(folder, *, sheets=True):
    specs = read_specs()
    entries = check_manifest(folder, specs)
    regions = specs["regions"]
    approved, alignment = check_alignment(folder, regions)
    fonts = font_paths(folder / "available_korean_fonts.json")
    sheet = Image.new("RGB", (5*536, 4*568), "#15181e")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=18)
    textures = {}
    for index, entry in enumerate(entries):
        key = entry["name"]
        if key in sync_maps.MAPS:
            result, image = inspect_secondary(folder, entry, regions)
        else:
            result, image = inspect_texture(folder, entry, regions, approved, fonts)
        textures[key] = result
        image.thumbnail((512, 512), Image.Resampling.LANCZOS)
        x, y = index % 5 * 536, index // 5 * 568
        draw.text((x+12, y+12), key, fill="white", font=font)
        sheet.paste(image, (x+(536-image.width)//2, y+40+(512-image.height)//2))
    levels = [level for result in textures.values() for level in result["levels"]]
    require(len(levels) == 185, "Expected exactly 185 mips")
    totals = {"textures": len(textures), "aligned": len(approved), "mips": len(levels)}
    for key in ("untouched_verified", "alpha_verified", "changed"):
        totals[key] = sum(level[key] for level in levels)
    for key in ("keep_regions", "protected_pixels", "protected_differences"):
        totals[key] = sum(t.get(key, 0) for t in textures.values())
    if sheets:
        sheet.save(folder / "qa_contact_sheet.png")
    return {"status": "pass", "totals": totals, "textures": textures,
            "anchor_ncc": {k: v["anchor_ncc"] for k, v in alignment.items()}}


def gate(folder):
    path = folder / "qa_report.json"
    try:
        report = check(folder)
    except Exception as exc:
        write_json(path, {"status": "fail", "error": str(exc)})
        raise
    write_json(path, report)
    print("PASS", report["totals"])
    return report


if __name__ == "__main__":
    gate(output_dir("phase1"))
