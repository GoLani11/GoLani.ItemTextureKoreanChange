"""Track B food printing. Design coordinates use a 512-unit atlas width."""
import cv2
import numpy as np
from PIL import Image, ImageColor, ImageDraw

from tools.phase2.med_renderer import arc_mask
from tools.phase2.stim_renderer import glyphs
from tools.typography.renderer import SS, font


def bounds(box, scale):
    return tuple(round(c*scale) for c in box)


def glyph_layer(zone, scale, size, fonts):
    """Fit upright lines, then map the supersampled ink back onto the atlas."""
    w, h = size
    if "arc" in zone:
        cx, cy, radius, height, sweep = zone["arc"]
        a = arc_mask(size, [zone["text"], round(cx*scale), round(cy*scale),
                            radius*scale, round(height*scale), sweep, ""], fonts)
        return np.float32(np.rot90(a, 2) if zone.get("angle") == 180 else a)
    angle = zone.get("angle", 0)
    width, height = (h, w) if abs(angle) == 90 else size
    if "fit" in zone:
        width, height = bounds(zone["fit"], scale)
    pad = round(zone.get("pad", 1)*scale*SS)
    layer = Image.new("L", (width*SS, height*SS))
    lines = zone["text"].split("|")
    pitch = (layer.height-2*pad)/len(lines)
    line_h = max(1, round(pitch*(.76 if len(lines)>1 else 1)/SS))
    face = font(fonts[zone.get("face", "heavy" if len(lines)==1 else "bold")], max(28, line_h))
    for i, line in enumerate(lines):
        if not line:
            continue
        length = width-round(2*pad/SS)
        if len(lines)>1:
            length = min(length, round(line_h*face.getlength(line)/face.size*1.18))
        run = glyphs(line, face, length, line_h, False)
        if zone.get("face") == "serif":
            run = Image.fromarray(cv2.dilate(np.asarray(run), np.ones((3, 3), np.uint8)))
        x = pad if zone.get("left") else (layer.width-run.width)//2
        layer.paste(run, (x, round(pad+(i+.5)*pitch-run.height/2)))
    draw = ImageDraw.Draw(layer)
    for row in zone.get("rules", []):
        y = round(pad+row*pitch)
        draw.line((pad, y, layer.width-pad, y), fill=190, width=max(1, round(scale*SS*.55)))
    if "seal" in zone:
        for radius in zone["seal"]:
            rx, ry = radius*scale*SS, radius*scale*SS*height/width
            draw.ellipse((layer.width/2-rx, layer.height/2-ry,
                          layer.width/2+rx, layer.height/2+ry), outline=235, width=round(scale*SS))
    if angle:
        layer = layer.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    x, y = ((layer.width-w*SS)//2, (layer.height-h*SS)//2)
    x += round(zone.get("shift", 0)*scale*SS)
    layer = layer.crop((x, y, x+w*SS, y+h*SS))
    return np.float32(layer.resize(size, Image.Resampling.LANCZOS))/255


def footprint(rgb, zone, scale):
    """Select old pigment and block fringes without flattening nearby artwork."""
    h, w = rgb.shape[:2]
    mode = zone.get("repair", "all")
    if mode == "all":
        return np.ones((h, w), bool)
    if mode == "none":
        return np.zeros((h, w), bool)
    if mode == "ring":
        y, x = np.indices((h, w))
        radius = np.hypot(x+.5-w/2, y+.5-h/2)/scale
        inner, outer = zone["radii"]
        return (radius >= inner) & (radius <= outer)
    if mode == "stripe":
        y, x = np.indices((h, w))
        theta = np.radians(zone["angle"])
        u = (x-w/2)*np.cos(theta)-(y-h/2)*np.sin(theta)
        v = (x-w/2)*np.sin(theta)+(y-h/2)*np.cos(theta)
        return (abs(v)<zone["band"][1]*scale/2) & (abs(u)<zone["band"][0]*scale/2)
    r, g, b = np.float32(rgb).transpose(2, 0, 1)
    if mode == "olive":
        hit = (g-b>19) & (r-b>9) & (r-g<5)
        if "stars" in zone:
            # The olive stars use the same pigment as the original stencil.
            # Save the connected silhouettes and the detached outline on the right.
            _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(hit))
            preserved = (stats[:, cv2.CC_STAT_HEIGHT] > 70*scale)[labels]
            hit &= ~cv2.dilate(np.uint8(preserved & (labels != 0)), np.ones((7, 7), np.uint8)).astype(bool)
    elif mode == "silver":
        hit = (abs(r-b)<24) & (g>95) & (g<189)
    else:
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        hit = gray > mode if mode > 0 else gray < -mode
    d = 2*round(zone.get("bleed", 1)*scale)+1
    return cv2.dilate(np.uint8(hit), np.ones((d, d), np.uint8)) > 0


def repair(source, box, hit, zone, scale, rng):
    x, y, r, b = box
    rgb = source[y:b, x:r]
    if not hit.any():
        return np.float32(rgb)
    # Never use old print for the grain. Borrow an unprinted section of
    # the same stock, or propagate surrounding material under the ink.
    if "donor" in zone:
        u, v, j, k = bounds(zone["donor"], scale)
        sample = source[v:k, u:j]
        tile = cv2.copyMakeBorder(sample, 0, b-y, 0, r-x, cv2.BORDER_REFLECT)
        clean = np.float32(tile[:b-y, :r-x])
    else:
        i, j = max(x-8, 0), max(y-8, 0)
        patch = source[j:b+8, i:r+8]
        mask = np.zeros(patch.shape[:2], np.uint8)
        area = np.s_[y-j:b-j, x-i:r-i]
        mask[area] = hit
        clean = np.float32(cv2.inpaint(patch, mask, 4, cv2.INPAINT_NS)[area])
    if "stock" in zone:
        clean[:] = ImageColor.getrgb(zone["stock"])
    grain = rng.normal(0, zone.get("grain", 2.2), hit.shape)
    clean += np.float32(grain[:, :, None])
    return np.where(hit[:, :, None], clean, rgb)


def protect(mask, regions):
    """Freeze whole BC blocks at the current texture resolution."""
    for rect in regions:
        x, y, r, b = bounds(rect, mask.shape[1]/512)
        mask[y & ~3:(b+3) & ~3, x & ~3:(r+3) & ~3] = False


def compose(base, spec, fonts):
    source = np.asarray(base)
    scale = base.width/512
    canvas = source.copy()
    mask = np.zeros(source.shape[:2], bool)
    rng = np.random.default_rng(441)
    prints = []
    for zone in spec["zones"]:
        box = bounds(zone["box"], scale)
        x, y, r, b = box
        if not (0 <= x < r <= base.width and 0 <= y < b <= base.height):
            raise ValueError(f"Invalid print box {box}")
        raw = source[y:b, x:r]
        alpha = glyph_layer(zone, scale, (r-x, b-y), fonts)
        old = footprint(raw, zone, scale)
        if zone["text"] and alpha.max() < .25:
            raise ValueError(f"Empty print {zone}")
        hit = old | (alpha > .01)
        prints.append((zone, hit, alpha))
        if zone.get("specOnly"):
            continue
        clean = repair(canvas, box, old, zone, scale, rng)
        gray = cv2.cvtColor(clean, cv2.COLOR_RGB2GRAY)
        wear = gray-cv2.GaussianBlur(gray, (0, 0), 1.8)
        pigment = np.float32(ImageColor.getrgb(zone["ink"])) + wear.clip(-22, 22)[:, :, None]
        if "accent" in zone:
            start, color = zone["accent"]
            pigment[:, round((r-x)*start):] += (np.float32(ImageColor.getrgb(color))
                                                - ImageColor.getrgb(zone["ink"]))
        if "outline" in zone:
            d = round(scale)*2+1
            outline = cv2.dilate(alpha, np.ones((d, d), np.uint8))
            hit |= outline > .01
            clean += (ImageColor.getrgb(zone["outline"])-clean)*outline[:, :, None]
        result = clean+(pigment-clean)*alpha[:, :, None]
        canvas[y:b, x:r][hit] = np.rint(result[hit].clip(0, 255)).astype(np.uint8)
        mask[y:b, x:r] |= hit
    protect(mask, spec["protect"])
    return Image.fromarray(canvas), Image.fromarray(mask), prints
