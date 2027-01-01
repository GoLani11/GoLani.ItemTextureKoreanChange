"""Register local ink on specular maps and embossed DXT5nm caps."""
import cv2
import numpy as np
from PIL import Image

from tools.compression import patch_rgb
from tools.pbr.normals import encode_normals, gradients, vectors
from tools.phase2.food_renderer import bounds, protect, repair


def synchronize(layout, original, prints, normal, regions):
    image = layout.preview(original)
    if normal:
        if layout.format != "DXT5" or layout.srgb or image.getextrema()[0] != (255, 255):
            raise ValueError("Unexpected cap normal layout")
        surface = vectors(image)[:, :, :2].copy()
    else:
        if layout.format != "DXT1":
            raise ValueError("Unexpected gloss layout")
        surface = np.asarray(image.convert("RGB"))
    scale = image.width/512
    updated = surface.copy()
    mask = np.zeros(surface.shape[:2], bool)
    rng = np.random.default_rng(442)
    for zone, hit, alpha in prints:
        value = zone.get("depth" if normal else "gloss")
        if value is None:
            continue
        box = bounds(zone["box"], scale)
        x, y, r, b = box
        size = r-x, b-y
        area = cv2.resize(np.float32(hit), size, interpolation=cv2.INTER_AREA) > 0
        if zone.get("fullGloss") and not normal:
            area[:] = True
        field = cv2.resize(alpha, size, interpolation=cv2.INTER_AREA)
        if normal:
            # Differentiate in atlas axes after rotation. Recover the slight
            # underlying plastic curvature from outside the old relief.
            patch = surface[max(0,y-6):b+6, max(0,x-6):r+6]
            part = np.s_[min(6,y):min(6,y)+b-y, min(6,x):min(6,x)+r-x]
            selection = np.zeros(patch.shape[:2], np.uint8)
            selection[part] = area
            clean = np.stack([cv2.inpaint(ch.copy(), selection, 4, cv2.INPAINT_NS)[part]
                              for ch in patch.transpose(2, 0, 1)], axis=2)
            slope = gradients(cv2.GaussianBlur(field, (0, 0), .67))
            plate = (clean+slope*np.float32([-value, value])).clip(-1, 1)
        else:
            stock = {key: zone[key] for key in ("donor", "grain") if key in zone}
            clean = repair(surface, box, area, stock, scale, rng)
            if "baseGloss" in zone:
                clean += zone["baseGloss"]-np.median(clean[area], axis=0)
            plate = np.rint((clean+(value-clean)*field[:, :, None]).clip(0, 255))
        updated[y:b, x:r][area] = plate[area]
        mask[y:b, x:r] |= area
    protect(mask, regions)
    coverage = Image.fromarray(mask)
    if normal:
        return encode_normals(layout, original, updated, coverage), coverage
    return patch_rgb(layout, original, Image.fromarray(updated), coverage), coverage
