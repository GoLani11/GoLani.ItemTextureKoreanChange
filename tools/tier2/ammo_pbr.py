"""Transfer the measured print response to the new ink, in linear space."""
import cv2
import numpy as np
from PIL import Image

from tools.pbr.normals import encode_normals, gradients, vectors
from tools.phase2.surfaces import byte_image, expand
from tools.tier2.ammo_renderer import frozen


def selection(spec, channel):
    selected = spec["channels"][channel]
    return list(range(len(spec["zones"]))) if selected == "all" else selected


def response(plane, p, floor):
    # Compare print to its immediate background, suppressing lighting gradients.
    old = p.old
    valid = p.mask & (old > .33)
    marks = expand(old > .09, 1) & p.mask
    base = cv2.inpaint(plane, np.uint8(marks), 3, cv2.INPAINT_NS)
    if marks.mean() > .91:
        base[:] = np.median(plane[old < .18]) if (old < .18).any() else np.median(plane)
    sample = ((plane-base)[valid] / old[valid])
    delta = float(np.median(sample)) if sample.size else 0
    if abs(delta) < floor:
        delta = float(np.mean(sample)) if sample.size else 0
        delta = np.copysign(max(floor, abs(delta)), delta)
    return base, float(np.clip(delta, -200, 200))


def transfer(image, prints, spec, channel):
    indices = selection(spec, channel)
    if not indices:
        return None, None, []
    source = np.float32(image.convert("L"))
    result = source.copy()
    hit = np.zeros(source.shape, bool)
    measurements = []
    for i in indices:
        p = prints[i]
        original = source[p.area]
        zone = spec["zones"][i]
        base, delta = response(original, p, 4 if channel == "alpha" else 8)
        if zone.get("blue") or zone.get("foil"):
            # Large solid marks need texture from uncontaminated paper. Use
            # nearby stock for the grain instead of flattening entire letters.
            stock = original[p.old < .08]
            if stock.size:
                samples = np.random.default_rng(i).choice(stock, size=original.shape)
                base = np.where(expand(p.old > .08, 2), samples, original)
            if zone.get("blue"):
                delta = 8
        if spec.get("alphaGuide"):
            delta = max(delta, 58 if channel == "alpha" else 35)
        if zone.get("foil") and channel == "spec":
            # Foil pigment is isolated in the gloss map, including the H logotype.
            base = cv2.inpaint(original, np.uint8(expand(original > 75, 1)), 3, cv2.INPAINT_NS)
            delta = 132
        mask = p.mask
        result[p.area][mask] = (base + delta*p.new)[mask]
        hit[p.area] |= mask
        measurements.append(dict(zone=i, contrast=delta))
    plate = byte_image(result)
    if channel == "spec":
        plate = plate.convert("RGB")
    return plate, Image.fromarray(hit), measurements


def normal_map(layout, raw, prints, spec):
    image = layout.preview(raw)
    source = vectors(image)[:, :, :2]
    xy = source.copy()
    lock = frozen(image.size, spec)
    mask = np.zeros(lock.shape, bool)
    metrics = []
    for i in selection(spec, "normal"):
        p = prints[i]
        original = source[p.area]
        # DXT5nm stores tangent X in alpha and tangent Y in green. Fit the
        # signed slopes independently to account for reversed UV handedness.
        old, new = (gradients(cv2.GaussianBlur(field, (0, 0), .62)) for field in (p.old, p.new))
        detail = original - cv2.GaussianBlur(original, (0, 0), 2.2)
        slopes = (old * detail).sum((0, 1)) / np.maximum(1e-6, (old*old).sum((0, 1)))
        affected = expand((p.old > .12) | (p.new > .04), 2) & ~lock[p.area]
        body = original.copy()
        # Remove the original edge field, including its BC interpolation halo.
        edges = expand(np.max(abs(old), axis=2) > .15, 1)
        for j in range(2):
            clean = cv2.inpaint(original[:, :, j], np.uint8(edges), 2, cv2.INPAINT_NS)
            smooth = cv2.GaussianBlur(original[:, :, j], (0, 0), 3)
            body[:, :, j] = np.where(edges, .65*clean + .35*smooth, original[:, :, j])
        xy[p.area][affected] = (body + new*slopes)[affected].clip(-1, 1)
        mask[p.area] |= affected
        metrics.append(dict(zone=i, slopes=slopes.tolist()))
    mask = Image.fromarray(mask)
    return encode_normals(layout, raw, xy, mask), mask, metrics
