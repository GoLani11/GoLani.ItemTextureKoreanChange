"""Patch BC color blocks without filtering or recompressing specular alpha."""

from collections.abc import Iterator

import cv2
import etcpak
import numpy as np
import texture2ddecoder
from numpy.typing import NDArray
from PIL import Image

from tools.extraction import Layout, Level

FloatImage = NDArray[np.float32]
Mask = NDArray[np.bool_]


def to_linear(rgb: FloatImage) -> FloatImage:
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def from_linear(rgb: FloatImage) -> FloatImage:
    return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)


def mipmaps(layout: Layout, image: Image.Image, mask: Image.Image) -> Iterator[tuple[Level, FloatImage, Mask]]:
    """Input is upright. Downsample in Unity row order with area-weighted RGB and any-hit masks."""
    if image.size != (layout.width, layout.height) or mask.size != image.size:
        raise ValueError("Image and mask must match the original dimensions")
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)[::-1] / 255
    if layout.srgb:
        rgb = to_linear(rgb)
    edited = np.asarray(mask.convert("L"))[::-1] != 0
    for level in layout.levels():
        size = (level.width, level.height)
        if rgb.shape[:2] != size[::-1]:
            rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
            edited = cv2.resize(edited.astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0
        yield level, rgb, edited


def block_mask(mask: Mask) -> Mask:
    h, w = mask.shape
    padded = np.pad(mask, ((0, -h % 4), (0, -w % 4)))
    return padded.reshape(padded.shape[0] // 4, 4, -1, 4).any(axis=(1, 3)).ravel()


def refine_bc3(pixels, selected, dest):
    """Try actual RGB endpoints on blocks where the channels vary in opposite
    directions (purple print on mint). Keep only lower-error encodings."""
    h, w = pixels.shape[:2]
    blocks = pixels.reshape(h//4, 4, w//4, 4, 3).swapaxes(1, 2).reshape(-1, 16, 3)
    ids = np.flatnonzero(selected)
    # Chunk to keep the palette search bounded on large edits.
    for offset in range(0, len(ids), 4096):
        ix = ids[offset:offset+4096]
        rgb = blocks[ix].astype(np.int32)
        axis = np.ptp(rgb, axis=1).argmax(axis=1)
        rows = np.arange(len(ix))
        values = rgb[rows, :, axis]
        lo = rgb[rows, values.argmin(1)]
        hi = rgb[rows, values.argmax(1)]
        mixed = (lo > hi).any(1)
        if not mixed.any():
            continue
        ix, rgb = ix[mixed], rgb[mixed]
        endpoints = np.stack([lo[mixed], hi[mixed]], axis=1)
        q = (endpoints * [31, 63, 31] + 127) // 255
        packed = np.sort(q @ [2048, 32, 1], axis=1)[:, ::-1]
        colors = (packed[:, :, None] >> [11, 5, 0]) & [31, 63, 31]
        a, b = ((colors << [3, 2, 3]) | (colors >> [2, 4, 2])).transpose(1, 0, 2)
        palette = np.stack([a, b, (2*a+b)//3, (a+2*b)//3], axis=1).astype(np.int32)
        errors = ((rgb[:, :, None] - palette[:, None])**2).sum(3)
        bits = errors.argmin(2) @ (1 << (2*np.arange(16)))
        encoded = np.column_stack([packed, bits & 65535, bits >> 16]).astype("<u2").view(np.uint8)
        current = texture2ddecoder.decode_bc3(dest[ix].tobytes(), 4, 4*len(ix))
        decoded = np.frombuffer(current, np.uint8).reshape(-1, 16, 4)[:, :, 2::-1]
        better = errors.min(2).sum(1) < ((rgb-decoded)**2).sum((1, 2))
        dest[ix[better], -8:] = encoded[better]


def patch_rgb(layout: Layout, original: bytes, image: Image.Image, mask: Image.Image) -> bytes:
    """Replace RGB in touched blocks. Ignore edits outside the binary mask."""
    layout.validate(original)
    if layout.format not in ("DXT1", "DXT5"):
        raise ValueError("Patching requires DXT1 or DXT5")
    if mask.size != image.size or image.size != (layout.width, layout.height):
        raise ValueError("Image and mask must match the original dimensions")
    binary = mask.convert("L").point(lambda x: 255 if x else 0)
    base = layout.preview(original).convert("RGB")
    base.paste(image.convert("RGB"), mask=binary)
    output = bytearray(original)
    encode = etcpak.compress_bc3 if layout.format == "DXT5" else etcpak.compress_bc1
    for level, linear, touched in mipmaps(layout, base, binary):
        selected = block_mask(touched)
        if not selected.any():
            continue
        rgb = from_linear(linear) if layout.srgb else linear
        pixels = np.rint(rgb.clip(0, 1) * 255).astype(np.uint8)
        padded = np.pad(pixels, ((0, -level.height % 4), (0, -level.width % 4), (0, 0)), mode="edge")
        h, w = padded.shape[:2]
        rgba = np.full((h, w, 4), 255, dtype=np.uint8)
        rgba[:, :, :3] = padded
        compressed = encode(rgba.tobytes(), w, h)
        new = np.frombuffer(compressed, np.uint8).reshape(-1, layout.block_bytes)
        dest = np.frombuffer(output, np.uint8, level.size, level.offset).reshape(new.shape)
        # BC1 is eight color bytes. BC3 places those same bytes after alpha.
        dest[selected, -8:] = new[selected, -8:]
        if layout.format == "DXT5":
            refine_bc3(padded, selected, dest)
    return bytes(output)
