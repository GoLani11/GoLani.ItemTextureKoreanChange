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
from tools.phase2 import bugfix, build_meds, med_renderer, qa_food_a, qa_meds, surfaces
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


def focused(folder, *, sheets=True):
    """Replay only the five live reports. Keep this separate from the package gate."""
    manifest = read(folder / "manifest.localized.json")
    entries = {e["name"]: e for e in manifest["textures"] if e["name"] in bugfix.TARGETS}
    results = {}
    for item, layout, raw, expected, mask, alpha, depths, spec in bugfix.render(folder):
        name = item["name"]
        actual = entries[name]
        require(actual == dict(item, payloadSha256=actual["payloadSha256"]), f"Binding drift: {name}")
        path = folder / item["file"]
        data = payload(path, layout, actual["payloadSha256"])
        require(data == expected and data != raw, f"Incorrect chain: {name}")
        normal = item["bindings"][0]["property"] == "_BumpMap"
        require((alpha is not None) == (name in surfaces.ALPHA), f"Alpha permission: {name}")
        if name != surfaces.PILLS+"diff":
            check_png(path.with_suffix(".mask.png"), mask)
            decoded = build_meds.preview(layout, data, item["bindings"][0]["property"])
            check_png(path.with_suffix(".rgb.png"), decoded)
        if alpha is not None:
            check_png(path.with_suffix(".alpha.mask.png"), alpha)
        levels = verify(layout, raw, data, mask, normal=normal, alpha_mask=alpha)
        before, after = (layout.preview(buf) for buf in (raw, data))
        changed = np.any(np.asarray(before) != np.asarray(after), axis=2)
        frozen = ~np.asarray(mask).reshape(layout.height//4, 4, -1, 4).any((1, 3))
        frozen = frozen.repeat(4, 0).repeat(4, 1)
        require(changed.any() and not changed[frozen].any(), f"Protected pixel drift: {name}")
        keep = 0
        if "panels" in spec:
            scale = layout.width / (1024 if name.startswith(surfaces.AI) else 2048)
            for p in spec["panels"]:
                panel = med_renderer.panel(Image.fromarray(changed), p, scale)
                for box in p["protect"]:
                    require(not panel.crop(tuple(round(v*scale) for v in box)).getbbox(),
                            f"Protected artwork: {name} {box}")
                    keep += 1
        else:
            scale = 2 if name.startswith(surfaces.GAL) else 1
            for box in spec.get("protect", spec.get("keep_regions", [])):
                require(not changed[surfaces.region(box, scale)].any(), f"Protected artwork: {name} {box}")
                keep += 1
        for m in depths:
            require(abs(m["decoded"]/m["source"]-1) < .01, f"Relief depth: {name} {m}")
        results[name] = dict(format=layout.format, payload_bytes=len(data), levels=levels,
                             keep_regions=keep, protected_pixels=int(frozen.sum()),
                             protected_differences=0, syncAlpha=alpha is not None, relief=depths)
    require(results.keys() == set(bugfix.TARGETS), "Missing correction")
    levels = [v for t in results.values() for v in t["levels"]]
    totals = dict(textures=len(results), mips=len(levels),
                  bindings=sum(len(e["bindings"]) for e in entries.values()),
                  alpha_synced=sum(t["syncAlpha"] for t in results.values()))
    for key in ("untouched_verified", "alpha_verified", "changed"):
        totals[key] = sum(v[key] for v in levels)
    for key in ("protected_pixels", "protected_differences", "keep_regions", "payload_bytes"):
        totals[key] = sum(t[key] for t in results.values())
    if sheets:
        from tools.phase2.bugfix_sheets import comparisons
        comparisons(folder, manifest)
        write_json(folder / "qa_bugfix.json", dict(status="pass", totals=totals, textures=results))
        print("PASS", totals)
    return results


def check(folder, *, sheets=True):
    phase1 = folder.parent / "phase1"
    inventory = read(folder / "tier1_inventory.json")
    for t in inventory["textures"].values():
        if t["name"] in MAPS.values():
            payload(folder / "originals" / (t["name"]+".dds"), Layout.from_texture(t), t["sha256"])
    result = qa_gate.check(phase1, sheets=sheets)
    previous = read(phase1 / "manifest.localized.json")
    merged = read(folder / "manifest.localized.json")
    validate(merged, read(ROOT / "schemas/runtime.schema.json"))
    entries = merged["textures"]
    ids = {b["templateId"] for t in entries for b in t["bindings"]}
    # Both stew sizes have their own runtime ID, but form one requested product group.
    require(merged["mode"] == "localized" and len(entries) == 140 and len(ids) == 85,
            "Unexpected merged counts or mode")
    require([t["name"] for t in entries[135:]] == list(bugfix.EXTRA), "Missing PBR extension")
    for actual, old in zip(entries[:17], previous["textures"], strict=True):
        if old["name"] in bugfix.ANALGIN:
            require(actual["name"] == old["name"], "Analgin entry moved")
        else:
            require(actual == old, "Phase 1 metadata drift")
    files = {t["file"] for t in entries}
    require(len(files) == len(entries) and files == {p.relative_to(folder).as_posix()
            for p in (folder / "localized").rglob("*.dds")}, "Unexpected DDS set")
    for t in previous["textures"]:
        if t["name"] == surfaces.PILLS+"gloss":
            continue  # Replayed below against its Phase 1 source and approved lettering.
        require((phase1 / t["file"]).read_bytes() == (folder / t["file"]).read_bytes(),
                f"Changed Phase 1 file: {t['name']}")
    fonts = faces(phase1)
    items = []
    for t, (expected, specs, audit) in zip(entries[17:36], batch(folder), strict=True):
        require(t == dict(expected, payloadSha256=t["payloadSha256"]), "Injector metadata drift")
        info, pairs = inspect(folder, t, specs, audit, fonts)
        result["textures"][t["name"]] = info
        items.append((t["name"], pairs))
        if sheets and t["name"] == "stimulator_trimadol_d":
            before, after = pairs[0]
            zoom = Image.new("RGB", (before.width*6, before.height*12))
            for j, im in enumerate((before, after)):
                zoom.paste(im.resize((zoom.width, zoom.height//2), Image.Resampling.NEAREST),
                           (0, j*zoom.height//2))
            zoom.save(folder / "qa_trimadol_fix.png")
    textures = result["textures"]
    textures.update(qa_meds.inspect(folder, entries[36:67], sheets=sheets))
    textures.update(qa_food_a.inspect(folder, entries[67:107], sheets=sheets))
    textures.update(qa_food_a.inspect(folder, entries[107:135], illustrated=True, sheets=sheets))
    textures.update(focused(folder, sheets=False))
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
    if sheets:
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
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bugfix", action="store_true", help="Replay just the five live corrections")
    (focused if parser.parse_args().bugfix else gate)(output_dir("phase2"))
