"""Export upright editing PNGs or composite approved PNGs in atlas coordinates."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.output import output_dir, write_json

ROOT = Path(__file__).resolve().parents[2]
LOCALIZATION = ROOT / "localization"
AI = "track_a_ai"
TYPE = "track_b_typography"


def read_specs():
    return json.loads((LOCALIZATION / "specs/phase1_specs.json").read_bytes())


def rotate(image, clockwise):
    if clockwise % 90:
        raise ValueError("Only quarter turns are lossless")
    turns = clockwise // 90 % 4
    return image.copy() if not turns else image.transpose(
        (None, Image.Transpose.ROTATE_270, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_90)[turns])


def check_box(box, size):
    x, y, r, b = box
    if not (0 <= x < r <= size[0] and 0 <= y < b <= size[1]):
        raise ValueError(f"Invalid box {box} in {size}")


def upright(image, region):
    check_box(region["box"], image.size)
    return rotate(image.crop(tuple(region["box"])), region["rotate_to_upright_deg"])


def upright_boxes(region):
    """Convert atlas edit bounds to the pixels seen by the image editor."""
    x, y, right, bottom = region["box"]
    scale = region.get("scale", 1)
    result = []
    for left, top, r, b in region["edit_boxes"]:
        bounds = left-x, top-y, r-x, b-y
        width, height = right-x, bottom-y
        for _ in range(region["rotate_to_upright_deg"] // 90 % 4):
            l, t, u, v = bounds
            bounds = height-v, l, height-t, u
            width, height = height, width
        result.append([v*scale for v in bounds])
    return result


def export(folder):
    specs = read_specs()
    glossary = json.loads((LOCALIZATION / "glossary/phase1_glossary.json").read_bytes())
    crops = []
    dest = folder / "crops_in"
    dest.mkdir(parents=True, exist_ok=True)
    (folder / "crops_out").mkdir(exist_ok=True)
    for region in specs["regions"]:
        if region["track"] != AI and not region.get("export_comparison"):
            continue
        source = region["source_texture"]
        with Image.open(folder / "originals" / f"{source}.rgb.png") as image:
            crop = upright(image.convert("RGB"), region)
        native = crop.size
        scale = region.get("scale", 1)
        if scale != 1:
            crop = crop.resize(tuple(n * scale for n in native), Image.Resampling.LANCZOS)
        file = region["crop_id"] + ".png"
        crop.save(dest / file)
        boxes = upright_boxes(region)
        prompt = ("Edit only printed or embossed text. Return the same full crop, orientation, "
                  "palette and framing. " + region["policy"]
                  + f"\nFit replacements within the existing text areas. In this {crop.width}x{crop.height}"
                  + f" image the editable bounds [left, top, right, bottom] are {boxes}."
                  + "\nSource labels: " + " | ".join(region["source_text"]) + "\nExact target copy:\n"
                  + "\n".join(region["target_text"]) + "\n" + " ".join(glossary["keep"]))
        crops.append({**region, "file": file, "native_upright": native, "width": crop.width,
                      "height": crop.height, "upright_edit_boxes": boxes, "prompt": prompt})
        print(f"{file} {crop.width}x{crop.height}")
    write_json(dest / "crops_manifest.json", {"coordinates": specs["coordinates"], "crops": crops})


def restore(edit, region):
    x, y, r, b = region["box"]
    patch = rotate(edit.convert("RGB"), -region["rotate_to_upright_deg"])
    return patch.resize((r - x, b - y), Image.Resampling.LANCZOS)


def piece_mask(region, i, box, shared):
    x, y, r, b = box
    rim = region.get("rim")
    if not rim or i != rim["piece"]:
        return Image.new("L", (r - x, b - y), 255)
    prefix = "small_" if shared else ""
    cx, cy = rim[prefix + "center"]
    rx, ry = rim[prefix + "radii"]
    yy, xx = np.ogrid[y:b, x:r]
    d = np.hypot((xx - cx) / rx, (yy - cy) / ry)
    offset = (d - 1) * ry
    outer = rim[prefix + "outer_limit"] + rim[prefix + "side_extra"]*((xx-cx)/rx)**2
    inside = (offset >= -rim[prefix + "half_width"]) & (offset <= outer)
    return Image.fromarray(inside.astype("uint8") * 255)


def curved_print(patch, rim, dst, shared):
    """Sample the generated inscription along each atlas's own ellipse."""
    prefix = "small_" if shared else ""
    cx, cy = rim[prefix + "center"]
    rx, ry = rim[prefix + "radii"]
    l, t, r, b = dst
    y, x = np.mgrid[t:b, l:r]
    x, y = (x-cx)/rx, (y-cy)/ry
    radius = np.maximum(np.hypot(x, y), 1e-5)
    # The lettering spans roughly -16..+5 px relative to the original rim.
    inner = rim[prefix + "half_width"]
    outer = rim[prefix + "outer_limit"] + rim[prefix + "side_extra"]*x**2
    offset = 2*((radius-1)*ry + inner)/(inner+outer) - 1
    # Stop sampling before the metallic border above the central inscription.
    sample = -19 + (23+3*x**2)*(offset+1)/2
    scale = (1 + sample/rim["radii"][1]) / radius
    u = rim["center"][0] + rim["radii"][0]*x*scale
    v = rim["center"][1] + rim["radii"][1]*y*scale
    return Image.fromarray(cv2.remap(np.asarray(patch), u.astype("f"), v.astype("f"), cv2.INTER_CUBIC))


def gold_print(base, tile, mask):
    """Replace gold pigment while preserving each atlas's black enamel."""
    rgb = np.asarray(base)
    old = rgb.astype(np.int16)
    gold = (old[:, :, 0] - old[:, :, 2] > 14) & (np.asarray(mask) > 0)
    marks = cv2.dilate(gold.astype("uint8"), np.ones((3, 3), np.uint8))
    plate = cv2.inpaint(rgb, marks, 3, cv2.INPAINT_NS)
    ink = np.asarray(tile).astype(np.float32)
    opacity = np.clip((ink[:, :, 0]-ink[:, :, 2]-8)/22, 0, 1)[:, :, None]
    return Image.fromarray(np.rint(plate*(1-opacity) + ink*opacity).astype(np.uint8))


def composite(canvas, region, edit, texture, feather=2):
    """Paste only inside the union of permitted pieces, subtracting all protected blocks."""
    shared = texture != region["source_texture"]
    mapping = region["shared_targets"][texture] if shared else region
    boxes = mapping["boxes"] if shared else region["edit_boxes"]
    x, y, r, b = region["box"]
    patch = restore(edit, region)
    layer = canvas.copy()
    allowed = Image.new("L", canvas.size)
    for i, (src, dst) in enumerate(zip(region["edit_boxes"], boxes, strict=True)):
        check_box(dst, canvas.size)
        local = (src[0]-x, src[1]-y, src[2]-x, src[3]-y)
        check_box(local, (r-x, b-y))
        tile = patch.crop(local)
        mask = piece_mask(region, i, dst, shared)
        if i == region.get("rim", {}).get("piece"):
            tile = curved_print(patch, region["rim"], dst, shared)
        elif shared:
            tile = tile.resize(mask.size, Image.Resampling.LANCZOS)
        if i in region.get("gold_print", []):
            tile = gold_print(canvas.crop(dst), tile, mask)
        layer.paste(tile, tuple(dst), mask)
        allowed.paste(255, tuple(dst), mask)
    if "print_polygons" in region:
        # Restrict the front artwork to the calligraphy (including the old
        # ascender), oval and printed area of the ribbon in crop coordinates.
        stencil = Image.new("L", canvas.size)
        draw = ImageDraw.Draw(stencil)
        for polygon in region["print_polygons"]:
            draw.polygon([(x+u, y+v) for u, v in polygon], fill=255)
        # At the scarf the old calligraphic loop crosses the fabric. Remove
        # only its dark stroke and antialiasing, retaining the green pattern.
        overlap = (x+85, y+17, x+165, y+57)
        ink = np.asarray(canvas.crop(overlap).convert("L")) < 53
        stroke = cv2.dilate(ink.astype("uint8"), np.ones((5, 5), "uint8"))
        stencil.paste(0, overlap, Image.fromarray(stroke == 0))
        allowed = Image.composite(allowed, Image.new("L", canvas.size), stencil)
    for left, top, right, bottom in mapping["keep_regions"]:
        check_box([left, top, right, bottom], canvas.size)
        allowed.paste(0, (left//4*4, top//4*4, (right+3)//4*4, (bottom+3)//4*4))
    if feather:
        # Feather inwards only so the soft transition stays inside the mask.
        distance = cv2.distanceTransform(np.asarray(allowed), cv2.DIST_L2, 5)
        allowed = Image.fromarray(np.uint8(np.minimum(1, distance / feather) * 255))
    return Image.composite(layer, canvas, allowed), allowed


if __name__ == "__main__":
    export(output_dir("phase1"))
