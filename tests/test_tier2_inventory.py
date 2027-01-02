"""Tier 2 regression checks for the local SPT snapshot and isolated queue."""
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from tools.inventory.catalog import DEFAULT_ROOT, read_json, select_items
from tools.output import WORKSPACE
from tools.tier2 import inventory_tier2 as tier, state_db

OUT = WORKSPACE / "tier2"


@pytest.fixture(scope="module")
def report():
    return read_json(OUT / "tier2_inventory.json")


def snapshot(root):
    return {p: (s.st_size, s.st_mtime_ns) for directory, _, names in os.walk(root)
            for name in names for p in [Path(directory) / name] for s in [p.stat()]}


def test_read_only_discovery_and_coverage(report):
    with pytest.raises(ValueError):
        tier.build(WORKSPACE)
    if os.environ.get("GOLANI_OFFLINE") == "1" or not DEFAULT_ROOT.exists():
        assert report["summary"]["total"]["templates"] == 930
        return
    before = snapshot(DEFAULT_ROOT)
    first = snapshot(WORKSPACE / "phase2")
    try:
        data = read_json(DEFAULT_ROOT / "SPT_Runtime/SPT_Data/database/templates/items.json")
        nodes, selected = tier.discover(data)
        assert selected.keys() == report["templates"].keys()
        assert nodes["543be5cb4bdc2deb348b4568"] == "AmmoBox"
        assert set(select_items(data, (), [tier.BARTER])) == {
            k for k, v in report["templates"].items() if v["barterCategory"]}
        windows = DEFAULT_ROOT / "EscapeFromTarkov_Data/StreamingAssets/Windows"
        assert sorted(tier.extensionless(windows)) == report["extensionlessUnityFS"]
        if os.environ.get("GOLANI_OFFLINE", "1") == "0":
            live = tier.collect(DEFAULT_ROOT, None)
            assert live["bindings"] == report["bindings"]
            assert live["externalBindings"] == report["externalBindings"]
            for k, v in live["textures"].items():
                assert v["sha256"] == report["textures"][k]["sha256"]
    finally:
        assert snapshot(DEFAULT_ROOT) == before
        assert snapshot(WORKSPACE / "phase2") == first


def test_graph_and_sharing(report):
    items, textures = report["templates"], report["textures"]
    assert all(set(v["locales"]) == {"en", "kr", "ru", "SPT-Korean"} for v in items.values())
    assert {(b["templateId"], b["role"]) for b in report["bindings"] if b["property"] == "_MainTex"} == {
        (k, role) for k, item in items.items() for role in item["prefabs"]}
    assert all(v["cabs"] and set(v["dependencies"]) <= report["bundles"].keys()
               for v in report["bundles"].values())
    owners = defaultdict(set)
    for b in report["bindings"] + report["externalBindings"]:
        owners[b["texture"]].add(b["templateId"])
    assert owners.keys() == textures.keys()
    for key, tex in textures.items():
        assert tex["sharedByTemplates"] == sorted(owners[key])
        assert key == f"{tex['cab']}:{tex['pathId']}"
        assert len(bytes.fromhex(tex["sha256"])) == 32 and type(tex["sRGB"]) is bool
        assert min(tex["width"], tex["height"], tex["mipCount"]) > 0
        assert (tex["sharing"] == "unique") == (len(owners[key]) == 1)
        if owners[key] - items.keys():
            assert tex["sharing"] == "cross_product_shared"
        if "_MainTex" in tex["properties"] and tex["format"] == "DXT5":
            assert tex["alphaSharing"] == tex["sharing"]
    assert any(t["name"] == "item_ammo_box_545x39_120_N" and t["sharing"] == "same_family_shared"
               for t in textures.values())


def test_distinct_products_in_one_category():
    items = {k: dict(category="household", prefabs={"Prefab": k}) for k in ("soap", "paper")}
    maps = {k: {k} for k in items}
    assert tier.classify(set(items), items, maps) == "cross_product_shared"
    maps["soap"].add("paper")
    assert tier.classify(set(items), items, maps) == "same_family_shared"


def test_audits_and_sheets(report):
    assert report["summary"]["total"] == dict(templates=930, diffuseObjects=731, uniqueDiffuse=552)
    audits = read_json(OUT / "barter_triage.json")["categories"]
    for group in ("ammo_boxes", "info_money"):
        audits[group] = read_json(OUT / f"{group}_audit.json")
    assert set(audits) == {c for group in tier.GROUPS.values() for c in group}
    for category, audit in audits.items():
        ids = {k for k, v in report["templates"].items()
               if category in (v["category"], v["barterCategory"])}
        assert ids == audit["templates"].keys()
        assert set(audit["diffuse"]) == {b["texture"] for b in report["bindings"]
                                        if b["templateId"] in ids and b["property"] == "_MainTex"}
    pages = report["sheetTiles"]
    for group, categories in tier.GROUPS.items():
        expected = {v["preview"] for c in categories for v in audits[c]["diffuse"].values()
                    if v["preview"]}
        tiles = [p for page, paths in pages.items() if page.startswith("sheets/" + group + "_sheet")
                 for p in paths]
        assert len(tiles) == len(expected) and set(tiles) == expected
    for page in report["sheets"]:
        assert 1 <= len(pages[page]) <= 24
        with Image.open(OUT / page) as im:
            im.verify()
    done = tier.completed(WORKSPACE / "phase2")
    previews = set()
    for t in report["textures"].values():
        if tier.signature(t) in done:
            assert t["status"] == "tier1_done" and "preview" not in t
        elif "_MainTex" in t["properties"]:
            previews.add(t["preview"])
            with Image.open(OUT / t["preview"]) as im:
                assert im.size == (t["width"], t["height"]) and im.mode == "RGB"
                im.verify()
    assert len(previews) == 552


def test_queue_and_rescan(report, tmp_path):
    with closing(sqlite3.connect((OUT / "tier2_state.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for table, field in (("items", "templates"), ("textures", "textures")):
            assert dict(db.execute(f"SELECT id,status FROM {table}")) == {
                k: v["status"] for k, v in report[field].items()}
        assert set(db.execute("SELECT * FROM item_textures")) == {
            (b["templateId"], b["texture"], b["role"], b["property"]) for b in report["bindings"]}
    path = tmp_path / "queue.sqlite"
    data = dict(templates={"a": dict(name="A", status="extracted")},
                textures={"t": dict(name="T", status="tier1_done")}, bindings=[])
    state_db.synchronize(path, data)
    with closing(state_db.connect(path)) as db, db:
        state_db.transition(db, "item", "a", "ready_track_b")
        with pytest.raises(ValueError):
            state_db.transition(db, "texture", "t", "extracted")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE items SET status='unknown'")
    state_db.synchronize(path, data)
    assert data["templates"]["a"]["status"] == "ready_track_b"


def test_completed_diffuse_is_never_decoded(monkeypatch, tmp_path):
    tex = dict(name="same", width=4, height=4, sRGB=True, sha256="a" * 64, format="DXT5")
    monkeypatch.setattr(tier, "completed", lambda _: {tier.signature(tex)})

    def collect(root, preview):
        preview(tex, b"invalid")
        return dict(textures={"t": tex}, templates={"i": {}}, externalBindings=[],
                    bindings=[dict(texture="t", templateId="i", property="_MainTex", material="m")])

    monkeypatch.setattr(tier, "collect", collect)
    result = tier.extract(DEFAULT_ROOT, tmp_path)
    tier.index(result)
    assert result["templates"]["i"]["status"] == tex["status"] == "tier1_done"
    assert not list(tmp_path.iterdir())
