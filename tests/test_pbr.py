"""Independent byte checks on the approved local package and all projected mips."""
from collections import Counter
from hashlib import sha256
from shutil import copyfile

import numpy as np
import pytest
from PIL import Image

from tools.compositing.crop_manager import read_specs
from tools.extraction import Layout
from tools.inventory.catalog import read_json
from tools.output import WORKSPACE
from tools.pbr.normals import FACES, encode_axis, vectors
from tools.pbr.sync_maps import MAPS, NORMAL, extract
from tools.phase1 import IDS
from tools.verification.qa_gate import check

ROOT = WORKSPACE / "phase1"


def test_cold_extraction_and_offline_replay(tmp_path, phase_inventory, monkeypatch):
    for name in ("inventory.json", "manifest.passthrough.json"):
        copyfile(ROOT / name, tmp_path / name)
    originals = tmp_path / "originals"
    originals.mkdir()
    calls = []

    def replay(ids):
        calls.append(set(ids))
        return phase_inventory("phase1", IDS.values())

    monkeypatch.setattr("tools.inventory.scan", replay)
    first = list(extract(tmp_path))
    assert {p.stem for p in originals.glob("*.dds")} == set(MAPS)
    assert list(extract(tmp_path)) == first
    assert calls == [set(IDS.values())]
    (originals / (NORMAL+".dds")).write_bytes(bytes(128))
    with pytest.raises(ValueError):
        list(extract(tmp_path))


def test_complete_gate():
    report = check(ROOT)
    assert report["status"] == "pass"
    totals = report["totals"]
    assert (totals["textures"], totals["mips"], totals["protected_differences"]) == (17, 185, 0)
    assert totals["alpha_verified"] == 611684
    assert all(sum(m["changed"] for m in t["levels"]) for t in report["textures"].values())


def test_inventory_and_block_preservation():
    entries = read_json(ROOT / "manifest.localized.json")["textures"]
    inventory = read_json(ROOT / "inventory.json")["textures"]
    assert Counter(t["bindings"][0]["property"] for t in entries) == {
        "_MainTex": 10, "_SpecMap": 6, "_BumpMap": 1}
    assert {t["name"] for t in entries if t["bindings"][0]["property"] != "_MainTex"} == set(MAPS)
    for t in entries:
        name = t["name"]
        source = inventory[f"{t['cab']}:{t['pathId']}"]
        assert len(source["sharedByTemplates"]) == 1
        assert all(t[k] == source[k] for k in ("name", "width", "height", "format", "sRGB", "mipCount"))
        path = ROOT / t["file"]
        original, edited = [(p.read_bytes()[128:]) for p in (ROOT / "originals" / path.name, path)]
        assert sha256(original).hexdigest() == source["sha256"] == t["originalSha256"]
        assert sha256(edited).hexdigest() == t["payloadSha256"] != t["originalSha256"]
        with Image.open(path.with_suffix(".mask.png")) as image:
            hit = np.asarray(image)[::-1]
        layout = Layout.from_texture(t)
        for mip, level in enumerate(layout.levels()):
            rows, cols = (level.height+3)//4, (level.width+3)//4
            # Each BC block at this mip covers a rectangular tile at mip zero.
            selected = hit.reshape(rows, hit.shape[0]//rows, cols, hit.shape[1]//cols).any((1, 3))
            a, b = [np.frombuffer(data[level.span], np.uint8).reshape(rows, cols, -1)
                    for data in (original, edited)]
            assert np.array_equal(a[~selected], b[~selected]), (name, mip)
            if name == NORMAL:
                assert not t["sRGB"] and layout.format == "DXT5"
                if mip == 0:
                    assert np.any(a[:, :, :8] != b[:, :, :8])
                    assert np.any(a[:, :, 8:] != b[:, :, 8:])
            elif layout.format == "DXT5":
                assert np.array_equal(a[:, :, :8], b[:, :, :8]), (name, mip)


def test_normal_recess_sign_strength_and_flat_faces():
    layout = Layout(1024, 1024, "DXT5", 11, False)
    old, new = [layout.preview((ROOT / folder / (NORMAL+".dds")).read_bytes()[128:])
                for folder in ("originals", "localized")]
    protected = np.ones((1024, 1024), bool)
    for box in FACES:
        x, y, r, b = box
        protected[y:b, x:r] = False
        a, z = (vectors(img.crop(box)) for img in (old, new))
        np.testing.assert_allclose(np.linalg.norm(z, axis=2), 1, atol=1e-6)
        np.testing.assert_allclose(z.mean((0, 1)), a.mean((0, 1)), atol=.003)
        assert .9 < z[:, :, :2].std()/a[:, :, :2].std() < 1.1
        # The old tall loop above the new lettering must be gone.
        assert a[:10, :, 0].std() > .02
        assert z[:10, :, 0].std() < .02
    np.testing.assert_array_equal(np.asarray(old)[protected], np.asarray(new)[protected])
    # The leading stroke of the top-left stamp dips in then rises out.
    assert np.asarray(new)[766, 676:680, 3].max() > 140
    assert np.asarray(new)[766, 681:685, 3].min() < 115


@pytest.mark.parametrize("alpha", [True, False])
def test_bc3_axis_roundtrip(alpha):
    values = np.array([[91, 117, 144, 170]*4], np.uint8)
    encoded = encode_axis(values, alpha).tobytes()
    block = encoded+bytes(8) if alpha else bytes(8)+encoded
    rgba = np.asarray(Layout(4, 4, "DXT5", 1, False).preview(block))
    np.testing.assert_allclose(rgba[:, :, 3 if alpha else 1].ravel(), values[0], atol=6)


def test_sprats_emblem_hits_all_three_atlases():
    region = next(r for r in read_specs()["regions"] if r["crop_id"] == "sprats_band_top")
    for name in [region["source_texture"], *region["shared_targets"]]:
        box = region.get("shared_targets", {}).get(name, {}).get("boxes", region["edit_boxes"])[3]
        with Image.open(ROOT / "localized" / (name+".mask.png")) as mask:
            assert np.asarray(mask.crop(box)).mean() > .25
