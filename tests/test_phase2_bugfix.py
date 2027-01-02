"""Offline five-item gate and independent BC3 channel regressions."""
import numpy as np
import pytest
from PIL import Image

from tools.compression import patch_alpha, patch_rgb
from tools.extraction import Layout
from tools.output import WORKSPACE
from tools.phase1_build import verify
from tools.phase2 import bugfix, build_meds, qa_phase2, surfaces
from tools.verification.qa_gate import read


def test_linear_specular_filter_and_color_isolation():
    layout = Layout(8, 8, "DXT5", 4, True)
    source = bytes(sum(level.size for level in layout.levels()))
    area = Image.new("1", (8, 8))
    area.paste(1, (0, 4, 4, 8))
    rgb = patch_rgb(layout, source, Image.new("RGB", area.size, "orange"), area)
    spec = Image.new("L", area.size, 255)
    spec.paste(0, (0, 4, 2, 8))
    result = patch_alpha(layout, rgb, spec, area)
    assert all(result[i+8:i+16] == rgb[i+8:i+16] for i in range(0, len(rgb), 16))
    assert result[16:64] == source[16:64]
    last = Layout(1, 1, "DXT5", 1, True).preview(result[-16:])
    assert last.getpixel((0, 0))[3] == 32
    assert len(verify(layout, source, result, area, alpha_mask=area)) == 4
    with pytest.raises(ValueError, match="alpha drift"):
        verify(layout, source, result, area)


@pytest.mark.parametrize("offset", [16, 256+16])
def test_rgb_permission_never_enables_remote_alpha(offset):
    layout = Layout(16, 16, "DXT5", 5, True)
    source = bytes(sum(level.size for level in layout.levels()))
    mask = Image.new("1", (16, 16), 1)
    alpha = Image.new("1", mask.size)
    alpha.putpixel((0, 15), 1)
    bad = bytearray(source)
    bad[offset] ^= 1
    with pytest.raises(ValueError, match="alpha drift"):
        verify(layout, source, bad, mask, alpha_mask=alpha)


def test_live_replay_and_slot_coverage():
    folder = WORKSPACE / "phase2"
    report = qa_phase2.focused(folder, sheets=False)
    assert len(report) == 11
    assert sum(len(t["levels"]) for t in report.values()) == 118
    assert sum(len(t["relief"]) for t in report.values()) == 7
    assert {n for n, t in report.items() if t["syncAlpha"]} == surfaces.ALPHA
    assert all(t["protected_differences"] == 0 for t in report.values())
    manifest = read(folder / "manifest.localized.json")
    assert len(manifest["textures"]) == 140
    assert sum(len(t["bindings"]) for t in manifest["textures"]) == 661
    slots = bugfix.entries(folder)
    for name in bugfix.ANALGIN:
        car = [b for b in slots[name]["bindings"] if b["templateId"] == bugfix.CAR]
        assert len(car) == 2 and all(b["role"] == "UsePrefab" for b in car)
    for name in surfaces.ALPHA:
        entry = slots[name]
        layout, raw = build_meds.original(folder, entry)
        data = (folder / entry["file"]).read_bytes()[128:]
        for level in layout.levels():
            a, b = (np.frombuffer(buf[level.span], np.uint8).reshape(-1, 16) for buf in (raw, data))
            assert (a[:, :8] != b[:, :8]).any()
