"""Offline Phase 1 acceptance checks, with temporary simulated print approvals."""
from hashlib import sha256
from shutil import copyfile, copytree

import numpy as np
import pytest
from PIL import Image, ImageChops

from tools.compositing.crop_manager import AI, composite, export, read_specs, rotate, upright, upright_boxes
from tools.extraction import Layout
from tools.inventory.catalog import read_json
from tools.output import WORKSPACE
from tools.phase1_build import build, verify

SOURCE = WORKSPACE / "phase1"


def test_upright_quarter_turns_and_masked_inverse():
    image = Image.new("RGB", (32, 24))
    image.putpixel((4, 8), (255, 0, 0))
    for angle, corner in [(0, (0, 0)), (90, (7, 0)), (-90, (0, 11)), (180, (11, 7))]:
        region = dict(box=[4, 8, 16, 16], rotate_to_upright_deg=angle, source_texture="a",
                      edit_boxes=[[4, 8, 16, 16]], keep_regions=[[8, 8, 12, 12]])
        crop = upright(image, region)
        assert upright_boxes(region) == [[0, 0, crop.width, crop.height]]
        assert crop.getpixel(corner) == (255, 0, 0)
        assert rotate(crop, -angle).tobytes() == image.crop(region["box"]).tobytes()
        same, _ = composite(image, region, crop, "a")
        assert same.tobytes() == image.tobytes()
        new, mask = composite(image, region, Image.new("RGB", (27, 32), "blue"), "a")
        assert 0 < mask.getpixel((4, 8)) < 255
        assert not np.any(np.asarray(mask)[8:12, 8:12])
        assert np.array_equal(np.asarray(new)[np.asarray(mask) == 0], np.asarray(image)[np.asarray(mask) == 0])


@pytest.mark.parametrize("fmt", ["DXT1", "DXT5"])
def test_verifier_catches_corruption(fmt):
    layout = Layout(16, 8, fmt, 5, True)
    raw = bytes(sum(level.size for level in layout.levels()))
    mask = Image.new("1", (16, 8))
    mask.putpixel((0, 7), 1)
    bad = bytearray(raw)
    bad[layout.block_bytes + 1] = 1
    with pytest.raises(ValueError, match="Untouched"):
        verify(layout, raw, bad, mask)
    if fmt == "DXT5":
        bad = bytearray(raw)
        bad[-16] = 1
        with pytest.raises(ValueError, match="alpha"):
            verify(layout, raw, bad, mask)


def test_offline_pipeline(tmp_path):
    for name in ("manifest.passthrough.json", "inventory.json", "available_korean_fonts.json"):
        copyfile(SOURCE / name, tmp_path / name)
    copytree(SOURCE / "originals", tmp_path / "originals")
    export(tmp_path)
    specs = read_specs()
    crops = read_json(tmp_path / "crops_in/crops_manifest.json")["crops"]
    assert len(crops) == 13
    assert len({r["crop_id"] for r in specs["regions"]}) == 21
    with pytest.raises(ValueError, match="Missing approvals"):
        build(tmp_path, require_complete=True)
    preview = build(tmp_path)
    assert len(preview["pending"]) == 12
    assert sum(len(t["applied"]) for t in preview["textures"].values()) == 9
    for c in crops:
        with Image.open(tmp_path / "crops_in" / c["file"]) as img:
            assert img.size == (c["width"], c["height"])
            assert all(text in c["prompt"] for text in c["target_text"])
            for source, dest in zip(c["edit_boxes"], c["upright_edit_boxes"], strict=True):
                with Image.open(SOURCE / "originals" / (c["source_texture"] + ".rgb.png")) as rgb:
                    box_mask = Image.new("L", rgb.size)
                    box_mask.paste(255, tuple(source))
                    assert upright(box_mask, c).resize(img.size, Image.Resampling.NEAREST).getbbox() == tuple(dest)
            target = tmp_path / "crops_out" / c["file"]
            if c["crop_id"] == "alyonka_chocolate_emboss":
                copyfile(SOURCE / "crops_out" / c["file"], target)
            else:
                ImageChops.invert(img).save(target)
    final = build(tmp_path, require_complete=True)
    assert not final["pending"]
    assert final["textures"]["stimulator_SJ6"] == preview["textures"]["stimulator_SJ6"]
    manifest = read_json(tmp_path / "manifest.localized.json")
    assert manifest["mode"] == "localized" and len(manifest["textures"]) == 17
    for t in manifest["textures"]:
        path = tmp_path / t["file"]
        name = t["name"]
        payload = path.read_bytes()[128:]
        assert sha256(payload).hexdigest() == t["payloadSha256"] != t["originalSha256"]
        decoded = Layout.from_texture(t).preview(payload).convert("RGB")
        with Image.open(path.with_suffix(".rgb.png")) as image:
            assert image.tobytes() == decoded.tobytes()
        with Image.open(tmp_path / "originals" / (name + ".rgb.png")) as original:
            for region in specs["regions"]:
                target = region.get("shared_targets", {}).get(name)
                if region["source_texture"] != name and not target:
                    continue
                for box in (target or region)["keep_regions"]:
                    assert decoded.crop(box).tobytes() == original.crop(box).tobytes()
                if region["track"] == AI:
                    for box in (target["boxes"] if target else region["edit_boxes"]):
                        assert decoded.crop(box).tobytes() != original.crop(box).tobytes()
