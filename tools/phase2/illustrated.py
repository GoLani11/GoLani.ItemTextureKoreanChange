"""Native atlas print coordinates for illustrated labels and marker lettering."""
import cv2
import numpy as np
from PIL import Image, ImageColor

from tools.phase2.food_renderer import footprint, glyph_layer, protect, repair
from tools.typography.renderer import font_paths
from tools.verification.qa_gate import read, require


def faces(folder):
    audit = folder / "available_korean_fonts.json"
    fonts = font_paths(audit)
    fonts.update({f["family"]: f["path"] for f in read(audit)["fonts"] if not f["index"]})
    fonts.update(heavy=fonts["HYHeadLine-Medium"], pen=fonts["Pyunji R"])
    return fonts


def dilate(mask, radius):
    d = 2*radius+1
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d)))


def lettering(zone, size, fonts):
    w, h = size
    if zone.get("vertical"):
        column = "|".join(zone["text"].replace(" ", ""))
        a = glyph_layer(dict(zone, text=column), 1, size, fonts)
    elif "ellipse" in zone:
        # Tin side artwork is compressed horizontally in the UV atlas.
        a = glyph_layer(zone, 1, (w, w), fonts)
        a = cv2.resize(a, size, interpolation=cv2.INTER_CUBIC).clip(0, 1)
    else:
        a = glyph_layer(zone, 1, size, fonts)
    if any(k in zone for k in ("slant", "bow", "wobble", "arch", "italic")):
        y, x = np.indices((h, w), np.float32)
        u = x+zone.get("slant", 0)*(y-h/2)
        u += zone.get("arch", 0)*(1-((y-h/2)/(h/2))**2)
        v = y+zone.get("bow", 0)*(1-((x-w/2)/(w/2))**2)-zone.get("italic", 0)*(x-w/2)
        ripple = zone.get("wobble", 0)
        u += ripple*(np.sin(y/5.7)+.4*np.sin(x/3.4))
        v += ripple*(np.sin(x/8.1)+.3*np.sin(y/2.8))
        a = cv2.remap(a, u, v, cv2.INTER_CUBIC).clip(0, 1)
    if "weight" in zone:
        a = dilate(a, zone["weight"])
    if "bubble" in zone:
        radius = zone["bubble"]
        a = cv2.GaussianBlur(a, (0, 0), 1.45)
        a = (dilate(a, radius) - (1-dilate(1-a, radius))).clip(0, 1)
    return a


def island(shape, points, x, y):
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.int32(points).reshape(-1, 2)-(x, y)], 1)
    return mask.astype(bool)


def street_print(raw, zone):
    # Select isolated white strokes behind the skulls by their component origins.
    # Freeze blocks touching the foreground silhouettes, including finger gaps.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(raw[:, :, 1] > 153))
    origins = [tuple(p) for p in zone["origins"]]
    selected = [i for i, row in enumerate(stats) if tuple(row[:2]) in origins]
    require(len(selected) == len(origins), "Unrecognized bottle print islands")
    old = np.isin(labels, selected)
    free = np.zeros(old.shape, bool)
    for points in zone["background"]:
        free |= island(old.shape, points, 0, 0)
    free = free.reshape(len(raw)//4, 4, -1, 4).all((1, 3)).repeat(4, 0).repeat(4, 1)
    return dilate(old.astype(np.uint8), 6).astype(bool) & free, free


def compose(base, spec, fonts):
    src = np.asarray(base)
    canvas = src.copy()
    mask = np.zeros(src.shape[:2], bool)
    rng = np.random.default_rng(404)
    prints = []
    for z in spec["zones"]:
        x, y, r, b = box = z["box"]
        require(0 <= x < r <= base.width and 0 <= y < b <= base.height, str(box))
        raw = src[y:b, x:r]
        plate = canvas[y:b, x:r]
        a = lettering(z, (r-x, b-y), fonts)
        limit = np.ones(a.shape, bool)
        if z.get("repair") == "street":
            old, limit = street_print(raw, z)
        elif z.get("repair") == "gilt":
            red, green, blue = np.float32(raw).transpose(2, 0, 1)
            gold = (red-blue > 19) & (green-blue > 9) & (red < 218)
            # The dark shadow is displaced down and right. Avoid selecting
            # nearby black architectural lines on the building underneath.
            offset = z["bleed"]
            near = cv2.warpAffine(np.uint8(gold), np.float32([[1, 0, offset/2],
                                  [0, 1, offset]]), (r-x, b-y)) > 0
            old = dilate(np.uint8(gold | ((green < 98) & near)), 1) > 0
        else:
            old = footprint(raw, z, 1)
        if "polygon" in z:
            limit &= island(a.shape, z["polygon"], x, y)
        if "ellipse" in z:
            iy, ix = np.indices(a.shape)
            radius = np.hypot(ix-(r-x)/2, (iy-(b-y)/2)*(r-x)/(b-y))
            inner, outer = z["ellipse"]
            limit &= (radius > inner) & (radius < outer) & (iy < (b-y)/2+9)
        old &= limit
        a *= limit
        require(not z["text"] or a.max() > .2, f"Empty glyphs: {box}")
        clean = repair(canvas, box, old, z, 1, rng)
        if z.get("repair") == "street":
            # Reconstruct the staggered halftone behind the new lettering.
            iy, ix = np.indices(a.shape)
            dots = np.hypot((ix+iy-7) % 23-11, (ix-iy-6) % 23-11)
            clean[old] = (18+115*np.exp(-dots[old]**2/1.6)+rng.normal(0, 3, old.sum()))[:, None]
        gray = cv2.cvtColor(clean, cv2.COLOR_RGB2GRAY)
        wear = gray-cv2.GaussianBlur(gray, (0, 0), 1.8)
        if "rib" in z:
            clean += (12*np.sin(np.arange(r-x)*2.2))[None, :, None]
        if "grainTransfer" in z:
            # Retain small scratches on the reconstructed paper or foil.
            detail = np.float32(cv2.cvtColor(raw, cv2.COLOR_RGB2GRAY))
            detail -= cv2.GaussianBlur(detail, (0, 0), 1)
            clean += detail.clip(-7, 7)[:, :, None]*z["grainTransfer"]
        scuff = rng.beta(.65, 23, a.shape)*z.get("distress", 1)
        pigment = np.float32(ImageColor.getrgb(z["ink"]))+wear.clip(-24, 24)[:, :, None]
        if "fade" in z:
            pigment += np.linspace(0, np.subtract(ImageColor.getrgb(z["fade"]),
                                    ImageColor.getrgb(z["ink"])), b-y)[:, None, :]
        hit = old | (a > .01)
        if "shadow" in z:
            dx, dy, color = z["shadow"]
            shadow = cv2.warpAffine(a, np.float32([[1, 0, dx], [0, 1, dy]]), (r-x, b-y))
            clean += (ImageColor.getrgb(color)-clean)*shadow[:, :, None]
            hit |= shadow > .01
        if "outline" in z:
            edge = dilate(a, z.get("stroke", 2))
            clean += (ImageColor.getrgb(z["outline"])-clean)*edge[:, :, None]
            hit |= edge > .01
        result = clean+(pigment-clean)*(a*(1-scuff.clip(0, .7)))[:, :, None]
        hit &= limit
        if z.get("crossed"):
            # Preserve the original red rubber strands over the black pen strokes.
            red, green, blue = np.float32(raw).transpose(2, 0, 1)
            strands = (red-green > 56) & (red-blue > 53)
            hit &= ~strands
        plate[hit] = np.uint8(np.rint(result[hit].clip(0, 255)))
        mask[y:b, x:r] |= hit
        pbr = dict(z, box=[v*512/base.width for v in box])
        pbr.pop("donor", None)
        # A stamped edge extends a few pixels beyond its diffuse pigment.
        radius = z.get("reliefMargin", 2 if "depth" in z else 0)
        area = (dilate(np.uint8(hit), radius) > 0) & limit if radius else hit
        prints.append((pbr, area, a))
    protect(mask, [[v*512/base.width for v in rect] for rect in spec["protect"]])
    return Image.fromarray(canvas), Image.fromarray(mask), prints
