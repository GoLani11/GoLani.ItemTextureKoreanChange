"""Replay the injector workflow without a game installation."""
from contextlib import closing
from shutil import copyfile

import pytest
from PIL import Image

from tools.extraction import Layout
from tools.output import WORKSPACE
from tools.phase1_build import verify
from tools.phase2 import build_stims, state_db
from tools.phase2.build_all import record
from tools.phase2.qa_phase2 import inspect
from tools.phase2.stim_renderer import faces, permissions
from tools.verification.qa_gate import payload, read

ROOT = WORKSPACE / "phase2"


def test_inventory_binding_coverage():
    inventory = read(ROOT / "tier1_inventory.json")
    entries = list(build_stims.batch(ROOT))
    ids = {a["templateId"] for _, _, a in entries}
    borrowed = {k for k, i in inventory["templates"].items() if "obdolbos" in i["name"]}
    assert len(entries) == len(ids) == 19
    assert len({e["file"] for e, _, _ in entries}) == 19
    for entry, specs, audit in entries:
        assert entry["name"] not in build_stims.RESERVED
        assert all(len(s["typesetting"]) == len(s["target_text"]) for s in specs)
        expected = [b for b in inventory["bindings"] if b["texture"] in audit["textures"]
                    and b["templateId"] in ids | borrowed]
        assert entry["bindings"] == [{k: b[k] for k in build_stims.BINDING} for b in expected]
        assert all(b["property"] == "_MainTex" for b in expected)
        if "2A2" in entry["name"]:
            assert len(audit["textures"]) == 2
            assert {b["role"] for b in expected} == {"Prefab", "UsePrefab"}
            assert "+" not in entry["file"]


def test_both_propital_prints_and_protected_regions():
    _, specs, _ = next(row for row in build_stims.batch(ROOT) if row[0]["name"] == "stimulator_propital")
    assert len(specs) == 2
    allowed = permissions((1024, 1024), specs)
    assert allowed.getpixel((710, 810)) and allowed.getpixel((640, 650))
    assert not allowed.crop((610, 930, 690, 1024)).getbbox()
    for _, regions, _ in build_stims.batch(ROOT):
        allowed = permissions((1024, 1024), regions)
        for spec in regions:
            for box in spec["keep_regions"]:
                assert not allowed.crop(box).getbbox()


def test_injector_replay_and_phase1_identity():
    manifest = read(ROOT / "manifest.localized.json")
    previous = read(WORKSPACE / "phase1/manifest.localized.json")
    for actual, prior in zip(manifest["textures"][:17], previous["textures"], strict=True):
        if prior["name"].startswith("item_analgin_"):
            assert actual["name"] == prior["name"]
            assert all(b in actual["bindings"] for b in prior["bindings"])
            assert len(actual["bindings"]) == len(prior["bindings"])+2
            assert (actual["payloadSha256"] == prior["payloadSha256"]) == prior["name"].endswith("_diff")
        else:
            assert actual == prior
    assert len(manifest["textures"]) == 140
    fonts = faces(WORKSPACE / "phase1")
    for t, (entry, specs, audit) in zip(manifest["textures"][17:36], build_stims.batch(ROOT), strict=True):
        assert t == dict(entry, payloadSha256=t["payloadSha256"])
        report, _ = inspect(ROOT, t, specs, audit, fonts)
        assert len(report["levels"]) == 11
        assert sum(level["alpha_verified"] for level in report["levels"]) == 87383
        assert report["protected_differences"] == 0


def test_detects_alpha_and_remote_mip_corruption():
    entry, _, _ = next(build_stims.batch(ROOT))
    layout = Layout.from_texture(entry)
    data = payload(ROOT / "originals" / (entry["name"]+".dds"), layout, entry["originalSha256"])
    mask = Image.new("1", (1024, 1024))
    mask.putpixel((0, 1023), 1)
    for offset, message in [(0, "alpha drift"), (list(layout.levels())[4].offset+24, "Untouched block")]:
        damaged = bytearray(data)
        damaged[offset] ^= 1
        with pytest.raises(ValueError, match=message):
            verify(layout, data, damaged, mask)


def test_queue_update_is_idempotent_and_includes_graffiti(tmp_path):
    for filename in ("tier1_inventory.json", "stims_audit.json"):
        copyfile(ROOT / filename, tmp_path / filename)
    db_path = tmp_path / "tier1_state.sqlite"
    state_db.synchronize(db_path, read(tmp_path / "tier1_inventory.json"))
    record(tmp_path)
    record(tmp_path)
    with closing(state_db.connect(db_path)) as db:
        items = dict(db.execute("SELECT id,status FROM items"))
        textures = dict(db.execute("SELECT id,status FROM textures"))
        for row in read(tmp_path / "stims_audit.json")["labels"]:
            expected = "phase1_done" if row["name"] == "stimulator_SJ6" else "qa_passed"
            assert items[row["templateId"]] == expected
            assert all(textures[key] == expected for key in row["textures"])
