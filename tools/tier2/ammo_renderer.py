"""Track B lettering and registered ink coverage in source atlas coordinates."""
from dataclasses import dataclass
from zlib import crc32

import cv2
import numpy as np
from PIL import Image, ImageOps

from tools.phase2.stim_renderer import glyphs
from tools.phase2.surfaces import byte_image, expand
from tools.typography.renderer import SS, font
from tools.verification.qa_gate import require


@dataclass
class Print:
    area: tuple
    old: np.ndarray
    new: np.ndarray
    mask: np.ndarray


def upright(image, zone):
    crop = image.crop(zone["box"]).rotate(zone["ccw"], expand=True)
    if zone.get("mirror"):
        crop = ImageOps.mirror(crop)
    if zone.get("flip"):
        crop = ImageOps.flip(crop)
    return crop


def coverage(zone, fonts):
    x, y, r, b = zone["box"]
    l, t, u, v = zone.get("inset", [0, 0, 0, 0])
    x, y, r, b = x+l, y+t, r-u, b-v
    w, h = (r-x, b-y) if zone["ccw"] % 180 == 0 else (b-y, r-x)
    layer = Image.new("L", (w*SS, h*SS))
    lines = zone["text"].split("\n")
    pitch = h / len(lines)
    height = max(6, round(pitch * (.78 if len(lines) > 1 else .74) * zone.get("scale", 1)))
    pad = zone.get("pad", 2)
    face = font(fonts[zone["style"]], max(32, height))
    for i, line in enumerate(lines):
        if not line:
            continue
        aspect = face.getlength(line) / face.size
        width = min(w-2*pad, max(5, round(height * aspect * zone.get("stretch", 1.13))))
        size = min(height, max(7, round(width / aspect * 1.9)))
        if zone.get("portrait"):
            width = min(width, 190 if zone["portrait"] == "brand" else 90)
        mask = glyphs(line, face, width, size, zone["style"] == "pen")
        left = {"left": pad, "right": w-width-pad}.get(zone.get("align"), (w-width)/2)
        layer.paste(mask, (round(SS*left), round(SS*((i+.5)*pitch-size/2))))
    if zone.get("flip"):
        layer = ImageOps.flip(layer)
    if zone.get("mirror"):
        layer = ImageOps.mirror(layer)
    layer = layer.resize((w, h), Image.Resampling.LANCZOS).rotate(-zone["ccw"], expand=True)
    a = np.float32(layer) / 255
    return np.pad(np.clip(a * 1.18 - .025, 0, 1), ((t, v), (l, u)))


def frozen(size, spec):
    lock = np.zeros(size[::-1], bool)
    for x, y, r, b in spec["protect"]:
        lock[y & ~3:(b+3) & ~3, x & ~3:(r+3) & ~3] = True
    return lock


def pigment(rgb, alpha, zone, color):
    """Segment the old print, retaining dark line art behind colored logos."""
    light = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    r, g, b = rgb.transpose(2, 0, 1)
    if zone.get("brand") and alpha is not None:
        return np.clip((alpha-68)/46, 0, 1)
    if zone.get("portrait") == "brand":
        ink = (r-g > 69) & (g < 82)
        shadow = (light < 85) & expand(ink, 10)
        return np.float32(ink | shadow)
    if zone.get("portrait") == "caption":
        # Restrict removal to black type, excluding the screened illustration.
        return np.float32((light < 42) & (np.indices(light.shape)[0] < 53))
    if zone.get("crest"):
        return np.clip((light-86)/56, 0, 1)
    if zone.get("plate"):
        bg = np.float32(list(bytes.fromhex(zone["plate"])))
        return np.clip((np.linalg.norm(rgb-bg, axis=2)-14)/60, 0, 1)
    if zone.get("foil"):
        return np.clip((r-g-57)/44, 0, 1)
    if zone.get("blue"):
        return np.clip((b-r+37)/85, 0, 1)
    if zone.get("red"):
        return np.clip((r-g-12)/70, 0, 1)
    # Separate the red print on a dark field from red print on kraft paper.
    if color[0] > 1.7 * color[1] and color[0] > 100 and color[1] < 80:
        return np.clip((r-g-42)/63, 0, 1)
    lo, hi = np.percentile(light, (2, 98))
    dark = color.mean() < (lo+hi)/2
    if dark:
        base = np.percentile(light, 69)
        d = base-light
        span = base-lo
    else:
        base = np.percentile(light, 31)
        d = light-base
        span = hi-base
    return np.float32(np.clip((d/max(6, span)-.10)/.87, 0, 1))


def repair(rgb, old, zone, rng):
    marks = expand(old > .13, 1)
    if zone.get("brand") or zone.get("portrait") == "brand":
        marks = expand(old > .08, 3)
    if zone.get("plate"):
        marks[:] = True
        clean = np.full_like(rgb, list(bytes.fromhex(zone["plate"])))
    else:
        # Work within the crop so adjacent panels cannot bleed in.
        clean = np.float32(cv2.inpaint(np.uint8(rgb), np.uint8(marks), 3, cv2.INPAINT_NS))
        if zone.get("flat") or zone.get("black") or zone.get("red") or zone.get("soft") or marks.mean() > .93:
            stock = rgb[old < .14]
            mid = np.median(stock, axis=0) if stock.size else rgb.mean((0, 1))
            if zone.get("black"):
                mid = np.float32([28, 25, 26])
            if zone.get("red"):
                marks |= (rgb[:, :, 0]-rgb[:, :, 1] > 18)
            if zone.get("brand"):
                marks |= cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) < 55
            clean[marks] = mid
        if zone.get("portrait") == "brand":
            # Continue the two rifle edges through the old overprinted wordmark.
            yy, xx = np.indices(old.shape)
            stock = np.median(rgb[(old < .05) & (rgb[:, :, 0] > 165)], axis=0)
            clean[marks] = stock
            for offset in (0, 7):
                edge = (abs(yy - (.565*(xx-126)-26+offset)) < 1.6) & (xx > 221)
                clean[edge & marks] = [40, 36, 36]
    # Transfer paper grain from unprinted pixels without reintroducing letters.
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    high = gray - cv2.GaussianBlur(gray, (0, 0), .95)
    grain = high[old < .04]
    amplitude = np.clip(np.median(abs(grain-np.median(grain))) if grain.size else 2, 1, 6)
    noise = rng.normal(0, amplitude, gray.shape).astype(np.float32)
    if zone.get("smooth") and not zone.get("plate"):
        # Interpolate low-frequency stock through the entire label. BC halos
        # around large outlined type otherwise survive as pale silhouettes.
        weight = np.float32(old < .07)
        if zone.get("brand"):
            weight[gray < 69] = 0
        if zone.get("black"):
            weight = np.float32((gray > 16) & (gray < 44))
        if zone.get("foil"):
            r, g = rgb[:, :, 0], rgb[:, :, 1]
            weight = np.float32((r > 96) & (g > 62) & (r-g < 75))
        elif zone.get("red"):
            weight[abs(rgb[:, :, 0]-rgb[:, :, 1]) > 10] = 0
        def smooth(a):
            return cv2.GaussianBlur(a, (0, 0), 12)
        # Fall back to unprinted stock across gaps wider than the filter.
        stock = rgb[weight > 0]
        mid = np.median(stock, axis=0) if stock.size else rgb.mean((0, 1))
        clean = (smooth(rgb*weight[:, :, None]) + .01*mid) / (smooth(weight)[:, :, None]+.01)
        marks[:] = True
    if zone.get("bear"):
        # The raised lettering overlaps the dark shoulder and the foil tear.
        # Fill only the ink halo, extending the green stock up to the shoulder.
        xx, yy = np.indices(old.shape)
        marks |= (xx > 44) & (yy < 88) & (gray < 60) & expand(marks, 3)
        stock = (xx > 44) & (yy < 88) & marks
        clean[stock] = [32, 135, 112]
        edge = (xx <= 44) & (yy > 50) & (yy < 88) & marks
        clean[edge] = [27, 117, 92]
    clean[marks] += noise[marks, None]
    return clean, marks, noise


def compose(base, guide, spec, fonts, name):
    rgb = np.float32(guide.convert("RGB"))
    alpha = np.float32(base.getchannel("A")) if spec.get("alphaGuide") else None
    lock = frozen(base.size, spec)
    canvas = np.float32(base.convert("RGB"))
    hit = np.zeros(lock.shape, bool)
    prints = []
    rng = np.random.default_rng(crc32(name.encode()))
    for z in spec["zones"]:
        x, y, r, b = z["box"]
        require(0 <= x < r <= base.width and 0 <= y < b <= base.height and z["ccw"] % 90 == 0,
                f"Invalid zone {name} {z}")
        area = np.s_[y:b, x:r]
        src = rgb[area]
        color = np.float32(list(bytes.fromhex(z["color"])))
        old = pigment(src, None if alpha is None else alpha[area], z, color)
        plate, marks, grain = repair(src, old, z, rng)
        new = coverage(z, fonts)
        opacity = 1 - spec.get("wear", .035) - np.minimum(.22, abs(grain)/65)
        if z.get("faded"):
            opacity *= .69
        opacity *= 1 - rng.beta(.45, 22, new.shape)
        ink = new * np.float32(opacity)
        if z.get("outline"):
            edge = cv2.dilate(ink, np.ones((3, 3), np.uint8))
            outline = np.float32(list(bytes.fromhex(z["outline"])))
            plate = plate + (outline-plate)*edge[:, :, None]
            marks |= edge > .02
        out = plate + (color-plate) * ink[:, :, None]
        mask = (marks | (ink > .01)) & ~lock[area]
        if "cut" in z:
            l, t, u, v = z["cut"]
            mask[t:v, l:u] = False
        require(not (new[~mask] > .25).any(), f"Clipped lettering: {name} {z}")
        require((ink[mask] > .25).any(), f"Blocked print: {name} {z}")
        if not spec.get("hidden"):
            canvas[area][mask] = out[mask]
        hit[area] |= mask
        prints.append(Print(area, old, ink, mask))
    return byte_image(canvas), Image.fromarray(hit), prints
