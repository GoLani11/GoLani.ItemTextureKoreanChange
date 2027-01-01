import struct

import numpy as np
import pytest
from PIL import Image
from UnityPy.helpers.TypeTreeNode import TypeTreeNode
from UnityPy.streams import EndianBinaryReader

from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.inventory.catalog import select_items
from tools.unity_compat import unity6_reader


def test_shim_restores_on_failure_and_delegates_v22():
    original = TypeTreeNode.parse_blob
    blob = struct.pack("<IIHBBIIiiiQ", 1, 9, 1, 0, 0, 0, 4, 4, 0, 0, 0) + b"int\0Base\0"
    with pytest.raises(ValueError, match="Invalid v23"):
        with unity6_reader():
            assert TypeTreeNode.parse_blob(EndianBinaryReader(blob, "<"), 22).m_Type == "int"
            header = struct.pack("<16xI4sI", len(blob) + 8, b"mhtt", 23)
            reader = EndianBinaryReader(header + blob + b"tail", "<")
            assert TypeTreeNode.parse_blob(reader, 23).m_Name == "Base"
            assert reader.read(4) == b"tail"
            TypeTreeNode.parse_blob(EndianBinaryReader(header + blob[:-1], "<"), 23)
    assert TypeTreeNode.parse_blob == original


def test_category_descendants_and_duplicate_templates():
    items = {"base": {}, "child": {"_parent": "base"},
             "a": {"_parent": "child", "_type": "Item"},
             "b": {"_parent": "base", "_type": "Item"},
             "c": {"_parent": "c", "_type": "Item"}}
    assert select_items(items, ["a"], ["base"]) == ["a", "b"]
    with pytest.raises(ValueError, match="Unknown"):
        select_items(items, ["unknown"], [])


@pytest.mark.parametrize("fmt,block,dxgi", [("DXT1", 8, 72), ("DXT5", 16, 78), ("BC7", 16, 99)])
def test_dx10_and_incomplete_blocks(fmt, block, dxgi):
    layout = Layout(9, 5, fmt, 4, True)
    raw = bytes((6 + 1 + 1 + 1) * block)
    dds = layout.dds(raw, dx10=True)
    assert dds[84:88] == b"DX10"
    assert struct.unpack_from("<5I", dds, 128) == (dxgi, 3, 0, 1, 0)
    assert dds[148:] == raw
    for bad in (raw[:-1], raw + b"x"):
        with pytest.raises(ValueError, match="expected"):
            layout.dds(bad)


@pytest.mark.parametrize("fmt", ["DXT1", "DXT5"])
def test_partial_block_single_pixel_and_empty_mask(fmt):
    layout = Layout(9, 5, fmt, 4, True)
    n = layout.block_bytes
    raw = bytes(n * 9)
    image = Image.new("RGB", (9, 5), "red")
    mask = Image.new("1", image.size)
    assert patch_rgb(layout, raw, image, mask) == raw
    mask.putpixel((8, 0), 1)
    result = patch_rgb(layout, raw, image, mask)
    assert result[:5*n] == raw[:5*n]
    assert result[5*n:6*n] != raw[5*n:6*n]
    # Unmasked pixels even in a touched block must not be taken from the edit.
    single = Image.new("RGB", image.size)
    single.putpixel((8, 0), (255, 0, 0))
    assert result == patch_rgb(layout, raw, single, mask)


@pytest.mark.parametrize("srgb,expected", [(True, 188), (False, 128)])
def test_filtered_mip_uses_linear_light_not_specular_alpha(srgb, expected):
    layout = Layout(2, 2, "DXT5", 2, srgb)
    image = Image.new("RGB", (2, 2))
    image.paste("white", (0, 0, 1, 2))
    mask = Image.new("1", image.size, 1)
    zero = patch_rgb(layout, bytes(32), image, mask)
    opaque = patch_rgb(layout, bytes([255]) * 32, image, mask)
    assert zero[24:] == opaque[24:]
    last = Layout(1, 1, "DXT5", 1, srgb).preview(zero[16:])
    np.testing.assert_allclose(last.getpixel((0, 0))[:3], expected, atol=6)
