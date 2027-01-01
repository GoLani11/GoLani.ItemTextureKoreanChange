"""Transfer measured print contrast between corresponding diffuse and gloss UVs."""
import cv2
import numpy as np
from PIL import Image

from tools.compositing.crop_manager import piece_mask


def pigment(rgb, panel, piece):
    """Scalar ink density, with positive contrast for ink on each substrate."""
    red, green, blue = np.float32(rgb).transpose(2, 0, 1)
    if panel.startswith("milk"):
        return -blue
    if panel.startswith("analgin"):
        return red if piece < 2 else green-red
    if panel.startswith("sprats"):
        if (panel, piece) in (("sprats_lid", 3), ("sprats_band_bottom", 4)):
            return green  # white on the red badge
        return red-blue
    if panel == "alyonka_front_text":
        return -red if piece == 0 else blue  # black on yellow vs cream on red
    if panel == "alyonka_back_top" and piece == 0:
        return -red  # dark lettering on foil
    if panel == "alyonka_back_top" and piece == 2:
        return green  # cream lettering inside the small red oval
    return -green


def expand(mask, radius=1):
    return cv2.dilate(np.uint8(mask), np.ones((2*radius+1,)*2, np.uint8)) != 0


def coverage(density, valid):
    """Estimate the unprinted substrate, then normalize the ink-to-plate residual."""
    sample = density[valid]
    low, high = np.percentile(sample, [30, 99])
    threshold = low + max(6, (high-low)*.18)
    ink = expand(density > threshold)
    plate = cv2.inpaint(density, np.uint8(ink), 4, cv2.INPAINT_NS)
    residual = np.maximum(0, density-plate)
    white = max(10, np.percentile(residual[valid], 99))
    return np.clip((residual-4)/(white-4), 0, 1).astype(np.float32)


def transfer(rgb, old, new, valid, panel, piece, brushed):
    old_ink, new_ink = [coverage(pigment(diff, panel, piece), valid) for diff in (old, new)]
    gloss = np.float32(rgb).mean(2)
    # Measure against nearby blank stock rather than the mean of an entire
    # panel. This rejects broad lighting gradients, folds and worn patches.
    marks = expand(old_ink > .09)
    blank = np.float32(~marks)
    def blur(values):
        return cv2.GaussianBlur(values, (0, 0), 4)
    weight = blur(blank)
    plate = blur(gloss*blank)/np.maximum(weight, 1e-6)
    plate = np.where(weight > .02, plate, cv2.inpaint(gloss, np.uint8(marks), 4, cv2.INPAINT_NS))
    solid = valid & (old_ink > .65)
    if not solid.any():
        return rgb, 0.
    delta = float(np.median(((gloss-plate)/np.maximum(old_ink, .65))[solid]))
    if brushed:
        # Very weak print on brushed metal. Subtraction preserves the actual
        # underlying scratches and directional grain instead of blurring them.
        clean = gloss - delta*old_ink
    else:
        # Extend blank neighbours across the old antialiased silhouette only.
        # Retain bright fingerprint ridges superimposed over the foil print.
        clean = cv2.inpaint(gloss, np.uint8(marks), 3, cv2.INPAINT_NS)
        if panel.startswith("milk") or panel.startswith("alyonka"):
            # Match fine stock grain across repaired strokes. Sample only
            # clean stock, excluding BC fringes and fingerprint highlights.
            grain = gloss-cv2.GaussianBlur(gloss, (0, 0), 1)
            samples = grain[valid & ~expand(marks) & (abs(grain) < 12)]
            if len(samples):
                clean[marks] += np.random.default_rng(42).choice(samples, marks.sum())
        if panel.startswith("alyonka"):
            # Fingerprints are an overlay. Preserve the ridge/valley pattern
            # by subtracting the measured ink instead of interpolating across it.
            ridge = np.clip((gloss-202)/24, 0, 1)
            fingerprint = expand(gloss > 218, 6)
            clean[fingerprint] = (gloss-delta*old_ink*(1-ridge))[fingerprint]
            new_ink *= 1-ridge
    changed = valid & (marks | (new_ink > .04))
    result = rgb.copy()
    adjusted = np.clip(clean+new_ink*delta, gloss[valid].min(), gloss[valid].max())
    difference = adjusted-gloss
    if brushed:
        # Some measured metal deltas are below a single 8-bit code. Dither
        # the fractional part deterministically so rounding cannot discard
        # an entire inscription before BC1 encoding.
        difference += np.random.default_rng(17).uniform(-.5, .5, gloss.shape)
    shift = np.rint(difference).astype(np.int16)
    result[changed] = np.clip(rgb[changed]+shift[changed, None], 0, 255)
    return result, delta


def localize_gloss(gloss, diffuse, localized, mask, name, regions):
    source = np.asarray(gloss.convert("RGB"))
    old, new = np.asarray(diffuse), np.asarray(localized)
    edited = np.asarray(mask)
    output = source.copy()
    measurements = {}
    for region in regions:
        shared = name != region["source_texture"]
        if shared and name not in region.get("shared_targets", {}):
            continue
        panel = region["crop_id"]
        if panel == "alyonka_chocolate_emboss":
            # The chocolate is a flat gloss surface. Only the normals carry the stamp.
            continue
        boxes = region["shared_targets"][name]["boxes"] if shared else region["edit_boxes"]
        if panel == "alyonka_back_top":
            # Separate the black address, oval and orange banner: each has
            # a different ink and even the sign of the gloss delta differs.
            boxes = [(625, 112, 772, 174), boxes[1], (551, 126, 625, 170), (548, 174, 772, 204)]
        for i, box in enumerate(boxes):
            x, y, r, b = box
            area = np.s_[y:b, x:r]
            valid = edited[area] & (np.asarray(piece_mask(region, i, box, shared)) > 0)
            # The lid arc surrounds other pieces. Never fit their ink as part of the arc.
            if not valid.any():
                continue
            brushed = panel.startswith("sprats") and shared
            result, delta = transfer(source[area], old[area], new[area], valid, panel, i, brushed)
            output[area][valid] = result[valid]
            measurements[f"{panel}.{i}"] = delta
    return Image.fromarray(output), Image.fromarray(np.any(output != source, axis=2)), measurements
