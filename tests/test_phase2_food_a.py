"""Offline food atlas, source coverage, registration and queue regressions."""
from collections import Counter
from contextlib import closing
from shutil import copyfile

from PIL import Image

from tools.output import WORKSPACE
from tools.phase1_build import verify
from tools.phase2 import build_food_a as food, state_db
from tools.phase2.build_all import record
from tools.phase2.food_renderer import bounds
from tools.verification.qa_gate import payload, read

ROOT = WORKSPACE / "phase2"


def test_food_inventory_and_full_prefab_map_audit():
    inventory, groups, spec = food.catalog(ROOT)
    rows = list(food.batch(ROOT))
    assert len(rows) == 27
    assert len(groups["item_food_sausage_LOD0_diff"]) == 2
    owners = {s["templateId"] for _, s, _, _ in rows}
    assert len(owners) == 25
    assert food.RAT not in owners
    audit = food.audit(ROOT)
    assert audit == read(ROOT / "food_a_audit.json")
    maps = audit["auxiliary"] + [m for row in audit["packaging"] for m in row["secondary"]]
    assert len(maps) == 74
    assert {a["key"] for a in maps} == {
        key for owner in owners for group in inventory["templates"][owner]["secondaryMaps"].values()
        for key in group}
    assert Counter(m["action"] for m in maps) == {"shared": 12, "text_free": 49, "sync": 13}
    manifest = read(ROOT / "manifest.localized.json")["textures"]
    assert len({b["templateId"] for t in manifest for b in t["bindings"]}) == 85
    names = {e["name"] for e in manifest[67:107]}
    assert len(names) == 40 and names.isdisjoint(spec["no_text"])
    for m in maps:
        assert (m["name"] in names) == (m["action"] == "sync")
        t = inventory["textures"][m["key"]]
        assert (m["action"] == "shared") == (t["sharing"] == "shared")
        food.original(ROOT, food.entry(inventory, [m["key"]], m["property"]))


def test_runtime_chains_bindings_and_protected_art():
    manifest = read(ROOT / "manifest.localized.json")["textures"][67:107]
    actual = {e["name"]: e for e in manifest}
    assert Counter(e["bindings"][0]["property"] for e in manifest) == {
        "_MainTex": 27, "_SpecMap": 10, "_BumpMap": 3}
    for _, spec, primary, maps in food.batch(ROOT):
        for entry in [primary] + [s for _, s, sync in maps.values() if sync]:
            item = actual[entry["name"]]
            assert item == dict(entry, payloadSha256=item["payloadSha256"])
            assert {b["templateId"] for b in item["bindings"]} == {spec["templateId"]}
            prop = item["bindings"][0]["property"]
            layout, raw = food.original(ROOT, item)
            path = ROOT / item["file"]
            data = payload(path, layout, item["payloadSha256"])
            assert data != raw
            with Image.open(path.with_suffix(".mask.png")) as mask:
                stats = verify(layout, raw, data, mask, normal=prop == "_BumpMap",
                               alpha_mask=mask if prop == "_MainTex" and spec.get("syncAlpha") else None)
            assert len(stats) == item["mipCount"]
            before, after = (layout.preview(buf) for buf in (raw, data))
            for rect in spec["protect"]:
                box = bounds(rect, layout.width/512)
                assert before.crop(box).tobytes() == after.crop(box).tobytes()
    ice = actual["item_icegeen_LOD0_diff"]
    assert {b["templateId"] for b in ice["bindings"]} == {"575062b524597720a31c09a1"}
    assert not any("icegeen" in name and name != ice["name"] for name in actual)
    with Image.open((ROOT / ice["file"]).with_suffix(".mask.png")) as mask:
        assert not mask.crop((0, 576, 1024, 1024)).getbbox()


def test_opposing_pouch_faces_and_matching_product_variants():
    specs = {s["source_texture"]: s for s in read(food.SPEC)["textures"]}
    water = specs["item_drink_water_ration_LOD0_diff"]
    assert [view[4] for view in water["views"][:2]] == [90, -90]
    for z in water["zones"]:
        if z["text"] and z["box"][1] > 40:
            assert z["angle"] == (-90 if z["box"][1] < 256 else 90)
    for prefix in ("item_food_mayo", "item_food_gigabeef"):
        first, second = [s for name, s in specs.items() if name.startswith(prefix)]
        assert [z["text"] for z in first["zones"]] == [z["text"] for z in second["zones"]]
    bottle = specs["item_water_bottle_LOD0_diff"]
    assert any(z.get("specOnly") and "gloss" in z for z in bottle["zones"])


def test_food_queue_and_track_a_are_disjoint_and_idempotent(tmp_path):
    for name in ("tier1_inventory.json", "stims_audit.json"):
        copyfile(ROOT / name, tmp_path / name)
    inventory, groups, spec = food.catalog(tmp_path)
    path = tmp_path / "tier1_state.sqlite"
    state_db.synchronize(path, inventory)
    record(tmp_path)
    record(tmp_path)
    with closing(state_db.connect(path)) as db:
        items = dict(db.execute("SELECT id,status FROM items"))
        textures = dict(db.execute("SELECT id,status FROM textures"))
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert items[food.RAT] == "phase1_done"
    for keys, s, _, maps in food.batch(tmp_path):
        assert items[s["templateId"]] == "qa_passed"
        assert all(textures[k] == "qa_passed" for k in keys)
        for k, _, sync in maps.values():
            assert textures[k] == ("qa_passed" if sync else inventory["textures"][k]["status"])
    for name in spec["no_text"]:
        for k in groups[name]:
            assert textures[k] == "no_text"
            assert all(items[a] == "no_text" for a in inventory["textures"][k]["sharedByTemplates"])
    for key, item in inventory["templates"].items():
        if item["name"] in spec["ready_track_a"]:
            assert items[key] == "qa_passed"
            assert all(textures[k] == ("no_text" if inventory["textures"][k]["name"].endswith(
                "_1st_person_container_D") else "qa_passed") for k in item["packaging"])
        if "obdolbos" in item["name"]:
            # Their use prefabs borrow SJ1, which was completed in Batch 1.
            assert items[key] == "qa_passed"
            assert {inventory["textures"][k]["name"]: textures[k] for k in item["packaging"]} == {
                "stimulator_SJ1": "qa_passed",
                ("item_stimulator_obdolbos_d" if item["name"].endswith("01")
                 else "stimulator_obdolbos2_d"): "qa_passed"}
