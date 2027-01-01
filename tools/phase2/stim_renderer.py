"""Upright Track B print layers for the injector atlas."""
from pathlib import Path
from zlib import crc32

import cv2
import numpy as np
from PIL import Image, ImageDraw

from tools.compositing.crop_manager import check_box, rotate, upright, upright_boxes
from tools.typography.renderer import SS, font, font_paths

INKS = {
    "black": (23, 21, 24), "white": (240, 235, 225), "ivory": (214, 210, 205),
    "red": (158, 21, 31), "blue": (23, 56, 123), "pen": (9, 38, 122),
    "navy": (39, 39, 65), "pink": (195, 37, 88), "orange": (167, 58, 6),
    "green": (76, 136, 21), "ocean": (10, 81, 132),
}


def faces(folder):
    fonts = font_paths(folder / "available_korean_fonts.json")
    directory = Path(fonts["bold"]).parent
    fonts.update(pen=str(directory / "HMFMPYUN.TTF"), heavy=str(directory / "H2HDRM.TTF"))
    return fonts


def permissions(size, regions):
    """Freeze complete BC blocks around all keep rectangles, including other panels."""
    editable, frozen = (Image.new("1", size) for _ in range(2))
    for region in regions:
        l, t, u, v = region["box"]
        check_box(region["box"], size)
        for x, y, r, b in region["edit_boxes"]:
            check_box((x-l, y-t, r-l, b-t), (u-l, v-t))
            editable.paste(1, (x, y, r, b))
        for box in region["keep_regions"]:
            check_box(box, size)
            x, y, r, b = box
            frozen.paste(1, (x & ~3, y & ~3, (r+3) & ~3, (b+3) & ~3))
    editable.paste(0, (0, 0, *size), frozen)
    return editable


def clean(rgb, region, rng):
    """Identify pigment locally. Extend paper and barrel texture through print."""
    src = rgb.astype(np.float32)
    r, g, b = src.transpose(2, 0, 1)
    gray = cv2.cvtColor(src, cv2.COLOR_RGB2GRAY)
    panel = region.get("plate", "paper")
    marks = np.zeros(gray.shape, np.uint8)
    stripes = []
    for i, (x, y, u, v) in enumerate(upright_boxes(region)):
        stock = region.get("plate_overrides", {}).get(str(i), panel)
        if stock in ("coral", "gold", "teal", "ocean"):
            stripes.append((x, y, u, v, stock))
        ink = {
            "paper": (gray < 192) | (src.max(2)-src.min(2) > 25),
            "aged": gray < 165, "ink": (r < 150) | (b-r > 17),
            "dark": gray > 54, "gold": g < 115, "purple": gray > 77,
            "teal": r > 62, "ocean": r > 53, "coral": g > 95,
            "barrel": (b > 88) & (r-b < 65), "scarlet": r < 103,
        }[stock]
        marks[y:v, x:u] |= ink[y:v, x:u]
    if panel == "barrel":
        # The original white print has a dark halo throughout its BC blocks.
        # Include the halo in the repair, without authorizing any extra pixels.
        marks = cv2.dilate(marks, np.ones((9, 9), np.uint8))
    else:
        marks = cv2.dilate(marks, np.ones((3, 3), np.uint8))
    repaired = cv2.inpaint(rgb, marks, 4, cv2.INPAINT_NS).astype(np.float32)
    if panel == "barrel":
        # Carry vertical barrel seams and scuffs through the old lettering.
        for x, y, u, v in upright_boxes(region):
            sample = src[y-(v-y):y, x:u] if y >= v-y else src[v:v+(v-y), x:u]
            if len(sample) == v-y and np.percentile(sample[:, :, 2], 98) < 100:
                repaired[y:v, x:u] = .7*sample[::-1] + .3*repaired[y:v, x:u]
    # Thin colored stripes have no clean paper above or below the lettering.
    # Sample their own unprinted pigment so adjacent inks cannot bleed in.
    for x, y, u, v, stock in stripes:
        patch = src[y:v, x:u]
        samples = patch[marks[y:v, x:u] == 0]
        if len(samples):
            repaired[y:v, x:u] = np.median(samples, axis=0)
    grain = {"barrel": 1.9, "aged": 2.3, "scarlet": 4.0, "dark": .55}.get(panel, 1.4)
    noise = rng.normal(size=gray.shape).astype(np.float32)
    texture = noise + .7 * cv2.GaussianBlur(noise, (3, 5), .7, sigmaY=1.3)
    fill = repaired * .8 + cv2.GaussianBlur(repaired, (0, 0), 1.4) * .2
    return np.where(marks[:, :, None] > 0, fill + (texture*grain)[:, :, None], src)


def glyphs(text, face, width, height, pen):
    # Fit actual glyph bounds, excluding variable ascender padding.
    mask = Image.new("L", (int(face.getlength(text))+32, face.size*2))
    ImageDraw.Draw(mask).text((8, 0), text, font=face, fill=255)
    mask = mask.crop(mask.getbbox()).resize((width*SS, height*SS), Image.Resampling.LANCZOS)
    if pen:
        w, h = mask.size
        mask = mask.transform((w, h), Image.Transform.AFFINE,
                              (1 + .22*h/w, .22, -.22*h, -.035, 1 + .035*w/h, 0),
                              resample=Image.Resampling.BICUBIC)
    return mask


def render(panel, allowed, spec, fonts):
    rng = np.random.default_rng(crc32(spec["crop_id"].encode()))
    plate = clean(np.asarray(panel), spec, rng)
    light = cv2.cvtColor(plate, cv2.COLOR_RGB2GRAY)
    detail = light - cv2.GaussianBlur(light, (0, 0), 1.25)
    strength = 1.7 if spec.get("plate") in ("barrel", "aged") else .55
    wear = strength * (rng.beta(.55, 22, light.shape) + np.clip((abs(detail)-5)/70, 0, .3)
                       + .35*(rng.random(light.shape) < .004))
    layers = {}

    def layer(color):
        if color not in layers:
            layers[color] = Image.new("L", (panel.width*SS, panel.height*SS))
        return layers[color]

    for x, y, r, b, ink in spec.get("rules", []):
        ImageDraw.Draw(layer(ink)).rectangle((x*SS, y*SS, r*SS-1, b*SS-1), outline=255, width=SS)
    for text, (x, y, r, b, ink, style) in zip(spec["target_text"], spec["typesetting"], strict=True):
        check_box((x, y, r, b), panel.size)
        mask = glyphs(text, font(fonts[style], max(24, b-y)), r-x, b-y, style == "pen")
        layer(ink).paste(mask, (x*SS, y*SS))
        if not np.asarray(allowed.crop((x, y, r, b))).all():
            raise ValueError(f"Blocked print on {spec['crop_id']}: {text}")
    for ink, mask in layers.items():
        opacity = np.asarray(mask.resize(panel.size, Image.Resampling.LANCZOS)) / 255
        alpha = (opacity * (1-wear))[:, :, None]
        pigment = INKS[ink] + detail.clip(-28, 28)[:, :, None] * .55
        plate = plate*(1-alpha) + pigment*alpha
    return Image.fromarray(np.rint(plate.clip(0, 255)).astype(np.uint8))


def compose(base, regions, fonts):
    allowed = permissions(base.size, regions)
    canvas = base.copy()
    for region in regions:
        panel = upright(base, region)
        mask = upright(allowed, region)
        edit = render(panel, mask, region, fonts)
        panel.paste(edit, mask=mask)
        canvas.paste(rotate(panel, -region["rotate_to_upright_deg"]), tuple(region["box"]))
    changed = np.any(np.asarray(base) != np.asarray(canvas), axis=2)
    if not changed.any() or (changed & ~np.asarray(allowed)).any():
        raise ValueError("Empty or out-of-mask print")
    return canvas, Image.fromarray(changed)
