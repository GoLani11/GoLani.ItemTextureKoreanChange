"""Offline checks for Barter B, including distinct CABs sharing atlas artwork."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3

from PIL import Image

from tools.output import WORKSPACE
from tools.phase1 import BINDING
from tools.phase1_build import verify
from tools.tier2 import build_barter_a as prior, build_barter_b as barter
from tools.tier2.barter_renderer import project
from tools.verification.qa_gate import payload, read

OUT = WORKSPACE / "tier2"


def test_nine_categories_and_info_aliases_are_consistent():
    audit, inventory, specs = barter.inputs(OUT)
    assert len(specs) == 220
    expected = {"electronics": (34, 16, 38), "building": (6, 10, 7), "tools": (9, 6, 12),
                "other": (54, 93, 85), "valuables": (21, 21, 21)}
    with closing(sqlite3.connect((OUT / "tier2_state.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        textures = dict(db.execute("SELECT id,status FROM textures"))
        items = dict(db.execute("SELECT id,status FROM items"))
    groups = read(OUT / "barter_triage.json")["categories"]
    assert len(groups) == 9
    for group in groups.values():
        assert all(items[k] == a["status"] in {"qa_passed", "no_text"}
                   for k, a in group["templates"].items())
        assert all(textures[k] in {"qa_passed", "no_text"} for k in group["diffuse"])
    for category, group in audit.items():
        owners = set()
        for k, row in group["diffuse"].items():
            spec = specs[row["name"]]
            assert textures[k] == inventory["textures"][k]["status"]
            if "no_text" in spec:
                assert spec["no_text"] and textures[k] == "no_text"
            else:
                assert spec["zones"] and spec["protect"] and textures[k] == "qa_passed"
                owners.update(row["templates"])
        count, skipped, localized = expected[category]
        assert Counter(textures[k] for k in group["diffuse"]) == {"qa_passed": count, "no_text": skipped}
        assert len(owners) == localized
        assert owners == {k for k in group["templates"] if items[k] == "qa_passed"}
    info = read(OUT / "info_money_audit.json")["templates"]
    aliases = {b["templateId"] for e in read(OUT / "manifest.barter_b.json")["textures"]
               for b in e["bindings"]} - set().union(*(g["templates"] for g in audit.values()))
    assert len(aliases) == 37
    assert all(info[k]["status"] == items[k] == "qa_passed" for k in aliases)


def test_uv_transforms_and_material_selection():
    _, _, specs = barter.inputs(OUT)
    link = specs["Item_barter_electr_adv_ultralink_D"]["zones"]
    assert link[0]["flip"] and link[1]["ccw"] == 180 and link[2]["ccw"] == 0
    assert all(z["mirror"] for z in specs["tools_d"]["zones"])
    for name in ("Item_barter_info_tgdocs_D", "item_barter_info_labrys_D"):
        assert all(z["ccw"] == 180 for z in specs[name]["zones"])
    assert {z["ccw"] for z in specs["flash_card_d"]["zones"]} == {180, 270}
    assert specs["Item_barter_other_orange_D"]["zones"][0]["angle"] == 131
    for name in ("Item_barter_tools_plumber_wrench_D", "Item_barter_dumbbell_golden_D",
                 "Item_barter_dogtags_eod_D", "Item_barter_dogtags_tue_D", "zheton_army_d",
                 "dogtag_t2_d", "Item_barter_dogtags_melted_D", "Item_barter_dogtags_square_D"):
        assert specs[name]["channels"]["normal"] == "all"
    first = read(prior.SPEC)["textures"]["lighters_d"]
    assert specs["lighters_d"] == project(first, (512, 512), (1024, 1024))


def test_barter_b_bindings_protection_and_mips():
    audit, inv, specs = barter.inputs(OUT)
    entries = read(OUT / "manifest.localized.json")["textures"]
    assert entries[298:572] == read(OUT / "manifest.barter_b.json")["textures"]
    assert len(entries) == len({e["file"].lower() for e in entries}) == 808
    assert [e["width"] for e in entries if e["name"] == "lighters_d"] == [512, 1024]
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
                for prop, channel in prior.PROPERTIES.items():
                    if prop in other["properties"] and spec["channels"][channel]:
                        assert other["sharing"] != "cross_product_shared"
                        expected[k] = prop, project(spec, (tex["width"], tex["height"]),
                                                   (other["width"], other["height"]))
    assert Counter(prop for prop, _ in expected.values()) == {
        "_MainTex": 124, "_BumpMap": 64, "_SpecMap": 86}
    for e in entries[298:572]:
        k = e["cab"] + ":" + e["pathId"]
        prop, spec = expected.pop(k)
        tex = inv["textures"][k]
        assert tex["status"] == "qa_passed"
        assert e["bindings"] == [{f: b[f] for f in BINDING} for b in inv["bindings"]
                                 if b["texture"] == k and b["property"] == prop]
        layout, raw = prior.source(OUT, prior.cached(tex))
        path = OUT / e["file"]
        data = payload(path, layout, e["payloadSha256"])
        before, after = (layout.preview(buf) for buf in (raw, data))
        for box in spec["protect"]:
            assert before.crop(box).tobytes() == after.crop(box).tobytes(), (e["name"], box)
        alpha = None
        if prop == "_MainTex" and spec["channels"]["alpha"]:
            with Image.open(path.with_suffix(".alpha.mask.png")) as mask:
                alpha = mask.copy()
        with Image.open(path.with_suffix(".mask.png")) as mask:
            levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap", alpha_mask=alpha,
                            single_level=e["name"] == "Item_barter_info_diskette_D")
        assert len(levels) == e["mipCount"] == tex["mipCount"] and levels[0]["changed"]
    assert not expected


def test_reports_and_decoded_sheet_budget():
    report = read(OUT / "qa_report.json")
    summary = report["barter_b"]
    assert report["status"] == "pass" and report["totals"]["protected_differences"] == 0
    assert (summary["dds"], summary["bindings"], summary["localized_templates"]) == (274, 732, 200)
    assert (summary["alpha"], summary["spec_alpha"], summary["material_views"]) == (111, 0, 261)
    assert sum(len(t["levels"]) for t in report["textures"].values()) == report["totals"]["mips"]
    for suffix in ("compare_1", "compare_2", "compare_3", "compare_4", "pbr", "pbr_2"):
        with Image.open(OUT / f"qa_barter_b_{suffix}.png") as page:
            assert page.width <= 3960 and page.height <= 7500
            assert page.width*page.height*4 < 180_000_000
            page.verify()
