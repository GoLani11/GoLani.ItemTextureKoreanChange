"""Build diffuse chains and synchronize the audited PBR maps on complete builds."""
import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.compositing.crop_manager import AI, TYPE, ROOT, composite, read_specs
from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.output import output_dir, write_json
from tools.pbr import sync_maps
from tools.typography.renderer import font_paths, recycle_badge, render
from jsonschema import validate


def verify(layout, original, patched, mask, *, normal=False, alpha_mask=None, single_level=False):
    """Independently project edited pixels to Unity block rows on every mip."""
    layout.validate(patched)
    if layout.mip_count != (1 if single_level else max(layout.width, layout.height).bit_length()):
        raise ValueError("Expected a complete chain")
    y, x = np.nonzero(np.asarray(mask)[::-1])
    if alpha_mask is not None:
        if normal or layout.format != "DXT5" or alpha_mask.size != mask.size:
            raise ValueError("Expected a BC3 diffuse alpha mask")
        if (np.asarray(alpha_mask, bool) & ~np.asarray(mask, bool)).any():
            raise ValueError("Alpha exceeds edit mask")
        ay, ax = np.nonzero(np.asarray(alpha_mask)[::-1])
    stats = []
    stride = layout.block_bytes
    for mip, level in enumerate(layout.levels()):
        a, b = (np.frombuffer(data[level.span], np.uint8).reshape(-1, stride)
                for data in (original, patched))
        hit = np.zeros(len(a), dtype=bool)
        hit[(y >> (mip+2)) * ((level.width+3)//4) + (x >> (mip+2))] = True
        if not np.array_equal(a[~hit], b[~hit]):
            raise ValueError(f"Untouched block drift at mip {mip}")
        checked = 0
        if stride == 16 and not normal:
            frozen = np.ones(len(a), bool)
            if alpha_mask is not None:
                frozen[(ay >> (mip+2)) * ((level.width+3)//4) + (ax >> (mip+2))] = False
            if not np.array_equal(a[frozen, :8], b[frozen, :8]):
                raise ValueError(f"BC3 alpha drift at mip {mip}")
            checked = int(frozen.sum())
        stats.append({"mip": mip, "untouched_verified": int((~hit).sum()),
                      "alpha_verified": checked,
                      "changed": int((a != b).any(axis=1).sum())})
    return stats


def mip_strip(layout, payload):
    """Decode each stored level independently, left to right at native size."""
    levels = list(layout.levels())[:4]
    strip = Image.new("RGB", (sum(level.width for level in levels), layout.height), "#23252b")
    x = 0
    for level in levels:
        one = Layout(level.width, level.height, layout.format, 1, layout.srgb)
        strip.paste(one.preview(payload[level.span]).convert("RGB"), (x, 0))
        x += level.width
    return strip


def compose(base, name, regions, approved, pending, fonts):
    canvas = base.copy()
    coverage = Image.new("L", base.size)
    applied = {}
    for region in regions:
        if name != region["source_texture"] and name not in region.get("shared_targets", {}):
            continue
        key = region["crop_id"]
        if key in approved and key not in pending:
            with Image.open(approved[key]) as crop:
                if crop.format != "PNG" or crop.convert("RGBA").getchannel("A").getextrema() != (255, 255):
                    raise ValueError(f"Expected an opaque PNG: {key}")
                edit = crop.convert("RGB")
            applied[key] = AI
        elif region["track"] == TYPE:
            edit = render(base, region, fonts)
            applied[key] = TYPE
        else:
            continue
        previous = canvas
        canvas, mask = composite(canvas, region, edit, name)
        if key == "ratcola_brand":
            canvas.paste(recycle_badge(base, region, fonts), tuple(region["edit_boxes"][2]))
        if ImageChops.difference(previous, canvas).getbbox() is None:
            raise ValueError(f"No effective edit for {key} on {name}")
        coverage = ImageChops.lighter(coverage, mask)
    changed = np.any(np.asarray(canvas) != np.asarray(base), axis=2)
    if np.any(changed & (np.asarray(coverage) == 0)):
        raise ValueError(f"Out-of-mask drift: {name}")
    mask = Image.fromarray(changed)
    return canvas, mask, applied


def build(folder, *, require_complete=False, compare_sj6=False):
    specs = read_specs()
    manifest = json.loads((folder / "manifest.passthrough.json").read_bytes())
    schema = json.loads((ROOT / "schemas/runtime.schema.json").read_bytes())
    validate(manifest, schema)
    names = [t["name"] for t in manifest["textures"]]
    if manifest["mode"] != "passthrough" or sorted(names) != sorted(
            name for group in specs["textures"].values() for name in group):
        raise ValueError("Unexpected packaging texture set")
    manifest["mode"] = "localized"
    regions = specs["regions"]
    approved = {r["crop_id"]: folder / "crops_out" / (r["crop_id"] + ".png")
                for r in regions if r["track"] == AI or (compare_sj6 and r.get("export_comparison"))}
    pending = [key for key, path in approved.items() if not path.is_file()]
    if pending and require_complete:
        raise ValueError("Missing approvals: " + ", ".join(pending))
    fonts = font_paths(folder / "available_korean_fonts.json")
    report = {"pending": pending, "fonts": fonts, "textures": {}}
    dest = folder / "localized"
    dest.mkdir(exist_ok=True)
    (folder / "qa_mips").mkdir(exist_ok=True)
    for entry in manifest["textures"]:
        name = entry["name"]
        layout = Layout.from_texture(entry)
        source = folder / "originals" / (name + ".dds")
        dds = source.read_bytes()
        original = dds[128:]
        if layout.dds(original) != dds or sha256(original).hexdigest() != entry["originalSha256"]:
            raise ValueError(f"Unexpected original DDS: {source}")
        base = layout.preview(original).convert("RGB")
        with Image.open(source.with_suffix(".rgb.png")) as preview:
            if preview.size != base.size or preview.convert("RGB").tobytes() != base.tobytes():
                raise ValueError(f"Stale original preview: {name}")
        canvas, mask, applied = compose(base, name, regions, approved, pending, fonts)
        payload = patch_rgb(layout, original, canvas, mask)
        path = dest / (name + ".dds")
        path.write_bytes(layout.dds(payload))
        disk = path.read_bytes()
        if disk != layout.dds(payload):
            raise ValueError(f"DDS readback mismatch: {name}")
        stats = verify(layout, original, disk[128:], mask)
        report["textures"][name] = {"applied": applied, "levels": stats}
        mask.save(path.with_suffix(".mask.png"))
        decoded = layout.preview(disk[128:]).convert("RGB")
        for region in regions:
            target = region if region["source_texture"] == name else region.get("shared_targets", {}).get(name)
            if target:
                for box in target["keep_regions"]:
                    if base.crop(box).tobytes() != decoded.crop(box).tobytes():
                        raise ValueError(f"Protected pixels changed: {name} {box}")
        decoded.save(path.with_suffix(".rgb.png"))
        mip_strip(layout, disk[128:]).save(folder / "qa_mips" / f"{name}_mips.png")
        pair = Image.new("RGB", (base.width * 2, base.height))
        pair.paste(base)
        pair.paste(decoded, (base.width, 0))
        pair.save(dest / f"{name}_compare.png")
        entry.update(file="localized/" + path.name, payloadSha256=sha256(payload).hexdigest())
        print(name, layout.format, len(stats), "mips verified", ", ".join(applied) or "(unchanged)")
    if not pending:
        qa = folder / "pbr_qa"
        qa.mkdir(exist_ok=True)
        for entry, original in sync_maps.extract(folder):
            name = entry["name"]
            layout = Layout.from_texture(entry)
            payload, mask, measurements = sync_maps.synthesize(folder, entry, original, regions)
            path = folder / entry["file"]
            path.write_bytes(layout.dds(payload))
            disk = path.read_bytes()
            if disk != layout.dds(payload):
                raise ValueError(f"DDS readback mismatch: {name}")
            stats = verify(layout, original, disk[128:], mask, normal=name == sync_maps.NORMAL)
            decoded = layout.preview(disk[128:])
            mask.save(path.with_suffix(".mask.png"))
            decoded.convert("RGB").save(path.with_suffix(".rgb.png"))
            mip_strip(layout, payload).save(folder / "qa_mips" / f"{name}_mips.png")
            pair = sync_maps.comparison(name, layout.preview(original), decoded)
            pair.save(qa / f"{name}_compare.png")
            entry["payloadSha256"] = sha256(payload).hexdigest()
            manifest["textures"].append(entry)
            report["textures"][name] = {"levels": stats, "measurements": measurements}
            print(name, layout.format, len(stats), "mips verified", entry["bindings"][0]["property"])
    validate(manifest, schema)
    write_json(folder / "manifest.localized.json", manifest)
    write_json(folder / "verification.localized.json", report)
    print("Pending:", ", ".join(pending) or "none")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-complete", action="store_true", help="Require every Track A approval")
    parser.add_argument("--compare-sj6", action="store_true", help="Use approved SJ6 PNG instead of type")
    build(output_dir("phase1"), **vars(parser.parse_args()))
