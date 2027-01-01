"""Tier 1 state, discovery, and live read-only installation checks."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from tools import output
from tools.inventory.catalog import DEFAULT_ROOT, read_json
from tools.phase1 import IDS
from tools.phase2 import inventory_tier1 as tier, state_db


def test_nested_categories_and_empty_prefabs():
    nodes = {n: dict(_name=n, _type="Node") for n in tier.CATEGORIES}
    nodes["sub"] = dict(_name="child", _type="Node", _parent="Food")
    for name, parent, path in (("snack", "sub", "food"), ("empty", "Food", ""),
                               ("morphine", "Drugs", "injector"), ("other", "unknown", "no")):
        nodes[name] = dict(_type="Item", _name=name, _parent=parent,
                           _props={"Prefab": {"path": path}, "UsePrefab": {"path": "use"}})
    assert tier.discover(nodes)[1] == {"snack": "food_drinks", "morphine": "stims"}


def test_extensionless_magic(tmp_path):
    (tmp_path / "shader").write_bytes(b"UnityFS\0data")
    (tmp_path / "other").write_bytes(b"text")
    (tmp_path / "normal.bundle").write_bytes(b"UnityFS\0")
    assert list(tier.extensionless(tmp_path)) == ["shader"]


def test_state_constraints_and_rescan(tmp_path):
    path = tmp_path / "state.sqlite"
    report = {"templates": {"a": dict(name="A", status="discovered")},
              "textures": {"b": dict(name="B", status="extracted")},
              "bindings": [dict(templateId="a", texture="b", role="Prefab", property="_MainTex")]}
    state_db.synchronize(path, report)
    with closing(state_db.connect(path)) as db, db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE items SET status='unknown'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO item_textures VALUES ('missing','b','Prefab','_MainTex')")
        with pytest.raises(ValueError):
            state_db.transition(db, "item", "a", "released")
        with pytest.raises(KeyError):
            state_db.transition(db, "texture", "missing", "extracted")
        for status in ("extracted", "ready_track_b", "qa_passed", "released"):
            state_db.transition(db, "item", "a", status)
        state_db.transition(db, "texture", "b", "ready_track_a")
    state_db.synchronize(path, report)
    assert report["templates"]["a"]["status"] == "released"
    assert report["textures"]["b"]["status"] == "ready_track_a"


def installation_snapshot(root):
    result = {}
    for directory, _, files in os.walk(root):
        for name in files:
            path = Path(directory) / name
            info = path.stat()
            result[path] = (info.st_size, info.st_mtime_ns)
    return result


def test_inventory_and_read_only_source(tmp_path, monkeypatch):
    if os.environ.get("GOLANI_OFFLINE", "1") == "0":
        monkeypatch.setattr(output, "WORKSPACE", tmp_path.resolve())
        before = installation_snapshot(DEFAULT_ROOT)
        try:
            tier.build()
        finally:
            assert before == installation_snapshot(DEFAULT_ROOT)
        out = tmp_path / "phase2"
        database = out / "tier1_state.sqlite"
    else:
        out = output.WORKSPACE / "phase2"
        database = tmp_path / "tier1_state.sqlite"
        # Replay the discovery snapshot in isolation from the current manual queue.
        before = installation_snapshot(out)
        replay = read_json(out / "tier1_inventory.json")
        tier.index(replay, {k: v["category"] for k, v in replay["templates"].items()})
        state_db.synchronize(database, replay)
        assert before == installation_snapshot(out)
    r = read_json(out / "tier1_inventory.json")
    assert r["summary"]["items"] == {"stims": 22, "meds": 23, "food_drinks": 47}
    assert r["summary"]["previews"] == {"stims": 22, "meds": 24, "food_drinks": 54}
    assert {k for k, i in r["templates"].items() if i["status"] == "phase1_done"} == set(IDS.values())
    assert sum(t["status"] == "phase1_done" for t in r["textures"].values()) == 10
    assert all(i["packaging"] for i in r["templates"].values())
    assert {(b["templateId"], b["role"]) for b in r["bindings"]} == {
        (k, role) for k, i in r["templates"].items() for role in i["prefabs"]}
    paths = {p for p in r["bundles"] if not Path(p).suffix}
    assert len(paths) == 12 and paths <= set(r["extensionlessUnityFS"])
    assert all(r["bundles"][p]["cabs"] for p in paths)
    excluded = {x["texture"] for x in r["excluded"]}
    previews = set()
    for key, t in r["textures"].items():
        assert t["sharing"] == ("shared" if len(t["sharedByTemplates"]) > 1 else "item_unique")
        if "_MainTex" in t["properties"]:
            assert ("preview" in t) != (key in excluded)
        if "preview" in t:
            previews.add(t["preview"])
            with Image.open(out / t["preview"]) as im:
                assert im.mode == "RGB" and im.size == (t["width"], t["height"])
                im.verify()
    assert len(previews) == 100
    assert len(r["sheets"]) == 6
    for path in r["sheets"]:
        with Image.open(out / path) as im:
            im.verify()
    labels = read_json(out / "stims_audit.json")["labels"]
    assert len(labels) == len({a["templateId"] for a in labels}) == 22
    assert {a["name"] for a in labels if a["matchesSJ6Bounds"]} == {
        "stimulator_SJ6", "stimulator_SJ1", "stimulator_eTG-change",
        "stimulator_propital", "stimulator_zagustin"}
    assert sum(a["matchesSJ6Print"] for a in labels) == 3
    for a in labels:
        assert set(a["names"]) == {"kr", "en", "ru", "SPT-Korean"} and all(a["names"].values())
        assert (out / a["crop"]).is_file() and (out / a["upright"]).is_file()
        expected = "item_unique" if "obdolbos" in a["name"] else "shared"
        assert {m["sharing"] for m in a["secondaryMaps"]} == {expected}
    with closing(state_db.connect(database)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        for table, records in (("items", r["templates"]), ("textures", r["textures"])):
            assert dict(db.execute(f"SELECT id,status FROM {table}")) == {
                k: v["status"] for k, v in records.items()}
