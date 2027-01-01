"""Offline regressions for registration, color compression and the staging gate."""
from hashlib import sha256

import numpy as np
import pytest
from PIL import Image

from tools.compositing.align_crops import bounds, locate
from tools.compositing.crop_manager import composite, read_specs
from tools.compression import patch_rgb
from tools.extraction import Layout
from tools.verification.qa_gate import payload


def test_letterbox_tracks_both_outer_gold_edges():
    rgb = np.full((160, 300, 3), 29, np.uint8)
    rgb[22:32] = rgb[119:130] = [165, 148, 98]
    rgb[50:60, 40:200] = [205, 157, 111]
    assert bounds("sprats_band_top", rgb) == [0, 22, 300, 130]
    with pytest.raises(ValueError, match="rules"):
        bounds("sprats_band_top", rgb[:100])


def test_template_motion_and_rejected_landmark():
    reference = np.random.default_rng(7).integers(0, 255, (80, 80, 3), dtype=np.uint8)
    translated = np.roll(reference, (-2, 3), axis=(0, 1))
    box = (10, 10, 70, 70)
    np.testing.assert_allclose(locate(reference, translated, box), (3, -2), atol=.05)
    with pytest.raises(ValueError, match="landmark"):
        locate(reference, np.zeros_like(reference), box)


def test_purple_print_on_mint_survives_bc3():
    layout = Layout(4, 4, "DXT5", 1, True)
    panel = Image.new("RGB", (4, 4), (107, 203, 165))
    panel.paste((165, 97, 198), (1, 0, 3, 4))
    data = patch_rgb(layout, bytes(16), panel, Image.new("1", panel.size, 1))
    decoded = layout.preview(data).convert("RGB")
    np.testing.assert_allclose(np.asarray(decoded), np.asarray(panel), atol=5)
    assert data[:8] == bytes(8)


def test_alyonka_artwork_exclusions():
    regions = {r["crop_id"]: r for r in read_specs()["regions"]}
    for key, protected, printed in [
        ("alyonka_back_top", [(x, 204, x+44, 304) for x in (554, 603, 651, 700)],
         [(580, 146), (667, 145), (619, 187), *((x, 316) for x in (573, 622, 670, 718))]),
        ("alyonka_front_text", [(0, 0, 512, 365), (184, 366, 212, 415), (240, 556, 435, 644)],
         [(230, 455), (376, 410), (252, 536)]),
    ]:
        region = regions[key]
        panel = Image.new("RGB", (1024, 1024), "yellow")
        _, mask = composite(panel, region, Image.new("RGB", panel.crop(region["box"]).size),
                            region["source_texture"])
        for box in protected:
            assert mask.crop(box).getbbox() is None
        assert all(mask.getpixel(p) for p in printed)


def test_gate_rejects_header_length_and_hash_corruption(tmp_path):
    layout = Layout(4, 4, "DXT1", 3, True)
    raw = bytes(24)
    digest = sha256(raw).hexdigest()
    dds = layout.dds(raw)
    path = tmp_path / "texture.dds"
    path.write_bytes(dds)
    assert payload(path, layout, digest) == raw
    for bad in (b"!" + dds[1:], dds[:-1], dds + b"x", dds[:-1] + b"x"):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            payload(path, layout, digest)
