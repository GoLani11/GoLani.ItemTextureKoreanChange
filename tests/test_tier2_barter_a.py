"""Offline Barter A membership, UV orientation, material and DDS regressions."""
from collections import Counter
from contextlib import closing
import sqlite3

import numpy as np
from PIL import Image

from tools.extraction import Layout
from tools.output import WORKSPACE
from tools.phase1 import BINDING
from tools.phase1_build import verify
from tools.tier2 import build_barter_a as barter
from tools.tier2.ammo_pbr import selection
from tools.tier2.barter_renderer import project
from tools.verification.qa_gate import payload, read

OUT = WORKSPACE / "tier2"


def test_barter_queue_covers_all_atlases_and_mixed_items():
    audit, inv, specs = barter.inputs(OUT)
    sources = barter.objects(audit, inv)
    assert len(sources) == 218
    with closing(sqlite3.connect((OUT / "tier2_state.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        items = dict(db.execute("SELECT id,status FROM items"))
        maps = dict(db.execute("SELECT id,status FROM textures"))
    expected = {"household": (24, 9, 27), "flammable": (16, 5, 18),
                "energy": (6, 1, 7), "medical_supplies": (13, 4, 12)}
    for category, group in audit.items():
        count, skipped, templates = expected[category]
        assert Counter(maps[k] for k in group["diffuse"]) == {"qa_passed": count, "no_text": skipped}
        owners = set()
        for k, a in group["diffuse"].items():
            spec = specs[a["name"]]
            if "no_text" in spec:
                assert spec["no_text"] and maps[k] == "no_text"
            else:
                assert maps[k] == "qa_passed" and spec["zones"]
                owners.update(a["templates"])
        assert len(owners) == templates
        for k, a in group["templates"].items():
            assert items[k] == a["status"] == ("qa_passed" if k in owners else "no_text")


def test_uv_handedness_and_shared_packaging():
    specs = read(barter.SPEC)["textures"]
    for name in ("item_other_powder_d", "item_other_powder_d_green", "item_other_powder_d_red",
                 "item_barter_energy_greenbat_D"):
        assert all(z["mirror"] for z in specs[name]["zones"])
    for name in ("Item_barter_flam_christmas_fuel_D", "batareiki_dif"):
        assert {bool(z.get("mirror")) for z in specs[name]["zones"]} == {False, True}
    assert all(z["ccw"] == 180 and not z.get("mirror")
               for z in specs["item_barter_household_chlorine_D"]["zones"])
    assert all(z["flip"] for z in specs["item_barter_flammable_huntermatches_D"]["zones"])
    syringe = specs["item_barter_medical_syringe_1_D"]["zones"]
    assert all(z["mirror"] and z["ccw"] == 270 for z in syringe[8:])
    labels = " ".join(z["text"] for z in specs["scrap_d"]["zones"])
    for word in ("아폴로", "말보루", "스트라이크", "윌스턴", "흡연은 건강에"):
        assert word in labels


def test_all_barter_mips_and_scoped_bindings():
    audit, inv, specs = barter.inputs(OUT)
    entries = read(OUT / "manifest.localized.json")["textures"][:298]
    assert len(entries) == 298 and sum(len(e["bindings"]) for e in entries) == 1596
    assert entries[208:] == read(OUT / "manifest.barter_a.json")["textures"]
    expected = {}
    for group in audit.values():
        for key, a in group["diffuse"].items():
            spec = specs[a["name"]]
            if "no_text" in spec:
                continue
            tex = inv["textures"][key]
            expected[key] = ("_MainTex", spec)
            for k in tex["secondaryMaps"]:
                other = inv["textures"][k]
                for prop, channel in barter.PROPERTIES.items():
                    if prop in other["properties"] and selection(spec, channel):
                        assert other["sharing"] != "cross_product_shared"
                        expected[k] = (prop, project(spec, (tex["width"], tex["height"]),
                                                   (other["width"], other["height"])))
    assert Counter(p for p, _ in expected.values()) == {"_MainTex": 59, "_SpecMap": 23, "_BumpMap": 8}
    alpha = Counter()
    for e in entries[208:]:
        key = e["cab"]+":"+e["pathId"]
        prop, spec = expected.pop(key)
        assert e["bindings"] == [{f: b[f] for f in BINDING} for b in inv["bindings"]
                                 if b["texture"] == key and b["property"] == prop]
        assert inv["textures"][key]["status"] == "qa_passed"
        path = OUT / e["file"]
        layout, raw = barter.source(OUT, barter.cached(inv["textures"][key]))
        assert layout == Layout.from_texture(e)
        data = payload(path, layout, e["payloadSha256"])
        original, result = (layout.preview(buf) for buf in (raw, data))
        for box in spec["protect"]:
            assert original.crop(box).tobytes() == result.crop(box).tobytes(), (e["name"], box)
        mask_alpha = None
        if prop != "_BumpMap":
            channel = "alpha" if prop == "_MainTex" else "specAlpha"
            if spec["channels"].get(channel):
                with Image.open(path.with_suffix(".alpha.mask.png")) as mask:
                    mask_alpha = mask.copy()
                assert not np.array_equal(np.asarray(original)[:, :, 3], np.asarray(result)[:, :, 3])
                alpha[channel] += 1
        with Image.open(path.with_suffix(".mask.png")) as mask:
            levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap", alpha_mask=mask_alpha)
        assert len(levels) == e["mipCount"] and levels[0]["changed"]
    assert not expected and alpha == {"alpha": 25, "specAlpha": 1}


def test_artwork_and_identifiers_independent_of_print_masks():
    keep = {
        "item_other_powder_d": (50, 132, 106, 183),
        "item_other_powder_d_green": (44, 92, 123, 195),
        "item_other_powder_d_red": (30, 153, 132, 237),
        "item_barter_household_soda_D": (113, 438, 159, 460),
        "item_barter_household_toothpaste2_D": (906, 220, 948, 256),
        "Item_barter_other_waterfilter_pentaqua_D": (348, 74, 374, 100),
        "item_barter_household_antiinsect_D": (176, 272, 245, 298),
        "item_barter_other_tea_D": (141, 64, 238, 136),
        "item_barter_other_lupo_D": (50, 30, 690, 650),
        "item_barter_energy_powerbank_DIF": (28, 49, 332, 165),
        "batareiki_dif": (50, 54, 145, 82),
        "matches_d": (105, 42, 274, 268),
        "wd40_DIF": (184, 98, 231, 164),
        "item_barter_flammable_thermite_D": (173, 10, 242, 77),
        "item_barter_medical_defibrillator_d": (108, 382, 280, 536),
    }
    for e in read(OUT / "manifest.barter_a.json")["textures"]:
        if e["name"] not in keep:
            continue
        box = keep.pop(e["name"])
        layout, raw = barter.source(OUT, barter.cached(dict(e, sha256=e["originalSha256"])))
        data = payload(OUT / e["file"], layout, e["payloadSha256"])
        assert layout.preview(raw).crop(box).tobytes() == layout.preview(data).crop(box).tobytes()
    assert not keep


def test_decoded_comparisons_and_summary():
    report = read(OUT / "qa_report.json")
    assert report["status"] == "pass" and report["totals"]["protected_differences"] == 0
    summary = report["barter_a"]
    assert (summary["localized_templates"], summary["no_text_templates"]) == (64, 17)
    assert summary["dds"] == 90 and summary["zones"] >= 470
    for suffix in ("compare_1", "compare_2", "compare_3", "compare_4", "pbr"):
        with Image.open(OUT / f"qa_barter_a_{suffix}.png") as im:
            assert im.width <= 3960 and im.height <= 7500
            assert im.width*im.height*4 < 200_000_000
            im.verify()
