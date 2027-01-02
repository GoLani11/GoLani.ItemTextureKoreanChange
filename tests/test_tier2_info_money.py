"""Offline final batch and unified queue regressions."""
from collections import Counter
from contextlib import closing
import sqlite3

import numpy as np
from PIL import Image

from tools.output import WORKSPACE
from tools.phase1 import BINDING
from tools.phase1_build import verify
from tools.tier2 import build_barter_a as barter, build_barter_b, build_info_money as info
from tools.tier2.barter_renderer import project
from tools.verification.qa_gate import payload, read

OUT = WORKSPACE / "tier2"


def test_complete_queue_and_barter_ownership():
    audit, inv, specs = info.inputs(OUT)
    prior = read(build_barter_b.SPEC)["textures"]
    reuse = {n for n, s in specs.items() if "reuse" in s}
    assert len(reuse) == 14
    assert {n for n in reuse if "no_text" in prior[n]} == {"item_info_intelligence_D", "SAS_DIF"}
    assert sum("zones" in s for s in specs.values()) == 162
    assert sum("no_text" in s for s in specs.values()) == 47
    with closing(sqlite3.connect((OUT / "tier2_state.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        items = dict(db.execute("SELECT id,status FROM items"))
        maps = dict(db.execute("SELECT id,status FROM textures"))
    assert Counter(items.values()) == {"qa_passed": 707, "no_text": 223}
    assert Counter(maps.values()) == {"qa_passed": 668, "no_text": 1341}
    assert Counter(items[k] for k in audit["templates"]) == {"qa_passed": 281, "no_text": 81}
    assert Counter(maps[k] for k in audit["diffuse"]) == {"qa_passed": 217, "no_text": 135}
    owners = set()
    for k, row in audit["diffuse"].items():
        name = row["name"]
        spec = prior[name] if name in reuse else specs[name]
        assert maps[k] == inv["textures"][k]["status"]
        assert maps[k] == ("qa_passed" if "zones" in spec else "no_text")
        if "zones" in spec:
            owners.update(row["templates"])
    assert owners == {k for k in audit["templates"] if items[k] == "qa_passed"}
    assert all(v["status"] == items[k] for k, v in audit["templates"].items())


def test_orientation_and_surface_choices():
    _, _, s = info.inputs(OUT)
    for n in ("Item_keycard_terminal_bd_D", "Item_info_note_folder_terragroup_D",
              "reader_note_folder_closed_paradigm_D", "item_quest_flight_journal_D",
              "item_quest_lab_journal_D"):
        assert s[n]["zones"][0]["ccw"] == 180
    assert s["Item_barter_info_project_D"]["zones"][0]["ccw"] == 90
    assert s["item_info_note_kozlov_debt_D"]["zones"][0]["mirror"]
    news = s["item_info_note_newspaper_criminal_summary_D"]["zones"]
    assert news[0]["mirror"] and news[1]["flip"]
    assert all(z["preserve"] == "marker" for z in s["item_keycard_lab_white_Sanitar_d"]["zones"])
    assert s["Item_barter_valuable_tarcoin_D"]["channels"]["normal"] == "all"
    assert s["item_barter_valuable_gp_D"]["no_text"]
    assert sum("recorder_tape" in n and "zones" in v for n, v in s.items()) == 12
    rfid = [z["text"] for z in s["item_info_note_rfid_instruction_D"]["zones"]]
    assert rfid[:6] == rfid[6:]
    assert all(term in rfid[5] for term in ("급여", "공제", "혜택"))


def test_arena_full_box_coverage_and_orlov_credit():
    specs = read(info.SPEC)["textures"]
    arena = "Arena_posters_01_D"
    zones = specs[arena]["zones"]
    entries = read(OUT / "manifest.info_money.json")["textures"]
    posters = [e for e in entries if e["name"] == arena]
    assert len(posters) == 7
    for entry in posters:
        with Image.open((OUT / entry["file"]).with_suffix(".mask.png")) as mask:
            for index in (3, 4, 10):
                assert np.asarray(mask.crop(zones[index]["box"])).all(), entry["file"]
    for name in ("item_barter_flyers_referral_d", "item_barter_flyers_honeyxxo_D"):
        assert "미스터 오를로프" in [z["text"] for z in specs[name]["zones"]]


def test_materials_mips_and_immutable_blocks():
    audit, inv, specs = info.inputs(OUT)
    merged = read(OUT / "manifest.localized.json")["textures"]
    assert merged[:572] == info.previous(OUT)
    entries = read(OUT / "manifest.info_money.json")["textures"]
    assert entries == merged[572:] and len({info.key(e) for e in merged}) == 808
    assert sum(len(e["bindings"]) for e in entries) == 295
    expected = {}
    for k, a in audit["diffuse"].items():
        spec = specs[a["name"]]
        if "zones" not in spec:
            continue
        expected[k] = "_MainTex", spec
        tex = inv["textures"][k]
        for other in tex["secondaryMaps"]:
            sec = inv["textures"][other]
            for prop, channel in barter.PROPERTIES.items():
                if prop in sec["properties"] and spec["channels"][channel]:
                    assert sec["sharing"] != "cross_product_shared"
                    expected[other] = prop, project(spec, (tex["width"], tex["height"]),
                                                   (sec["width"], sec["height"]))
    assert Counter(prop for prop, _ in expected.values()) == {
        "_MainTex": 205, "_SpecMap": 28, "_BumpMap": 3}
    count = 0
    for e in entries:
        k = info.key(e)
        prop, spec = expected.pop(k)
        tex = inv["textures"][k]
        assert tex["status"] == "qa_passed"
        assert e["bindings"] == [{f: b[f] for f in BINDING} for b in inv["bindings"]
                                 if b["texture"] == k and b["property"] == prop]
        path = OUT / e["file"]
        layout, raw = barter.source(OUT, barter.cached(tex))
        data = payload(path, layout, e["payloadSha256"])
        alpha = None
        if prop == "_MainTex" and spec["channels"]["alpha"]:
            with Image.open(path.with_suffix(".alpha.mask.png")) as im:
                alpha = im.copy()
        with Image.open(path.with_suffix(".mask.png")) as mask:
            levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap", alpha_mask=alpha,
                            single_level=tex["mipCount"] == 1)
        assert levels[0]["changed"] and len(levels) == e["mipCount"] == tex["mipCount"]
        count += len(levels)
        marker = e["name"] == "item_keycard_lab_white_Sanitar_d"
        if marker:
            rgb = np.asarray(layout.preview(raw), dtype=np.int16)
            my, mx = np.nonzero((rgb[::-1, :, 2]-rgb[::-1, :, 0]) > 13)
            assert len(my) == 177432
        for mip, level in enumerate(layout.levels()):
            shape = ((level.height+3)//4, (level.width+3)//4, layout.block_bytes)
            before, after = (np.frombuffer(buf[level.span], np.uint8).reshape(shape) for buf in (raw, data))
            for x, y, r, b in spec["protect"]:
                region = np.s_[(layout.height-b) >> (mip+2):((layout.height-y-1) >> (mip+2))+1,
                               x >> (mip+2):((r-1) >> (mip+2))+1]
                assert np.array_equal(before[region], after[region]), (e["name"], mip)
            if marker:
                pos = my >> (mip+2), mx >> (mip+2)
                assert np.array_equal(before[pos], after[pos])
    assert count == 1738 and not expected


def test_unified_report_and_decoded_sheets():
    report = read(OUT / "qa_report.json")
    assert report["status"] == "pass"
    batch = report["info_money"]
    assert (batch["alpha"], batch["spec_alpha"], batch["material_views"]) == (49, 0, 80)
    assert (batch["unique_localized"], batch["no_text"]) == (174, 49)
    assert (batch["dds"], batch["bindings"], batch["new_templates"]) == (236, 295, 230)
    totals = report["totals"]
    assert totals["mips"] == 7683 and totals["protected_differences"] == 0
    for kind in ("compare", "pbr"):
        sheets = sorted(OUT.glob(f"qa_info_money_{kind}*.png"))
        assert sheets
        for sheet in sheets:
            with Image.open(sheet) as im:
                assert im.width == 3960 and im.height <= 7500
                assert im.width * im.height * 4 < 180_000_000
                im.verify()
