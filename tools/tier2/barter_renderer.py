"""Track B clean plates and registered material masks for mixed-size UV atlases."""
from zlib import crc32

import cv2
import numpy as np
from PIL import Image

from tools.compression import patch_alpha, patch_rgb
from tools.pbr.normals import encode_normals, gradients, vectors
from tools.phase2.surfaces import byte_image
from tools.tier2.ammo_pbr import selection
from tools.tier2.ammo_renderer import Print, coverage, frozen
from tools.verification.qa_gate import require


def shear(zone):
    """A diagonal print band, including its bounding box in raw atlas space."""
    x, y, r, b = zone["box"]
    slope = zone.get("shear", 0)
    offset = np.rint(slope*(np.arange(r-x)-(r-x-1)/2)).astype(int)
    if "arc" in zone:
        offset += np.rint(zone["arc"] * np.linspace(-1, 1, r-x)**2).astype(int)
    return offset, (x, y+int(offset.min()), r, b+int(offset.max()))


def project(spec, size, target):
    """Scale panel boundaries before rounding. Freeze whole destination BC blocks."""
    w, h = target
    require(size[0]*h == size[1]*w, "Incompatible secondary UV aspect")

    def scale(box):
        return [round(v*w/size[0]) for v in box]

    return dict(spec, protect=[scale(box) for box in spec["protect"]],
                zones=[dict(z, box=scale(z["box"])) for z in spec["zones"]])


def blur(field, sigma):
    return cv2.GaussianBlur(field, (0, 0), sigma)


def stock(rgb, ink, zone, mask):
    # Estimate paper from the opposite end of the local ink range. For multicolor
    # wordmarks, use the sampled stock swatch to reject both fill and keyline.
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if "plate" in zone:
        mid = np.float32(list(bytes.fromhex(zone["plate"])))
        distance = np.linalg.norm(rgb-mid, axis=2)
        old = np.clip((distance-15)/max(24, np.percentile(distance[mask], 95)-15), 0, 1)
        return np.broadcast_to(mid, rgb.shape), np.float32(old)
    if zone.get("holly"):
        # Retain the pressed ribs under the cream lettering and red shadow.
        r, g, b = rgb.transpose(2, 0, 1)
        paper = (g > r+14) & (g > b+9) & mask
        old = np.clip((gray-88)/85, 0, 1)
    else:
        low, high = np.percentile(gray[mask], [3, 97])
        dark = ink.mean() < (low+high)/2
        base = np.percentile(gray[mask], 81 if dark else 19)
        old = np.clip((gray-base) / ((low-base if dark else high-base) or 1), 0, 1)
        paper = (old < .13) & mask
    mid = np.median(rgb[paper if paper.any() else mask], axis=0)
    weights = np.float32(paper)
    sigma = min(13, max(3, min(mask.shape)/4))
    plate = (blur(rgb*weights[:, :, None], sigma)+.025*mid) / (blur(weights, sigma)[:, :, None]+.025)
    return plate, np.float32(old)


def lettering(z, box, offsets, fonts):
    x, y, r, b = box
    mask = np.zeros((b-y, r-x), np.uint8)
    new = np.zeros(mask.shape, np.float32)
    if "ring" in z:
        radius, height, direction, span = z["ring"]
        width = round(radius*np.deg2rad(span))
        local = coverage(dict(z, box=[0, 0, width, height]), fonts)
        v, u = np.indices(mask.shape, dtype=np.float32)
        u -= (r-x-1)/2
        v -= (b-y-1)/2
        # The lower inscription runs left to right around the inside rim.
        sign = -1 if direction == 180 else 1
        a = np.arctan2(u, -v*sign)*radius+(width-1)/2
        d = (height-1)/2+(radius-np.hypot(u, v))*sign
        mask[:] = (a >= 0) & (a < width) & (d >= 0) & (d < height)
        new[:] = cv2.remap(local, a, d, cv2.INTER_LINEAR)*mask
    elif "band" in z:
        width, height = z["band"]
        local = coverage(dict(z, box=[0, 0, width, height]), fonts)
        matrix = cv2.getRotationMatrix2D(((width-1)/2, (height-1)/2), -z["angle"], 1)
        matrix[:, 2] += [(r-x-width)/2, (b-y-height)/2]
        new[:] = cv2.warpAffine(local, matrix, (r-x, b-y))
        mask[:] = cv2.warpAffine(np.ones_like(local), matrix, (r-x, b-y)) > 0
    elif "repeat" in z:
        # The two biscuit wrappers use opposite hands of a 45 degree repeat.
        # Compose all the fragments together to preserve stars along the seams.
        angle = z["angle"]
        matrix = cv2.getRotationMatrix2D(((r-x-1)/2, (b-y-1)/2), angle, 1)
        u, v = np.indices(mask.shape, dtype=np.float32)[::-1]
        a, d = matrix @ np.stack([u.ravel(), v.ravel(), np.ones(u.size)])
        extent = z.get("repeatSize", 214)
        a = a.reshape(u.shape) + (extent-(r-x))/2
        d = d.reshape(u.shape) + (extent-(b-y))/2
        if z.get("mirror"):
            a = extent-1-a
        for left, top, right, bottom in z["repeat"]:
            local = coverage(dict(z, box=[left, top, right, bottom], mirror=False), fonts)
            band = (a >= left) & (a < right) & (d >= top) & (d < bottom)
            mask[band] = 1
            new[band] = local[(d[band]-top).astype(int), (a[band]-left).astype(int)]
    else:
        local = coverage(z, fonts)
        rows = np.arange(len(local))[:, None] + offsets - offsets.min()
        cols = np.arange(r-x)
        mask[rows, cols] = 1
        new[rows, cols] = local
    if "boundary" in z:
        mask[:] = 0
        cv2.fillPoly(mask, [np.int32(z["boundary"])-np.int32([x, y])], 1)
    return new, mask.astype(bool)


def occlusion(rgb, kind, x, y):
    """Keep whole BC blocks wherever an overlying mark obscures the print."""
    red, green, blue = rgb.transpose(2, 0, 1)
    if kind == "marker":
        marks = blue-red > 13
    elif kind == "blood":
        marks = (red-green > 24) & (red-blue > 20)
    elif kind in ("silhouette", "spill"):
        # Only solid areas, excluding fine dark letter strokes.
        dark = np.uint8(rgb.max(2) < (59 if kind == "silhouette" else 50))
        marks = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    else:
        raise ValueError(kind)
    h, w = marks.shape
    top, left = y % 4, x % 4
    blocks = np.pad(marks, ((top, -(y+h) % 4), (left, -(x+w) % 4)))
    blocks = blocks.reshape(len(blocks)//4, 4, -1, 4).any((1, 3))
    return blocks.repeat(4, 0).repeat(4, 1)[top:top+h, left:left+w]


def compose(base, spec, fonts, name):
    canvas = np.float32(base.convert("RGB"))
    lock = frozen(base.size, spec)
    hit = np.zeros_like(lock)
    prints, zones = [], []
    rng = np.random.default_rng(crc32(name.encode()))
    for z in spec["zones"]:
        offsets, box = shear(z)
        x, y, r, b = box
        require(0 <= x < r <= base.width and 0 <= y < b <= base.height and z["ccw"] % 90 == 0,
                f"Invalid label {name} {box}")
        area = np.s_[y:b, x:r]
        new, mask = lettering(z, box, offsets, fonts)
        mask &= ~lock[area]
        require(not (new[~mask] > .28).any() and (new > .25).any(), f"Clipped print {name}: {z}")
        src = canvas[area]
        if z.get("preserve"):
            mask &= ~occlusion(src, z["preserve"], x, y)
            require((new[mask] > .25).any(), f"Obscured print {name}: {z}")
        color = np.float32(list(bytes.fromhex(z["color"])))
        plate, old = stock(src, color, z, mask)
        if "keyInk" in z:
            # Isolate overprint on illustrated covers and hull photographs.
            red, green, blue = src.transpose(2, 0, 1)
            pigment = {"yellow": (red > 190) & (green > 183) & (blue < 191),
                       "red": (red-green > 20) & (red-blue > 20),
                       "lime": (green > 190) & (blue < 180),
                       "light": src.min(2) > 134, "white": src.min(2) > 195,
                       "dark": src.max(2) < 135,
                       "dim": src.min(2) > 53,
                       "gold": (red > 130) & (green > 86) & (red-blue > 34),
                       "golden": (red > 158) & (green > 146) & (red-blue > 58),
                       "turquoise": (green > 122) & (blue > 121) & (red < 111),
                       "neon": (red > 155) & (blue > 146) & (green > 80),
                       "fire": (red > 148) & (red-blue > 26),
                       "green": (green > 76) & (green-red > 21),
                       "teal": (green-red > 23) & (blue-red > 15),
                       "mint": (green > 74) & (green-red > 5),
                       "cyan": (blue > 98) & (blue-red > 13),
                       "graffiti": ((red > 127) & (red-green > 54)) |
                                   ((green > 107) & (green-red > 39)) |
                                   ((blue > 117) & (blue-red > 60)),
                       "pink": (red > 80) & (red-green > 24) & (blue-green > 5)}[z["keyInk"]]
            old = np.float32(pigment & mask)
            erase = cv2.dilate(old, np.ones((3, 3), np.uint8)) > 0
            plate = np.float32(cv2.inpaint(np.uint8(src), np.uint8(erase), 3, cv2.INPAINT_NS))
            mask &= erase | (cv2.dilate(new, np.ones((3, 3), np.uint8)) > .01)
        # Resample fine paper texture without copying recognizable type.
        gray = cv2.cvtColor(src, cv2.COLOR_RGB2GRAY)
        grain = (gray-blur(gray, .85))[mask & (old < .12)]
        amplitude = np.clip(np.median(abs(grain)) if grain.size else 2, .85, 5)
        noise = rng.normal(0, amplitude, mask.shape).astype(np.float32)
        ink = new * (.72 if z.get("faded") else .97) * (1-np.minimum(.24, abs(noise)/60))
        # Keep a sample of the original grain and scratches where there is
        # no old ink, and carry the same roughness across replacement type.
        if "plate" not in z and not z.get("holly") and "keyInk" not in z:
            clean = cv2.erode(np.float32(old < .14), np.ones((3, 3), np.uint8))
            plate = plate + (src-plate)*clean[:, :, None]*.85
        if name == "scrap_d":
            wear = blur(rng.normal(0, 1, mask.shape).astype(np.float32), .9)
            noise += wear*11
            ink *= 1-np.clip((wear-.48)*1.4, 0, .65)
        plate = plate + noise[:, :, None]
        if "outline" in z:
            outline = np.float32(list(bytes.fromhex(z["outline"])))
            edge = cv2.dilate(ink, np.ones((3, 3), np.uint8))
            plate += (outline-plate)*edge[:, :, None]
        out = plate + (color-plate)*ink[:, :, None]
        if z.get("relief") == "stamp":
            bevel = gradients(blur(ink, 1.2)).sum(2)
            out += (bevel*7)[:, :, None]
        src[mask] = out[mask]
        hit[area] |= mask
        prints.append(Print(area, old, ink, mask))
        zones.append(dict(z, box=box))
    return byte_image(canvas), Image.fromarray(hit), prints, dict(spec, zones=zones)


def register(prints, spec, size):
    lock = frozen(size, spec)
    for p, z in zip(prints, spec["zones"], strict=True):
        x, y, r, b = z["box"]
        area = np.s_[y:b, x:r]

        def resize(field):
            return cv2.resize(np.float32(field), (r-x, b-y), interpolation=cv2.INTER_AREA)

        yield Print(area, resize(p.old), resize(p.new), (resize(p.mask) > .5) & ~lock[area])


def tone(image, prints, spec, channel):
    source = np.float32(image)
    result = source.copy()
    hit = np.zeros(source.shape, bool)
    stats = []
    for i in selection(spec, channel):
        p = prints[i]
        plane = source[p.area]
        # Fit signed print contrast after removing low frequency lighting.
        old = p.old
        a = (old-blur(old, 2))[p.mask]
        d = (plane-blur(plane, 2))[p.mask]
        delta = float((a@d)/max(a@a, .001))
        delta = np.copysign(np.clip(abs(delta), 10 if channel == "spec" else 5, 210), delta)
        clean = np.float32(p.mask & (old < .14))
        # The normalized convolution excludes source letters and BC ringing.
        mid = np.median(plane[clean > 0] if clean.any() else plane[p.mask])
        bg = (blur(plane*clean, 5)+.05*mid)/(blur(clean, 5)+.05)
        delta = float(np.clip(delta, -mid, 255-mid))
        if abs(delta) < 4:
            delta = 10 if mid < 128 else -10
        zone = spec["zones"][i]
        if zone.get("holly") and channel == "alpha":
            # The cream ink has higher reflectivity than the ribbed green paint.
            bg = blur(bg, 6)
            delta = 12
        levels = zone.get("materialLevels", {}).get(channel)
        if levels:
            # Transparent labels can carry their print almost entirely in alpha.
            bg, ink = levels
            delta = ink - bg
        result[p.area][p.mask] = (bg + delta*p.new)[p.mask]
        hit[p.area] |= p.mask
        stats.append(dict(zone=i, channel=channel, contrast=delta))
    return byte_image(result), Image.fromarray(hit), stats


def material(layout, raw, image, prints, spec, channel):
    """Preserve independent alpha bytes unless the corresponding print was audited."""
    data, mask, alpha, stats = raw, None, None, []
    if channel == "spec":
        gloss, mask, stats = tone(image.convert("L"), prints, spec, channel)
        data = patch_rgb(layout, raw, gloss.convert("RGB"), mask)
        channel = "specAlpha"
    if spec["channels"].get(channel):
        value, alpha, measurements = tone(image.getchannel("A"), prints, spec, channel)
        data = patch_alpha(layout, data, value, alpha)
        stats.extend(measurements)
    return data, mask, alpha, stats


def normal(layout, raw, image, prints, spec):
    source = vectors(image)[:, :, :2]
    xy = source.copy()
    hit = np.zeros(source.shape[:2], bool)
    stats = []
    for i in selection(spec, "normal"):
        p = prints[i]
        src = source[p.area]
        old, new = (gradients(blur(v, .62)) for v in (p.old, p.new))
        detail = src-blur(src, 2.5)
        slopes = (old*detail).sum((0, 1))/np.maximum(.001, (old*old).sum((0, 1)))
        # Weak relief can disappear below one DXT5nm palette step. Retain the
        # measured dominant handedness and at least one step after filtering.
        axis = int(np.argmax(abs(slopes)))
        sign = np.sign(slopes[axis]) or 1
        direction = np.float32([1, -1]) * (sign if axis == 0 else -sign)
        slopes = direction * np.clip(abs(slopes), .014, .2)
        body = blur(src, 4)
        if spec["zones"][i].get("relief") == "stamp":
            # A short blur alone leaves both sides of wide stamped strokes.
            body = blur(src, max(5, min(src.shape[:2])/9))
        if spec["zones"][i].get("holly"):
            # The broad raised can ribs have far greater slope than the print.
            ribs = np.max(abs(src-blur(src, 6)), axis=2) > .16
            body[ribs] = src[ribs]
        xy[p.area][p.mask] = np.clip(body+new*slopes, -1, 1)[p.mask]
        hit[p.area] |= p.mask
        stats.append(dict(zone=i, slopes=slopes.tolist()))
    mask = Image.fromarray(hit)
    return encode_normals(layout, raw, xy, mask), mask, stats
