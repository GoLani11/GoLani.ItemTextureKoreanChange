"""Transfer upright medical coverage to inventoried BC1 and DXT5nm surfaces."""
import cv2
import numpy as np
from PIL import Image

from tools.pbr.normals import encode_normals, gradients, vectors
from tools.phase2.med_renderer import donor, panel, tin_masks
from tools.compression import patch_rgb

# Green-channel medians sampled from solid ink in each source map.
GLOSS = dict(foil=189, foilback=181, car=72, resin=60, strap=85,
             orange=94, contents=93, brown=93, salewa=149, patch=137, tin=222)


def coverage(spec, area, imprint, size):
    stock = spec["stock"]
    # Map compression leaves faint halos beyond the diffuse pigment.
    if stock in ("foil", "foilback", "tin"):
        area = area.copy()
        for x, y, r, b, *_ in spec["repair"]:
            area[y:b, x:r] = True
        if stock == "tin":
            ring, ribbon = tin_masks(area.shape)
            area |= ring | ribbon
    return (cv2.resize(np.float32(area), size, interpolation=cv2.INTER_AREA) > 0,
            cv2.resize(imprint, size, interpolation=cv2.INTER_AREA))


def gloss_plate(image, spec, scale, area, alpha):
    stock = spec["stock"]
    raw = np.asarray(panel(image, spec, scale))
    if stock == "strap":
        clean = np.float32(donor(image, spec, scale))
    else:
        # Inpaint through all original ink, including the low-contrast BC halo.
        # Use unprinted actual foil grain so shifted glyphs cannot reappear.
        clean = np.float32(cv2.inpaint(raw, np.uint8(area), 4, cv2.INPAINT_NS))
        clean = cv2.GaussianBlur(clean, (0, 0), 1.35)
        if stock in ("foil", "foilback"):
            blank = np.float32(image.crop((466, 436, 764, 530)))
            detail = blank-cv2.GaussianBlur(blank, (0, 0), 2)
            clean += np.tile(detail, (7, 2, 1))[:len(clean), :clean.shape[1]].clip(-18, 18)
        elif stock in ("car", "orange", "contents", "salewa"):
            sample = np.float32(donor(image, spec, scale))
            clean += (sample-cv2.GaussianBlur(sample, (0, 0), 2)).clip(-9, 9)
        else:
            noise = np.random.default_rng(42).normal(0, 3, area.shape)
            clean += noise[:, :, None]
    value = GLOSS[stock]
    if stock == "tin":
        _, ribbon = tin_masks(area.shape)
        value = np.where(ribbon, 157., 221.)[:, :, None]
        clean[ribbon] = 219
    if stock == "brown":
        clean[:] = 50
    a = alpha[:, :, None]
    return np.uint8(np.rint((clean*(1-a)+value*a).clip(0, 255)))


def normal_plate(image, spec, area, alpha):
    stock = spec["stock"]
    if stock == "tablet":
        # Refit the original convex face from the unmarked sides of each
        # scanline. The numeric imprint starts in the next BC row.
        xy = vectors(panel(image, spec))[:, :, :2].copy()
        x, y, r, b = spec["repair"][0]
        left = xy[y:b, x-3:x].mean(1, keepdims=True)
        right = xy[y:b, r:r+3].mean(1, keepdims=True)
        t = np.linspace(0, 1, r-x)[None, :, None]
        xy[y:b, x:r] = left*(1-t)+right*t
        gradient = gradients(cv2.GaussianBlur(alpha, (0, 0), .45))
        return (xy+gradient*np.float32([.093, -.093])).clip(-1, 1)
    if stock == "resin":
        xy = vectors(panel(image, spec))[:, :, :2].copy()
        for k in range(2):
            xy[:, :, k] = cv2.inpaint(xy[:, :, k].copy(), np.uint8(area), 3, cv2.INPAINT_NS)
    else:
        grain = np.float32(donor(image, spec)[:, :, [3, 1]])/127.5-1
        raw = vectors(panel(image, spec))[:, :, :2]
        # Keep the underlying folds and replace flattened weave only.
        surface = cv2.GaussianBlur(raw, (0, 0), 6)
        if stock == "orange":
            # The raised factory print also suppresses the bag's underlying curvature.
            for k in range(2):
                surface[:, :, k] = cv2.inpaint(surface[:, :, k].copy(), np.uint8(area), 5, cv2.INPAINT_NS)
        weave = grain-cv2.GaussianBlur(grain, (0, 0), 1.8)
        xy = surface+weave.clip(-.32, .32)
        if stock == "contents":
            # The tiny list is gloss-only. Its five header bars carry relief.
            xy[39:82, 320:600] = raw[39:82, 320:600]
            for y, b, x, r in [(42, 239, 18, 302), (268, 349, 18, 302),
                               (378, 428, 18, 302), (110, 295, 320, 600)]:
                xy[y:b, x:r] = raw[y:b, x:r]
    # Rotate the height field back before differentiating. Tangent axes
    # remain in the atlas frame even on the opposite face of the car case.
    xy = np.rot90(xy, -spec["ccw"]//90)
    field = np.rot90(alpha, -spec["ccw"]//90)
    relief = gradients(cv2.GaussianBlur(field, (0, 0), .75))
    amplitude = {"car": .019, "resin": .067}.get(stock, .009)
    return (xy*(1-.87*field[:, :, None]) + relief*np.float32([-amplitude, amplitude])).clip(-1, 1)


def synchronize(layout, original, diffuse_size, prints, normal):
    source = layout.preview(original)
    scale = source.width/diffuse_size[0]
    if (scale != source.height/diffuse_size[1] or scale not in (1, .5)
            or (normal and (layout.srgb or scale != 1 or layout.format != "DXT5"
                            or source.getextrema()[0] != (255, 255)))
            or (not normal and layout.format != "DXT1")):
        raise ValueError("Unexpected medical PBR layout")
    if normal:
        xy = vectors(source)[:, :, :2].copy()
    else:
        source = source.convert("RGB")
        canvas = source.copy()
    mask = Image.new("1", source.size)
    for spec, area, imprint in prints:
        if spec.get("skipPbr"):
            continue
        size = panel(source, spec, scale).size
        hit, alpha = coverage(spec, area, imprint, size)
        box = tuple(round(c*scale) for c in spec["box"])
        patch = Image.fromarray(hit).rotate(-spec["ccw"], expand=True)
        mask.paste(1, box, patch)
        if normal:
            x, y, r, b = box
            updated = normal_plate(source, spec, hit, alpha)
            xy[y:b, x:r][np.asarray(patch)] = updated[np.asarray(patch)]
        else:
            updated = gloss_plate(source, spec, scale, hit, alpha)
            canvas.paste(Image.fromarray(updated).rotate(-spec["ccw"], expand=True), box, patch)
    data = encode_normals(layout, original, xy, mask) if normal else patch_rgb(layout, original, canvas, mask)
    return data, mask

