"""Track B medical print. All coordinates inside a panel are upright and half-open."""
from zlib import crc32

import cv2
import numpy as np
from PIL import Image

from tools.compositing.crop_manager import check_box
from tools.phase2.stim_renderer import glyphs
from tools.typography.renderer import SS, font

INK = {
    "black": (15, 12, 14), "purple": (50, 9, 68), "green": (25, 38, 21),
    "red": (215, 25, 30), "cyan": (2, 39, 51), "rose": (103, 29, 57),
    "white": (159, 151, 142), "ivory": (241, 233, 220), "shadow": (13, 13, 14),
    "blue": (55, 67, 101), "gold": (191, 146, 37), "rust": (136, 56, 21),
    "banner": (119, 53, 26), "faint": (39, 36, 39), "nylon": (193, 184, 170), "cross": (218, 49, 71),
    "card": (46, 40, 34), "camo": (37, 34, 37), "foil": (182, 139, 42),
    "foilback": (148, 113, 27), "strap": (10, 8, 16), "cms": (233, 222, 216),
    "ifak": (38, 40, 47), "salewa": (157, 139, 139), "patch": (216, 200, 169),
    "resin": (57, 52, 47), "rubber": (242, 242, 241)
}
DEFAULT = dict(paper="black", blue="nylon", car="white", orange="nylon",
               contents="nylon", brown="nylon", balm="black")
# Translation in upright pixels to unprinted samples on the same material.
DONOR = dict(car=(0, 60), cms=(0, -244), ifak=(0, -43), salewa=(0, 160),
             strap=(0, 0), contents=(0, 0), orange=(0, 0), brown=(0, 0))


def panel(image, spec, scale=1, offset=(0, 0)):
    x, y, r, b = spec["box"]
    dx, dy = offset
    if spec["ccw"] == 90:
        dx, dy = -dy, dx
    elif spec["ccw"] == -90:
        dx, dy = dy, -dx
    elif spec["ccw"] == 180:
        dx, dy = -dx, -dy
    box = tuple(round(c*scale) for c in (x+dx, y+dy, r+dx, b+dy))
    return image.crop(box).rotate(spec["ccw"], expand=True)


def donor(image, spec, scale=1):
    stock = spec["stock"]
    if stock == "contents":
        # Match the warp of the orange zipper tape.
        strip = image.crop(tuple(round(c*scale) for c in (600, 61, 1572, 129)))
        tile = np.asarray(strip.rotate(90, expand=True))
        return np.tile(tile, (1, 10, 1))[:round(448*scale), :round(624*scale)]
    if stock == "brown":
        return donor(image, dict(spec, stock="orange"), scale)[:round(132*scale), :round(212*scale)]
    if stock == "orange":
        strip = image.crop(tuple(round(c*scale) for c in (600, 61, 1264, 129)))
        return np.tile(np.asarray(strip.rotate(180)), (5, 1, 1))[:round(328*scale)]
    if stock == "strap":
        return np.asarray(panel(image, spec, scale, (180 if spec["ccw"] == 180 else -216, 0)))
    if stock == "car":
        original = np.asarray(panel(image, spec, scale))
        tile = original[round(58*scale):round(94*scale)].copy()
        tile[:, :round(210*scale)] = tile[:, round(224*scale):round(434*scale)]
        return np.tile(tile, (8, 1, 1))[:len(original)]
    return np.asarray(panel(image, spec, scale, DONOR[stock]))


def arc_mask(size, arc, fonts):
    text, cx, cy, radius, height, sweep, _ = arc
    layer = Image.new("L", tuple(n*SS for n in size))
    for char, angle in zip(text, np.linspace(-sweep/2, sweep/2, len(text)), strict=True):
        if char == " ":
            continue
        tile = glyphs(char, font(fonts["heavy"], 36), height, height, False)
        tile = tile.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
        theta = np.radians(angle)
        x = round((cx+radius*np.sin(theta))*SS-tile.width/2)
        y = round((cy-radius*np.cos(theta))*SS-tile.height/2)
        layer.paste(255, (x, y, x+tile.width, y+tile.height), tile)
    return np.asarray(layer.resize(size, Image.Resampling.LANCZOS))/255.


def layers(size, spec, fonts):
    stock = spec["stock"]
    for x, y, r, b, ink in spec.get("rules", []):
        a = np.zeros(size[::-1], np.float32)
        a[y:b, x:r] = 1
        yield ink, a
    for text, x, y, r, b, *options in spec["print"]:
        check_box((x, y, r, b), size)
        ink = options[0] if options else DEFAULT.get(stock, stock)
        face = options[1] if len(options) > 1 else "heavy"
        mask = glyphs(text, font(fonts[face], max(32, b-y)), r-x, b-y, False)
        if face == "serif":
            mask = Image.fromarray(cv2.dilate(np.asarray(mask), np.ones((4, 5), np.uint8)))
        a = np.zeros(size[::-1], np.float32)
        a[y:b, x:r] = np.asarray(mask.resize((r-x, b-y), Image.Resampling.LANCZOS))/255.
        yield ink, a
    for arc in spec.get("arcs", []):
        yield arc[-1], arc_mask(size, arc, fonts)


def tin_masks(shape):
    y, x = np.indices(shape)
    radius = np.hypot(x-211, y-210)
    ring = (radius > 141) & (radius < 174) & (y < 332) & ((y < 304) | (abs(x-211) > 97))
    ribbon = (abs(x-211) < 105) & (abs(np.hypot(x-211, y-634)-301) < 11.5)
    return ring, ribbon


def repair(image, spec, rng):
    stock = spec["stock"]
    raw = np.asarray(panel(image, spec))
    src = np.float32(raw)
    red, green, blue = src.transpose(2, 0, 1)
    mask = np.zeros(raw.shape[:2], np.uint8)
    for x, y, r, b, *_ in spec["repair"]:
        check_box((x, y, r, b), (raw.shape[1], raw.shape[0]))
        mask[y:b, x:r] = 1
    if stock == "tin":
        ring, ribbon = tin_masks(mask.shape)
        mask[ring | ribbon] = 1
        # Retain exposed metal where the paint has flaked off.
        metal = (red < 124) & (green > 33) & (abs(red-green) < 42)
        mask[ring & metal] = 0
        fill = src.copy()
        fill[ring] = [189, 23, 13]
        fill[ribbon] = [226, 206, 182]
        noise = 6
    elif stock in DONOR:
        sample = np.float32(donor(image, spec))
        fill = sample
        if stock in ("orange", "contents"):
            fill *= [.86, .85, .85]
        if stock == "brown":
            fill *= [.36, .46, .66]
        if stock in ("brown", "orange", "contents", "car", "salewa"):
            # Match the surrounding dye near the edge of each transfer.
            blank = cv2.inpaint(raw, mask, 4, cv2.INPAINT_NS)
            tone = cv2.GaussianBlur(np.float32(blank), (0, 0), 4)
            delta = tone-cv2.GaussianBlur(fill, (0, 0), 4)
            limit = 14 if stock in ("brown", "car", "salewa") else 24
            distance = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
            fill += delta.clip(-limit, limit)*np.exp(-distance[:, :, None]/12)
        for x, y, r, b, *override in spec["repair"]:
            if override == ["banner"]:
                fill[y:b, x:r] = INK["nylon"]
        noise = 0
    else:
        if stock == "paper":
            mask &= cv2.dilate(np.uint8((green < 151) | (red < 155)), np.ones((3, 3), np.uint8))
        if stock == "blue":
            mask &= cv2.dilate(np.uint8(((green > 100) & (np.indices(mask.shape)[0] < 153))
                                       | ((green < 124) & (np.indices(mask.shape)[0] >= 153))),
                               np.ones((3, 3), np.uint8))
        if stock.startswith("foil"):
            ink = (red - blue > 47) | (red < 38)
            if stock == "foilback":
                ink = (red - blue > 38)
            mask &= cv2.dilate(np.uint8(ink), np.ones((5, 5), np.uint8))
        fill = np.float32(cv2.inpaint(raw, mask, 4, cv2.INPAINT_NS))
        noise = dict(paper=1, plastic=2, camo=3, blue=3, rubber=1.8, balm=3).get(stock, 1.5)
        if stock == "balm":
            # Reconstruct the radial lacquer gradient from nearby blank tin.
            y, x = np.indices(mask.shape)
            dist = np.hypot(x-140, y-146)
            tones = np.array([[251, 152, 42], [240, 135, 33], [210, 116, 28],
                              [157, 89, 29], [99, 65, 35], [45, 39, 35]])
            for k in range(3):
                fill[:, :, k] = np.interp(dist, [0, 56, 78, 94, 110, 130], tones[:, k])
            scratches = (x > 200) & (red < 66) & (green > 26)
            fill[scratches] = src[scratches]
            marks = cv2.dilate(np.uint8((red < 110) | (blue > 66)), np.ones((5, 5), np.uint8))
            mask &= marks
            border = cv2.inpaint(raw, mask, 3, cv2.INPAINT_NS)
            blend = np.minimum(1, cv2.distanceTransform(mask, cv2.DIST_L2, 3)/6)[:, :, None]
            fill = fill*blend + border*(1-blend)
        if stock == "rubber":
            for x, y, r, b, *override in spec["repair"]:
                if not override:
                    # Interpolate the dark backing without pulling in the white border.
                    tile = raw[y:b, x:r]
                    marks = cv2.dilate(np.uint8(tile[:, :, 0] > 73), np.ones((5, 5), np.uint8))
                    fill[y:b, x:r] = cv2.inpaint(tile, marks, 4, cv2.INPAINT_NS)
                    mask[y:b, x:r] = marks
        if stock == "tube":
            # Striations run across the tube, not along the writing.
            if "sampleRows" in spec:
                start, stop = spec["sampleRows"]
                fill[:] = src[start:stop].mean(0)
            elif spec["ccw"]:
                fill[:] = np.mean(src[25:29], axis=0)
            else:
                fill[:] = cv2.GaussianBlur(src[:, 9:13].mean(1), (1, 15), 3)[:, None, :]
        if stock == "patch":
            fill[:] = [69, 65, 64]
        for x, y, r, b, *override in spec["repair"]:
            if override == ["white"]:
                fill[y:b, x:r] = 239
    fill += rng.normal(0, noise, mask.shape)[:, :, None]
    return np.where(mask[:, :, None] > 0, fill, src), mask.astype(bool)


def render(image, spec, fonts):
    stock = spec["stock"]
    rng = np.random.default_rng(crc32(str(spec["box"]).encode()))
    plate, area = repair(image, spec, rng)
    light = cv2.cvtColor(plate, cv2.COLOR_RGB2GRAY)
    detail = light-cv2.GaussianBlur(light, (0, 0), 1.5)
    worn = stock in DONOR or stock in ("plastic", "blue", "camo", "foil", "tin", "balm")
    wear = rng.beta(.6, 18 if worn else 70, area.shape)
    if worn:
        wear += np.clip(abs(detail)/240, 0, .24)+.4*(rng.random(area.shape) < .009)
    imprint = np.zeros(area.shape, np.float32)
    for ink, alpha in layers(area.shape[::-1], spec, fonts):
        if ink == "relief":
            field = cv2.GaussianBlur(alpha, (0, 0), .85)
            slope = cv2.Sobel(field, -1, 1, 0)+cv2.Sobel(field, -1, 0, 1)
            pigment = plate + (12*alpha + 19*slope)[:, :, None]
            opacity = np.maximum(alpha, np.clip(abs(slope), 0, 1))
        else:
            pigment = INK[ink]+detail.clip(-42, 42)[:, :, None]*.52
            opacity = alpha
        a = (opacity*(1-wear).clip(0, 1))[:, :, None]
        plate = plate*(1-a)+pigment*a
        area |= opacity > .005
        if ink == "rust":
            imprint[132:161, 42:362] = 1
        if ink in ("banner", "rust"):
            imprint *= 1-alpha
        else:
            np.maximum(imprint, alpha, out=imprint)
    return np.uint8(np.rint(plate.clip(0, 255))), area, imprint


def compose(base, specs, fonts):
    canvas = base.copy()
    allowed = Image.new("1", base.size)
    prints = []
    for spec in specs:
        check_box(spec["box"], base.size)
        if spec.get("normalOnly"):
            size = panel(base, spec).size
            imprint = np.maximum.reduce([alpha for _, alpha in layers(size, spec, fonts)])
            area = np.zeros(size[::-1], bool)
            for box in spec["repair"]:
                check_box(box, size)
                x, y, r, b = box
                area[y:b, x:r] = True
            if (imprint[~area] > 0).any():
                raise ValueError("Engraving exceeds the tablet face")
            prints.append((spec, area, imprint))
            continue
        rgb, area, imprint = render(base, spec, fonts)
        for box in spec["protect"]:
            check_box(box, area.shape[::-1])
            x, y, r, b = box
            if area[y:b, x:r].any():
                raise ValueError(f"Print touches protected area: {spec['stock']} {box}")
        mask = Image.fromarray(area).rotate(-spec["ccw"], expand=True)
        canvas.paste(Image.fromarray(rgb).rotate(-spec["ccw"], expand=True), spec["box"], mask)
        allowed.paste(1, spec["box"], mask)
        prints.append((spec, area, imprint))
    changed = (np.asarray(canvas) != np.asarray(base)).any(2)
    if not changed.any() or (changed & ~np.asarray(allowed)).any():
        raise ValueError("Invalid print coverage")
    return canvas, Image.fromarray(changed), prints

