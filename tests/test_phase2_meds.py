"""Offline medical production checks, including cache identity and SQLite migration."""
import sqlite3
from contextlib import closing
from shutil import copyfile

import numpy as np
from PIL import Image

from tools.output import WORKSPACE
from tools.phase1_build import verify
from tools.phase2 import build_meds, state_db
from tools.phase2.build_all import record
from tools.phase2.med_renderer import panel
from tools.verification.qa_gate import payload, read

ROOT = WORKSPACE / "phase2"


def test_all_medical_bindings_and_secondary_audit():
    inventory, groups, spec = build_meds.catalog(ROOT)
    rows = list(build_meds.batch(ROOT))
    assert len(rows) == 18
    assert len({b["templateId"] for _, _, t, _ in rows for b in t["bindings"]}) == 18
    assert len(groups["item_alusplint_tigzresq_LOD0_diff"]) == 2
    assert read(ROOT / "meds_audit.json") == build_meds.audit(ROOT)
    manifest = read(ROOT / "manifest.localized.json")["textures"]
    staged = {t["name"] for t in manifest[36:67]}
    assert len(staged) == 31 and staged.isdisjoint(spec["no_text"])
    for keys, _, item, maps in rows:
        assert item["name"] in staged
        assert len(item["bindings"]) == sum(b["texture"] in keys for b in inventory["bindings"])
        for key, secondary, sync in maps.values():
            assert sync == (secondary["name"] in staged)
            if sync:
                assert inventory["textures"][key]["sharing"] == "item_unique"
            build_meds.original(ROOT, secondary)


def test_every_stored_chain_and_protected_panel():
    manifest = read(ROOT / "manifest.localized.json")["textures"][36:67]
    actual = {t["name"]: t for t in manifest}
    for _, spec, item, maps in build_meds.batch(ROOT):
        for entry in [item]+[m for _, m, sync in maps.values() if sync]:
            t = actual[entry["name"]]
            assert t == dict(entry, payloadSha256=t["payloadSha256"])
            layout, raw = build_meds.original(ROOT, entry)
            prop = t["bindings"][0]["property"]
            path = ROOT / t["file"]
            data = payload(path, layout, t["payloadSha256"])
            assert data != raw
            with Image.open(path.with_suffix(".mask.png")) as mask:
                stats = verify(layout, raw, data, mask, normal=prop == "_BumpMap",
                               alpha_mask=mask if prop == "_MainTex" and spec.get("syncAlpha") else None)
            assert len(stats) == entry["mipCount"]
            before, after = (build_meds.preview(layout, buf, prop) for buf in (raw, data))
            scale = layout.width/item["width"]
            for p in spec["panels"]:
                a, b = (panel(im, p, scale) for im in (before, after))
                for rect in p["protect"]:
                    box = tuple(round(v*scale) for v in rect)
                    assert a.crop(box).tobytes() == b.crop(box).tobytes()


def test_splint_diagrams_and_balm_arcs():
    specs = read(build_meds.SPEC)["textures"]
    splints = [s["panels"][0] for s in specs if "tigzresq" in s["source_texture"]]
    assert {p["ccw"] for p in splints} == {90, 180}
    assert [line[0] for line in splints[0]["print"]] == [line[0] for line in splints[1]["print"]]
    tin, = [s for s in specs if "golden_star" in s["source_texture"]]
    assert [arc[0] for arc in tin["panels"][0]["arcs"]] == ["골든스타 연고", "베트남산"]


def test_trimadol_removes_rx_and_leaves_a_gap():
    with Image.open(ROOT / "localized/stimulator_trimadol_d.rgb.png") as im:
        gap = np.asarray(im.crop((492, 694, 502, 704))).astype(int)
        label = np.asarray(im.crop((504, 693, 566, 705))).astype(int)
    assert (gap[:, :, 0]-gap[:, :, 1]).max() < 36
    assert (label[:, :, 0]-label[:, :, 1] > 50).sum() > 80


def test_legacy_queue_migration_and_idempotence(tmp_path):
    for name in ("tier1_inventory.json", "stims_audit.json"):
        copyfile(ROOT / name, tmp_path / name)
    inventory, groups, spec = build_meds.catalog(tmp_path)
    path = tmp_path / "tier1_state.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        old = tuple(key for key in state_db.NEXT if key != "no_text")
        for table in state_db.TABLES.values():
            db.execute(f"CREATE TABLE {table}(id TEXT PRIMARY KEY,name TEXT,status TEXT CHECK(status IN {old}))")
        db.execute("CREATE TABLE item_textures(item_id TEXT REFERENCES items(id), "
                   "texture_id TEXT REFERENCES textures(id), role TEXT, property TEXT, "
                   "PRIMARY KEY(item_id,texture_id,role,property))")
        db.execute("INSERT INTO items VALUES ('old','test','released')")
        db.execute("INSERT INTO textures VALUES ('texture','test','qa_passed')")
        db.execute("INSERT INTO item_textures VALUES ('old','texture','Prefab','_MainTex')")
    with closing(state_db.connect(path)) as db:
        assert db.execute("SELECT item_id,texture_id FROM item_textures").fetchall() == [("old", "texture")]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    state_db.synchronize(path, inventory)
    record(tmp_path)
    record(tmp_path)
    with closing(state_db.connect(path)) as db:
        states = dict(db.execute("SELECT id,status FROM textures"))
        assert {k for group in groups.values() for k in group if states[k] == "no_text"} == {
            key for n in spec["no_text"] for key in groups[n]}
        for keys, _, _, maps in build_meds.batch(tmp_path):
            assert all(states[k] == "qa_passed" for k in keys)
            for key, _, sync in maps.values():
                assert states[key] == ("qa_passed" if sync else inventory["textures"][key]["status"])
        assert db.execute("SELECT status FROM items WHERE id='old'").fetchone() == ("released",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
