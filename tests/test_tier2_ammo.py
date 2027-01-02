"""Offline coverage, channel permissions and decoded ammo atlas regressions."""
from collections import Counter
from contextlib import closing
import sqlite3

import numpy as np
from PIL import Image

from tools.extraction import Layout
from tools.output import WORKSPACE
from tools.phase1 import BINDING
from tools.phase1_build import verify
from tools.tier2 import build_ammo
from tools.tier2.ammo_pbr import selection
from tools.verification.qa_gate import payload, read

OUT = WORKSPACE / "tier2"


def test_inventory_partition_and_terminal_queue():
    audit, inv, specs = build_ammo.inputs(OUT)
    with closing(sqlite3.connect((OUT / "tier2_state.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        items = dict(db.execute("SELECT id,status FROM items"))
        maps = dict(db.execute("SELECT id,status FROM textures"))
    assert Counter(items[k] for k in audit["templates"]) == {"qa_passed": 213, "no_text": 16}
    assert Counter(maps[k] for k in audit["diffuse"]) == {"qa_passed": 39, "no_text": 6}
    for key, row in audit["diffuse"].items():
        spec = specs[row["name"]]
        assert inv["textures"][key]["format"] == "DXT5"
        assert maps[key] == ("no_text" if "no_text" in spec else "qa_passed")
        for item in row["templates"]:
            assert audit["templates"][item]["status"] == items[item] == maps[key]
        for k in inv["textures"][key]["secondaryMaps"]:
            t = inv["textures"][k]
            channel = build_ammo.PROPERTIES[t["properties"][0]]
            sync = "no_text" not in spec and selection(spec, channel)
            assert maps[k] == ("qa_passed" if sync else "no_text")
    assert specs["Item_ammo_box_23x75_D"]["zones"]
    assert specs["item_ammo_box_9x18pm_16_dif"]["hidden"]


def test_immutable_merge_and_same_family_bindings():
    audit, inv, _ = build_ammo.inputs(OUT)
    ts = read(OUT / "manifest.localized.json")["textures"]
    first = WORKSPACE / "phase2"
    assert ts[:140] == read(first / "manifest.localized.json")["textures"]
    assert len(ts) == len({t["file"].casefold() for t in ts}) == 808
    for t in ts[:140]:
        assert (first / t["file"]).read_bytes() == (OUT / t["file"]).read_bytes()
    ammo = ts[140:208]
    assert ammo == read(OUT / "manifest.ammo.json")["textures"]
    assert Counter(t["bindings"][0]["property"] for t in ammo) == {
        "_MainTex": 39, "_SpecMap": 26, "_BumpMap": 3}
    assert sum(len(t["bindings"]) for t in ammo) == 753
    assert {b["templateId"] for t in ammo for b in t["bindings"]} == {
        k for k, item in audit["templates"].items() if item["status"] == "qa_passed"}
    for e in ammo:
        key = f"{e['cab']}:{e['pathId']}"
        assert e["bindings"] == [{f: b[f] for f in BINDING}
                                 for b in inv["bindings"] if b["texture"] == key]
        assert inv["textures"][key]["sharing"] != "cross_product_shared"


def test_every_ammo_mip_alpha_and_artwork():
    _, inv, specs = build_ammo.inputs(OUT)
    owners = {k: specs[t["name"]] for k, t in inv["textures"].items() if t["name"] in specs}
    specs_by_map = {s: spec for k, spec in owners.items() for s in inv["textures"][k]["secondaryMaps"]}
    synced = 0
    for t in read(OUT / "manifest.localized.json")["textures"][140:208]:
        prop = t["bindings"][0]["property"]
        main = prop == "_MainTex"
        spec = specs[t["name"]] if main else specs_by_map[f"{t['cab']}:{t['pathId']}"]
        path = OUT / t["file"]
        layout = Layout.from_texture(t)
        raw = payload(OUT / "originals" / path.name, layout, t["originalSha256"])
        data = payload(path, layout, t["payloadSha256"])
        assert data != raw
        alpha = None
        if main and selection(spec, "alpha"):
            synced += 1
            with Image.open(path.with_suffix(".alpha.mask.png")) as im:
                alpha = im.copy()
            assert not np.array_equal(np.frombuffer(raw, "<u8")[::2], np.frombuffer(data, "<u8")[::2])
        if main and spec.get("hidden"):
            assert np.array_equal(np.frombuffer(raw, "<u8")[1::2], np.frombuffer(data, "<u8")[1::2])
        with Image.open(path.with_suffix(".mask.png")) as mask:
            levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap", alpha_mask=alpha)
            assert len(levels) == t["mipCount"]
        before, after = (layout.preview(buf) for buf in (raw, data))
        for box in spec["protect"]:
            assert before.crop(box).tobytes() == after.crop(box).tobytes()
    assert synced == 36


def test_weight_and_serial_print_survives_neighbouring_translations():
    # Pin the original print independently of the renderer's protection masks.
    serial = [(136, 20, 148, 96), (192, 188, 204, 264)]
    protected = {
        "Item_ammo_box_9x19_M882_FMJ_D": [(140, 252, 208, 276), (368, 428, 432, 448)],
        "Item_ammo_box_762x39_FMJ_D": serial,
        "Item_ammo_box_762x39_SP_D": serial,
        "Item_ammo_box_762x54R_SP_BT_D": [(288, 36, 304, 116), (440, 32, 452, 116)],
    }
    entries = {e["name"]: e for e in read(OUT / "manifest.localized.json")["textures"]}
    for name, boxes in protected.items():
        entry = entries[name]
        layout = Layout.from_texture(entry)
        path = OUT / entry["file"]
        before = layout.preview(payload(OUT / "originals" / path.name, layout, entry["originalSha256"]))
        after = layout.preview(payload(path, layout, entry["payloadSha256"]))
        for box in boxes:
            assert before.crop(box).tobytes() == after.crop(box).tobytes(), (name, box)


def test_unified_report_and_viewer_budget():
    summary = read(OUT / "qa_report.json")
    assert summary["status"] == "pass"
    assert summary["totals"]["protected_differences"] == 0
    assert summary["totals"]["textures"] == 808
    assert summary["ammo"]["zones"] == 307
    for suffix in ("compare_1", "compare_2", "compare_3", "pbr"):
        with Image.open(OUT / f"qa_ammo_{suffix}.png") as im:
            assert im.width <= 4000 and im.height <= 8000
            im.verify()
