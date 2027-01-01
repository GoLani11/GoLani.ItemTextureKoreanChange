"""DDS for Unity's raw block rows. Only the human-facing PNGs are flipped."""

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import texture2ddecoder
from PIL import Image

# Block bytes and DXGI_FORMAT values for UNORM and UNORM_SRGB.
FORMATS = {"DXT1": (8, 71, 72), "DXT5": (16, 77, 78), "BC7": (16, 98, 99)}


@dataclass(frozen=True)
class Level:
    width: int
    height: int
    offset: int
    size: int

    @property
    def span(self) -> slice:
        return slice(self.offset, self.offset + self.size)


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    format: str
    mip_count: int
    srgb: bool

    def __post_init__(self) -> None:
        if self.format not in FORMATS:
            raise ValueError(f"Unsupported texture format {self.format}")
        if min(self.width, self.height) < 1 or not 1 <= self.mip_count <= max(self.width, self.height).bit_length():
            raise ValueError("Invalid dimensions or mip count")

    @classmethod
    def from_texture(cls, tex: dict[str, Any]) -> "Layout":
        return cls(tex["width"], tex["height"], tex["format"], tex["mipCount"], tex["sRGB"])

    @property
    def block_bytes(self) -> int:
        return FORMATS[self.format][0]

    def levels(self) -> Iterator[Level]:
        w, h, offset = self.width, self.height, 0
        for _ in range(self.mip_count):
            size = ((w + 3) // 4) * ((h + 3) // 4) * self.block_bytes
            yield Level(w, h, offset, size)
            w, h, offset = max(1, w // 2), max(1, h // 2), offset + size

    def validate(self, data: bytes) -> None:
        expected = sum(level.size for level in self.levels())
        if len(data) != expected:
            raise ValueError(f"{self.format} mip chain expected {expected} bytes, got {len(data)}")

    def dds(self, data: bytes, *, dx10: bool = False) -> bytes:
        self.validate(data)
        dx10 = dx10 or self.format == "BC7"
        fourcc = b"DX10" if dx10 else self.format.encode("ascii")
        flags, caps = 0x81007, 0x1000  # CAPS | HEIGHT | WIDTH | PIXELFORMAT | LINEARSIZE
        if self.mip_count > 1:
            flags |= 0x20000
            caps |= 0x400008
        header = struct.pack("<4s7I44x2I4s20xI16x", b"DDS ", 124, flags, self.height,
                             self.width, next(self.levels()).size, 0, self.mip_count,
                             32, 4, fourcc, caps)
        if dx10:
            dxgi = FORMATS[self.format][2 if self.srgb else 1]
            header += struct.pack("<5I", dxgi, 3, 0, 1, 0)  # one Texture2D
        return header + data

    def preview(self, data: bytes) -> Image.Image:
        self.validate(data)
        decoder = {"DXT1": texture2ddecoder.decode_bc1, "DXT5": texture2ddecoder.decode_bc3,
                   "BC7": texture2ddecoder.decode_bc7}[self.format]
        pixels = decoder(data[next(self.levels()).span], self.width, self.height)
        rgba = Image.frombytes("RGBA", (self.width, self.height), pixels, "raw", "BGRA")
        return rgba.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    def extract(self, data: bytes, target: Path) -> None:
        target.write_bytes(self.dds(data))
        image = self.preview(data)
        image.convert("RGB").save(target.with_suffix(".rgb.png"))
        image.getchannel("A").save(target.with_suffix(".alpha.png"))
