"""Registered specular and relief transfers for the five live reports."""
import cv2
import numpy as np
from PIL import Image, ImageChops

from tools.compression import patch_alpha, patch_rgb
from tools.pbr.normals import encode_normals, gradients, rms, vectors
from tools.phase2 import med_renderer, food_renderer, illustrated

AI = "item_medkit_LOD0_"
CMS = "item_meds_core_medical_surgical_kit_LOD0_"
GAL = "item_galette_pack_LOD0_"
GLASS = "item_alcohol_vodka_LOD0_"
LOOT = "item_food_vodka_"
PILLS = "item_analgin_LOD0_"
ALPHA = {prefix+"diff" for prefix in (AI, CMS, GAL)}


def byte_image(values):
    return Image.fromarray(np.uint8(np.rint(values.clip(0, 255))))


def expand(hit, radius):
    return illustrated.dilate(np.uint8(hit), radius) > 0


def medical_layers(size, prints):
    ink = np.zeros(size[::-1], np.float32)
    mask = np.zeros_like(ink, bool)
    for panel, area, a in prints:
        x, y, r, b = panel["box"]
        k = -panel["ccw"]//90
        layer = ink[y:b, x:r]
        np.maximum(layer, np.rot90(a, k), out=layer)
        mask[y:b, x:r] |= np.rot90(area, k)
    return ink, mask


def cms(source, prints, gloss, diffuse):
    # Copy the matching weave above the patch, leaving the Star of Life intact.
    panel, hit, ink = prints[0]
    pigment = np.asarray(med_renderer.panel(diffuse, panel))[:, :, 1]
    # Recover the broad dirt gradient from clean nylon around the lettering.
    # Use only high frequencies from the donor to avoid printing the silhouette
    # of the old type in the wrong shade of cloth.
    original = np.float32(med_renderer.panel(source, panel))
    old = expand(pigment > 104, 4)
    blank = np.float32(~old)
    def blur(values):
        return cv2.GaussianBlur(values, (0, 0), 12)
    weights = blur(blank).clip(.001)
    if gloss:
        blank = blank[..., None]
        weights = weights[..., None]
    tone = blur(original*blank)/weights
    canvas = source.copy()
    donor = np.float32(med_renderer.donor(source, panel))
    donor = tone + (donor-blur(donor))*(.84 if gloss else .48)
    fade = np.minimum(1, cv2.distanceTransform(np.uint8(hit), cv2.DIST_L2, 3)/7)
    fade[old] = 1
    if gloss:
        fade = fade[..., None]
    donor = original+(donor-original)*fade
    if gloss:
        # The original transfer is smoother than the woven nylon beneath it.
        target = 55 + .12*(donor-40)
        ink = ink[..., None]
    else:
        target = 150 + .35*(donor-25)
    layer = byte_image(donor + (target-donor)*ink)
    mask = Image.new("1", source.size)
    mask.paste(Image.fromarray(hit), panel["box"])
    canvas.paste(layer, panel["box"], Image.fromarray(hit))
    return canvas, mask


def crackers(source, prints, spec, diffuse):
    old = np.zeros(source.size[::-1], bool)
    ink = np.zeros(old.shape, np.float32)
    for zone, hit, a in prints:
        x, y, r, b = food_renderer.bounds(zone["box"], 2)
        ink[y:b, x:r] = np.maximum(ink[y:b, x:r], a)
        old[y:b, x:r] |= hit
    # Separate the olive stencil from the bright exposed foil using its RGB
    # footprint. Keep the seam, star silhouettes and bare scuffs as donors.
    values = np.asarray(source)
    # Remove partial glyphs wrapping across the seam. Isolate them from the
    # unprinted foil using the diagonal bands of the repeating stencil.
    y, x = np.indices(old.shape)
    seam = ((x < 165) & (y >= 390) & (x+y < 607)) | ((x >= 966) & (y >= 485) & (y < 650))
    old |= seam & expand(values > 212, 2)
    # The stencil repeats every 279 texels. Protect the full five-point
    # silhouettes including the split star and the thin outline at the seam.
    stars = np.zeros(old.shape, np.uint8)
    contour = np.int32([(241, 644), (294, 662), (328, 610), (338, 610),
                        (338, 678), (389, 701), (335, 728), (335, 795),
                        (321, 795), (290, 741), (236, 762), (270, 702)])
    for offset in (-279, 0, 279, 558):
        cv2.fillPoly(stars, [contour+(offset, 0)], 1)
    protected = stars.reshape(256, 4, 256, 4).any((1, 3))
    old &= ~protected.repeat(4, 0).repeat(4, 1)
    food_renderer.protect(old, spec["protect"])
    cleaned = cv2.inpaint(values, np.uint8(old), 4, cv2.INPAINT_NS)
    rgb = np.asarray(diffuse)
    foil = (rgb[:, :, 0].astype(int)-rgb[:, :, 1] >= 6) & (values > 155)
    cleaned[foil] = values[foil]
    old[foil & (ink < .01)] = False
    return byte_image(cleaned+(255.-cleaned)*ink), Image.fromarray(old)


# Top-down diffuse coordinates. The last blue syringe has flat printed ink.
LID = [(68, 806, 336, 866), (42, 732, 366, 776)]
TUBES = [(614, 404, 638, 598), (676, 498, 746, 532),
         (818, 688, 894, 722), (818, 152, 848, 230)]
SYRINGE = (822, 328, 846, 404)


def region(box, scale=1):
    x, y, r, b = (round(v*scale) for v in box)
    return np.s_[y:b, x:r]


def plastic(source, prints, gloss, diffuse):
    ink, coverage = medical_layers((1024, 1024), prints)
    scale = source.width/1024
    ink = cv2.resize(ink, source.size, interpolation=cv2.INTER_AREA)
    hit = np.zeros(ink.shape, bool)
    result = np.float32(source)
    lid = np.asarray(diffuse)[:, :, 1]
    lid = cv2.resize(lid, source.size, interpolation=cv2.INTER_AREA)
    for box in LID + TUBES + [SYRINGE]:
        roi = region(box, scale)
        a = ink[roi]
        tile = result[roi]
        # Opposing bevels bracket the stroke. Use nearby unprinted material
        # for the base, including the original scratches on the lid.
        x, y, r, b = (round(v*scale) for v in box)
        if box in LID:
            highpass = np.float32(lid)-cv2.GaussianBlur(np.float32(lid), (0, 0), 3)
            old = np.zeros_like(hit)
            old[roi] = expand(abs(highpass[roi]) > 6, round(4*scale))
            plate = cv2.inpaint(np.asarray(source), np.uint8(old), 4, cv2.INPAINT_NS)[roi]
            if gloss:
                # Reintroduce fine grain from the unmarked strip between lines.
                sample = result[389:402, x:r]
                grain = sample - cv2.GaussianBlur(sample, (0, 0), 1.3)
                plate = plate + np.resize(grain, tile.shape)*old[roi][..., None]*.55
        elif box in (TUBES[1], TUBES[2]):
            plate = np.median(result[y:b, x-5:x-1], 1)[:, None]
        else:
            plate = np.median(result[y:b, r+1:r+5], 1)[:, None]
        bevel = gradients(cv2.GaussianBlur(a, (0, 0), .52)).sum(2)
        delta = (-11*a+8*bevel) if gloss else (3*a+1.45*bevel)
        if box == SYRINGE:
            delta = (-136 if gloss else -30)*a
        tile[:] = plate + (delta[..., None] if gloss else delta)
        hit[roi] = old[roi] | expand(a > .01, 3) if box in LID else True
    if not gloss:
        # The paper instructions have a faint printed silhouette in alpha.
        roi = region((408, 608, 792, 1024))
        mask = coverage[roi]
        tile = result[roi]
        tile[mask] = cv2.inpaint(tile, np.uint8(mask), 4, cv2.INPAINT_NS)[mask] - 5*ink[roi][mask]
        hit[roi] = mask
    return byte_image(result), Image.fromarray(hit)


def diffuse(layout, raw, spec, canvas, mask, prints):
    data = patch_rgb(layout, raw, canvas, mask)
    if not spec.get("syncAlpha"):
        return data, mask, None
    name = spec["source_texture"]
    source = layout.preview(raw).getchannel("A")
    if name == GAL+"diff":
        plate, alpha_mask = crackers(source, prints, spec, layout.preview(raw))
    elif name == CMS+"diff":
        plate, alpha_mask = cms(source, prints, False, layout.preview(raw))
    elif name == AI+"diff":
        plate, alpha_mask = plastic(source, prints, False, layout.preview(raw))
    else:
        raise ValueError(f"Unknown specular print: {name}")
    data = patch_alpha(layout, data, plate, alpha_mask)
    return data, ImageChops.logical_or(mask, alpha_mask), alpha_mask


def glass_plate(xy):
    # The glass has a smooth underlying curvature. Identify the old raised
    # strokes from their high-frequency tangent deviations, including counters.
    smooth = cv2.GaussianBlur(xy, (0, 0), 5)
    return expand(np.max(abs(xy-smooth), 2) > .09, 4)


def glass_print(spec, prints):
    (zone, ink), = [(z, p[2]) for z, p in zip(spec["zones"], prints, strict=True) if z.get("glass")]
    return zone, ink


def glass_diffuse(base, canvas, mask, zone, ink, normal):
    roi = region(zone["box"])
    old = glass_plate(vectors(normal)[roi][:, :, :2])
    hit = old | expand(ink > .02, 2)
    rgb = np.array(canvas)
    raw = np.asarray(base)[roi]
    plate = np.float32(cv2.inpaint(raw, np.uint8(old), 4, cv2.INPAINT_NS))
    grain = np.random.default_rng(457).normal(0, 8, old.shape)
    slope = gradients(cv2.GaussianBlur(ink, (0, 0), .7)).sum(2)
    plate += (grain*old + 38*ink + 11*slope)[..., None]
    rgb[roi] = np.where(hit[..., None], np.asarray(byte_image(plate)), raw)
    edited = np.array(mask)
    edited[roi] = hit
    return Image.fromarray(rgb), Image.fromarray(edited)


def relief(layout, raw, regions):
    """Fit measured RMS per impression after quantization, in Unity tangent space."""
    if layout.format != "DXT5" or layout.srgb:
        raise ValueError("Expected linear DXT5nm")
    original = vectors(layout.preview(raw))[:, :, :2]
    xy = original.copy()
    hit = np.zeros(xy.shape[:2], bool)
    targets = []
    for box, ink, glass in regions:
        roi = region(box)
        tile = original[roi]
        if glass:
            old = glass_plate(tile)
            plate = np.stack([cv2.inpaint(np.ascontiguousarray(c), np.uint8(old), 5,
                                          cv2.INPAINT_NS) for c in tile.transpose(2, 0, 1)], 2)
            hit[roi] = old | expand(ink > .005, 3)
        else:
            x, y, r, b = box
            # Preserve any mould ridges running across the cylindrical cases.
            if x < 200:
                plate = np.median(original[390:402, x:r], 0, keepdims=True)
            elif r-x < b-y:
                plate = np.median(original[y:b, r:r+2], 1, keepdims=True)
            else:
                plate = np.median(original[y:b, x-4:x], 1, keepdims=True)
            hit[roi] = True
        # Positive divergence on the raised source strokes means -dH/dx,
        # +dH/dy with top-down image rows. Keep the same convention on inserts.
        slope = gradients(cv2.GaussianBlur(ink, (0, 0), .48))
        slope[:, :, 0] *= -1
        slope[~hit[roi]] = 0
        depth = rms(tile-plate)
        if not depth or not rms(slope):
            raise ValueError(f"Missing impression at {box}")
        targets.append((box, plate, slope*(depth/rms(slope)), depth))
    mask = Image.fromarray(hit)
    for _ in range(5):
        for box, plate, slope, depth in targets:
            target = plate+slope
            xy[region(box)] = target/np.maximum(1, np.linalg.norm(target, axis=2, keepdims=True))
        data = encode_normals(layout, raw, xy, mask)
        decoded = vectors(layout.preview(data))[:, :, :2]
        measurements = []
        for box, plate, slope, depth in targets:
            actual = decoded[region(box)]-plate
            if (actual*slope).sum(0).sum(0).min() <= 0:
                raise ValueError(f"Inverted normal at {box}")
            value = rms(actual)
            measurements.append(dict(box=box, source=depth, decoded=value))
            slope *= depth/value
        if all(abs(m["decoded"]/m["source"]-1) < .002 for m in measurements):
            break
    return data, mask, measurements


def loot_gloss(base, spec, fonts):
    zone, = [z for z in spec["zones"] if z.get("repair") == "gilt"]
    x, y, r, b = zone["box"]
    ink = illustrated.lettering(zone, (r-x, b-y), fonts)
    # The script sits between the crest and the three medals.
    rgb = np.array(base)
    tile = rgb[y:b, x:r]
    old = expand(tile[:, :, 1] < 139, 1)
    old[40:, 53:] = False
    old[:5, :27] = False
    hit = np.zeros(base.size[::-1], bool)
    hit[y:b, x:r] = old | (ink > .01)
    clean = cv2.inpaint(rgb, np.uint8(hit), 3, cv2.INPAINT_NS)
    tile[:] = np.asarray(byte_image(clean[y:b, x:r]*(1-ink[..., None])+80*ink[..., None]))
    return Image.fromarray(rgb), Image.fromarray(hit)


def analgin(layout, raw, approved):
    # Measure knockout and ink coverage from the approved 2x diffuse artwork,
    # never from the old gloss. Rebuild both complete bars and all fine print.
    art = np.float32(approved.convert("RGB").resize((512, 256), Image.Resampling.LANCZOS))
    rgb = np.array(layout.preview(raw).convert("RGB"))
    hit = np.zeros(rgb.shape[:2], bool)
    samples = [(204, 300), (248, 300)]
    dark, light = [np.float32(rgb[y, x]) for x, y in samples]
    bars = [(22, 297, 244, 360), (269, 417, 490, 480)]
    copy = [(19, 376, 128, 430), (19, 430, 244, 493),
            (266, 293, 378, 346), (266, 346, 489, 413)]
    for box in bars + copy:
        x, y, r, b = box
        red, green, _ = art[y-256:b-256, x:r].transpose(2, 0, 1)
        if box in bars:
            alpha = ((red-12)/85).clip(0, 1)
            plate, ink = dark, light
        else:
            alpha = ((green-red-14)/33).clip(0, 1)
            plate, ink = light, dark
        hit[y:b, x:r] = True
        # Keep the decoded BC1 endpoints neutral on untouched foil and ink.
        rgb[y:b, x:r] = np.rint(plate+(ink-plate)*alpha[..., None])
    # Both barcode reservations end partway through a BC1 block.
    hit[376:432, 140:248] = False
    hit[292:348, 388:496] = False
    mask = Image.fromarray(hit)
    output = bytearray(patch_rgb(layout, raw, Image.fromarray(rgb), mask))
    # Reuse uniform source BC1 blocks verbatim to avoid a small RGB565 tint
    # shift across the clean plate. Only fully edited, flat blocks qualify.
    blocks = np.frombuffer(output, "<u8", 128*128).reshape(128, 128)
    for x, y in samples:
        color = rgb[y, x]
        uniform = hit & (rgb == color).all(2)
        flat = uniform[::-1].reshape(128, 4, 128, 4).all((1, 3))
        blocks[flat] = np.frombuffer(raw, "<u8", 128*128).reshape(128, 128)[127-y//4, x//4]
    return bytes(output), mask
