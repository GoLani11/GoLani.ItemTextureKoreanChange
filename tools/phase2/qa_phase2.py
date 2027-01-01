"""Replay the complete local build including medical and food surfaces."""
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np
from PIL import Image, ImageDraw

from tools.compositing.crop_manager import ROOT, upright
from tools.compression import patch_rgb
from tools.output import output_dir, write_json
from tools.phase1_build import verify
from tools.extraction import Layout
from tools.phase2.build_stims import MAPS, batch, original
from tools.phase2 import qa_food_a, qa_meds
from tools.phase2.sheets import font
from tools.phase2.stim_renderer import compose, faces, permissions
from tools.verification import qa_gate
from tools.verification.qa_gate import check_png, payload, read, require
from jsonschema import validate


def inspect(folder, entry, specs, audit, fonts):
    name = entry["name"]
    layout, raw, base = original(folder, entry, specs, audit)
    path = folder / entry["file"]
    data = payload(path, layout, entry["payloadSha256"])
    canvas, mask = compose(base, specs, fonts)
    check_png(path.with_suffix(".mask.png"), mask)
    stats = verify(layout, raw, data, mask)
    require(raw != data and patch_rgb(layout, raw, canvas, mask) == data, f"Wrong mip edits: {name}")
    decoded = layout.preview(data).convert("RGB")
    check_png(path.with_suffix(".rgb.png"), decoded)
    # Protect all blocks outside the specified print zones, including the rest
    # of the syringe body. The finer actual pixel mask is checked above.
    permitted = np.asarray(permissions(base.size, specs))
    footprint = permitted.reshape(256, 4, 256, 4).any(axis=(1, 3))
    protected = ~footprint.repeat(4, 0).repeat(4, 1)
    diff = np.any(np.asarray(base) != np.asarray(decoded), axis=2)
    require(not (diff & protected).any(), f"Out-of-zone pixels: {name}")
    pairs = []
    for spec in specs:
        for x, y, r, b in spec["keep_regions"]:
            require(not diff[y:b, x:r].any(), f"Protected pixels: {name} at {x}, {y}")
        before, after = (upright(im, spec) for im in (base, decoded))
        for x, y, r, b, *_ in spec["typesetting"]:
            require(before.crop((x,y,r,b)).tobytes() != after.crop((x,y,r,b)).tobytes(),
                    f"Missing line: {name} at {x}, {y}")
        pairs.append((before, after))
    return dict(format=layout.format, payload_bytes=len(data), levels=stats,
                keep_regions=sum(len(s["keep_regions"]) for s in specs),
                protected_pixels=int(protected.sum()), protected_differences=0), pairs


def comparisons(folder, items):
    """Six vertical pairs followed by four short pairs, then nine wide pairs."""
    tall = [i for i in items if i[1][0][0].height > i[1][0][0].width]
    wide = [i for i in items if i not in tall]
    require(len(tall) == 6 and len(wide) == 13, "Unexpected sheet layout")
    pages = [[tall[:3], tall[3:]] + [[i] for i in wide[:4]], [[i] for i in wide[4:]]]
    for index, rows in enumerate(pages, 1):
        heights = [max(sum(im.height*4+12 for im, _ in pairs) for _, pairs in row)+120 for row in rows]
        page = Image.new("RGB", (4920, sum(heights)+135), "#101722")
        draw = ImageDraw.Draw(page)
        draw.text((38, 28), f"INJECTORS    /    {index:02}     +     4x native pixels",
                  font=font(54), fill="#eaf2f4")
        y = 123
        for row, height in zip(rows, heights, strict=True):
            width = page.width // len(row)
            for col, (name, pairs) in enumerate(row):
                left = col*width
                draw.rounded_rectangle((left+12, y, left+width-12, y+height-18), 14, "#212c3c")
                draw.text((left+35, y+12), name, font=font(33), fill="white")
                for side, tag in enumerate(("ORIGINAL", "DECODED DDS")):
                    center = left + width*(2*side+1)//4
                    draw.text((center, y+60), tag, font=font(27), anchor="ma", fill="#72dacf")
                    top = y+92
                    for pair in pairs:
                        image = pair[side]
                        zoom = image.resize((image.width*4, image.height*4), Image.Resampling.NEAREST)
                        page.paste(zoom, (center-zoom.width//2, top))
                        top += zoom.height+12
            y += height
        page.save(folder / f"qa_stims_compare_{index}.png", compress_level=3)


def check(folder):
    phase1 = folder.parent / "phase1"
    inventory = read(folder / "tier1_inventory.json")
    for t in inventory["textures"].values():
        if t["name"] in MAPS.values():
            payload(folder / "originals" / (t["name"]+".dds"), Layout.from_texture(t), t["sha256"])
    result = qa_gate.check(phase1)
    previous = read(phase1 / "manifest.localized.json")
    merged = read(folder / "manifest.localized.json")
    validate(merged, read(ROOT / "schemas/runtime.schema.json"))
    entries = merged["textures"]
    ids = {b["templateId"] for t in entries for b in t["bindings"]}
    # Both stew sizes have their own runtime ID, but form one requested product group.
    require(merged["mode"] == "localized" and len(entries) == 135 and len(ids) == 85,
            "Unexpected merged counts or mode")
    require(entries[:17] == previous["textures"], "Phase 1 metadata drift")
    files = {t["file"] for t in entries}
    require(len(files) == len(entries) and files == {p.relative_to(folder).as_posix()
            for p in (folder / "localized").rglob("*.dds")}, "Unexpected DDS set")
    for t in previous["textures"]:
        require((phase1 / t["file"]).read_bytes() == (folder / t["file"]).read_bytes(),
                f"Changed Phase 1 file: {t['name']}")
    fonts = faces(phase1)
    items = []
    for t, (expected, specs, audit) in zip(entries[17:36], batch(folder), strict=True):
        require(t == dict(expected, payloadSha256=t["payloadSha256"]), "Injector metadata drift")
        info, pairs = inspect(folder, t, specs, audit, fonts)
        result["textures"][t["name"]] = info
        items.append((t["name"], pairs))
        if t["name"] == "stimulator_trimadol_d":
            before, after = pairs[0]
            zoom = Image.new("RGB", (before.width*6, before.height*12))
            for j, im in enumerate((before, after)):
                zoom.paste(im.resize((zoom.width, zoom.height//2), Image.Resampling.NEAREST),
                           (0, j*zoom.height//2))
            zoom.save(folder / "qa_trimadol_fix.png")
    textures = result["textures"]
    textures.update(qa_meds.inspect(folder, entries[36:67]))
    textures.update(qa_food_a.inspect(folder, entries[67:107]))
    textures.update(qa_food_a.inspect(folder, entries[107:], illustrated=True))
    levels = [level for info in textures.values() for level in info["levels"]]
    require(len(textures) == len(entries) and len(levels) == sum(t["mipCount"] for t in entries),
            "Incomplete merged mip set")
    totals = result["totals"]
    totals.update(items=len(ids), product_groups=len(ids)-1, textures=len(textures), mips=len(levels),
                  bindings=sum(len(t["bindings"]) for t in entries))
    for field in ("untouched_verified", "alpha_verified", "changed"):
        totals[field] = sum(level[field] for level in levels)
    for field in ("protected_pixels", "protected_differences", "keep_regions", "payload_bytes"):
        totals[field] = sum(info.get(field, 0) for info in textures.values())
    comparisons(folder, items)
    return result


def gate(folder):
    path = folder / "qa_report.json"
    try:
        result = check(folder)
    except Exception as exc:
        write_json(path, {"status": "fail", "error": str(exc)})
        raise
    write_json(path, result)
    print("PASS", result["totals"])
    return result


if __name__ == "__main__":
    gate(output_dir("phase2"))
