"""Alyonka recessed stamp. Atlas coordinates are top down, tangent Y points up."""
import cv2
import numpy as np
from PIL import Image

from tools.compression import block_mask
from tools.extraction import Layout

# Flat interiors, rounded to whole BC blocks before the bevel slopes.
FACES = [(x, y, x1, y+96) for y in (716, 872) for x, x1 in ((672, 800), (848, 972))]


def vectors(rgba):
    xy = np.float32(np.asarray(rgba)[:, :, [3, 1]]) / 127.5 - 1
    z = np.sqrt(np.maximum(0, 1 - (xy**2).sum(2)))
    return np.dstack((xy, z))


def tangent(rgba):
    return Image.fromarray(np.uint8(np.rint((vectors(rgba)+1)*127.5)))


def stamp_depth(crop):
    # Register the four impressions in the approved upright crop. Averaging
    # suppresses the independent cocoa grain without softening thin strokes.
    gray = np.float32(crop.convert("L"))
    stamps = [gray[y:y+82, x:x+127] for y in (58, 212) for x in (38, 212)]
    mean = np.mean(stamps, 0)
    dark = cv2.GaussianBlur(mean, (0, 0), 6) - mean
    _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(dark > 1.6), connectivity=4)
    strokes = (labels > 0) & (stats[labels, cv2.CC_STAT_AREA] >= 48)
    height = np.zeros((1024, 1024), np.float32)
    for y in (728, 882):
        for x in (673, 847):
            height[y:y+82, x:x+127] = strokes
    return cv2.GaussianBlur(height, (0, 0), .82)


def gradients(field):
    return np.stack([cv2.Sobel(field, cv2.CV_32F, 1-i, i) for i in range(2)], axis=2)


def rms(x):
    return float(np.sqrt(np.mean((x**2).sum(2))))


def emboss(rgba, diffuse, crop):
    raw = np.asarray(rgba)
    if not (np.all(raw[:, :, 0] == 255) and
            np.max(abs(raw[:, :, 1].astype(int)-raw[:, :, 2])) <= 8):
        raise ValueError("Unexpected DXT5nm channel layout")
    xy = vectors(rgba)[:, :, :2].copy()
    old_depth = -np.float32(diffuse.convert("L"))
    old_gradient = gradients(old_depth)
    gradient = gradients(stamp_depth(crop))
    mask = np.zeros(xy.shape[:2], bool)
    measurements = []
    for x, y, r, b in FACES:
        face = np.s_[y:b, x:r]
        original = xy[face]
        # The slight tilt near the perimeter varies by column for X and
        # row for Y. Estimate it robustly, then repair only the embossed pixels.
        base = np.empty_like(original)
        base[:, :, 0] = np.median(original[:, :, 0], axis=0)
        base[:, :, 1] = np.median(original[:, :, 1], axis=1)[:, None]
        residual = original-base
        edges = np.max(abs(residual), axis=2) > 3/127.5
        flat = cv2.dilate(np.uint8(edges), np.ones((7, 7), np.uint8)) == 0
        base[flat] = original[flat]
        relief = original-base
        signs = np.sign((relief*old_gradient[face]).sum((0, 1)))
        if tuple(signs) != (1, -1):
            raise ValueError("Unexpected chocolate recess direction")
        target = gradient[face]*signs
        amplitude = rms(relief)
        if not rms(target):
            raise ValueError("Missing localized embossing")
        target *= amplitude/rms(target)
        measurements.append({"box": [x, y, r, b], "mean_xy": original.mean((0, 1)).tolist(),
                             "sign_xy": signs.tolist(), "rms": amplitude,
                             "target_rms": rms(target)})
        xy[face] = base+target
        mask[face] = True
    return xy, Image.fromarray(mask), measurements


def encode_axis(values, alpha):
    """Fit BC3's independent 8-step alpha or 4-step green palette per block."""
    v = values.astype(np.int32)
    scale = 255 if alpha else 63
    low = (v.min(1)*scale+127)//255
    high = (v.max(1)*scale+127)//255
    best = np.full(len(v), 2**31-1)
    result = np.zeros(len(v), dtype="<u8")
    for dl in (-1, 0, 1):
        for dh in (-1, 0, 1):
            lo = np.clip(low+dl, 0, scale)
            hi = np.clip(high+dh, 0, scale)
            if alpha:
                # DXT5 eight-interpolant mode requires endpoint 0 > endpoint 1.
                hi = np.maximum(hi, 1)
                lo = np.minimum(lo, hi-1)
                palette = [hi, lo]+[((7-k)*hi+k*lo)//7 for k in range(1, 7)]
                endpoints = hi | (lo << 8)
                bits, shift = 3, 16
            else:
                # R = 255, B follows G quantized to five bits.
                a, b = (hi << 2) | (hi >> 4), (lo << 2) | (lo >> 4)
                palette = [a, b, (2*a+b)//3, (a+2*b)//3]
                def rgb565(q):
                    return 0xf800 | (q << 5) | ((q*31+31)//63)
                endpoints = rgb565(hi).astype(np.int64) | (rgb565(lo).astype(np.int64) << 16)
                bits, shift = 2, 32
            errors = (v[:, :, None]-np.stack(palette, 1)[:, None, :])**2
            error = errors.min(2).sum(1)
            better = (error < best) & (hi >= lo)
            indices = errors.argmin(2).astype(np.uint64) @ (np.uint64(1) << (bits*np.arange(16, dtype=np.uint64)))
            packed = endpoints.astype(np.uint64) | (indices << shift)
            result[better] = packed[better]
            best[better] = error[better]
    return result


def encode_normals(layout, original, xy, mask):
    """Area filter unit vectors, renormalize and patch just the covered blocks."""
    output = bytearray(original)
    normal = np.dstack((xy, np.sqrt(np.maximum(0, 1-(xy**2).sum(2)))))[::-1]
    hit = np.asarray(mask)[::-1]
    for level in layout.levels():
        w, h = level.width, level.height
        if normal.shape[:2] != (h, w):
            normal = cv2.resize(normal, (w, h), interpolation=cv2.INTER_AREA)
            normal /= np.maximum(1e-8, np.linalg.norm(normal, axis=2, keepdims=True))
            hit = cv2.resize(np.float32(hit), (w, h), interpolation=cv2.INTER_AREA) > 0
        pixels = np.uint8(np.rint((normal[:, :, :2]+1)*127.5))
        # Use the original stored mip for neighbours sharing a boundary block.
        if w < layout.width:
            stored = Layout(w, h, "DXT5", 1, False).preview(original[level.span])
            pixels[~hit] = np.asarray(stored)[::-1][:, :, [3, 1]][~hit]
        padded = np.pad(pixels, ((0, -h % 4), (0, -w % 4), (0, 0)), mode="edge")
        selected = block_mask(hit)
        blocks = padded.reshape((h+3)//4, 4, -1, 4, 2).swapaxes(1, 2).reshape(-1, 16, 2)[selected]
        dest = np.frombuffer(output, "<u8", level.size//8, level.offset).reshape(-1, 2)
        for channel in range(2):
            dest[selected, channel] = encode_axis(blocks[:, :, channel], channel == 0)
    return bytes(output)
