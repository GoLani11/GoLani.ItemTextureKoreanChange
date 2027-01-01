"""Phase 1 integration checks against the local Windows installation."""
from hashlib import sha256

from PIL import Image

from tools.extraction import Layout
from tools.inventory import SAMPLES
from tools.inventory.catalog import read_json
from tools.phase1 import IDS, PRESET, build


def test_phase1_packaging_and_accessories(tmp_path, phase_inventory):
    assert len(set(IDS.values())) == 8
    assert SAMPLES.items() <= IDS.items()
    inventory = phase_inventory("phase1", IDS.values())
    build(inventory, tmp_path)
    report = read_json(tmp_path / "inventory.json")
    for item in PRESET.values():
        template = report["templates"][item["templateId"]]
        assert set(template["prefabs"]) == {"Prefab", "UsePrefab"}
        for lang in ("en", "kr", "ru", "SPT-Korean"):
            if lang in template["locales"]:
                assert item["names"][lang] == template["locales"][lang]["Name"]
    assert report["templates"][IDS["Milk"]]["name"] == "item_drink_milk"
    assert {w["name"] for w in report["sharedMapWarnings"]} == {
        "Untitled 14", "item_tarcola_LOD0_nrm", "item_tarcola_LOD0_gloss"}
    entries = read_json(tmp_path / "manifest.passthrough.json")["textures"]
    assert len(entries) == 10
    assert {(b["templateId"], b["role"]) for entry in entries for b in entry["bindings"]} == {
        (key, role) for key in IDS.values() for role in ("Prefab", "UsePrefab")}
    originals = tmp_path / "originals"
    assert {p.stem for p in originals.glob("*.dds")} == {t["name"] for t in entries} | {
        "item_icegeen_LOD0_diff", "item_food_sprats_fishpiece_LOD0_diff"}
    for entry in entries:
        key = f"{entry['cab']}:{entry['pathId']}"
        assert len(entry["bindings"]) == sum(b["texture"] == key for b in report["bindings"])
        data = (tmp_path / entry["file"]).read_bytes()
        source = originals / (entry["name"] + ".dds")
        assert data == source.read_bytes() == Layout.from_texture(entry).dds(inventory.payloads[key])
        assert sha256(data[128:]).hexdigest() == entry["originalSha256"] == entry["payloadSha256"]
        for channel in ("rgb", "alpha"):
            with Image.open(source.with_suffix(f".{channel}.png")) as image:
                assert image.size == (entry["width"], entry["height"])
                image.verify()
