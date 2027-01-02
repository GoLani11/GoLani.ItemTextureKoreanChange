"""Offline checks for the final illustrated labels and shared material boundaries."""
from collections import Counter

from PIL import Image

from tools.output import WORKSPACE
from tools.phase1 import BINDING
from tools.phase1_build import verify
from tools.phase2 import build_food_b as batch
from tools.verification.qa_gate import payload, read

ROOT = WORKSPACE / "phase2"


def test_sprint_4b_complete_inventory_and_companions():
    inv, owners, groups, _ = batch.catalog(ROOT)
    audit = batch.audit(ROOT)
    assert audit == read(ROOT / "food_b_audit.json")
    assert len(audit["packaging"]) == 17
    assert sum(len(row["keys"]) for row in audit["packaging"]) == 18
    assert set(audit["owners"]) == owners == {k for row in audit["packaging"] for k in row["owners"]}
    assert Counter(m["action"] for m in audit["secondary"]) == {
        "text_free": 23, "shared": 11, "sync": 12}
    assert {m["key"] for m in audit["secondary"]} == {
        k for owner in owners for group in inv["templates"][owner]["secondaryMaps"].values() for k in group}
    entries = read(ROOT / "manifest.localized.json")["textures"]
    assert len(entries) == 140
    assert sum(len(e["bindings"]) for e in entries) == 661
    current = {e["name"]: e for e in entries[107:135]}
    assert Counter(e["bindings"][0]["property"] for e in current.values()) == {
        "_MainTex": 17, "_SpecMap": 9, "_BumpMap": 2}
    assert batch.STICKER in current and batch.CONTAINER not in current
    for m in audit["secondary"]:
        assert (m["name"] in current) == (m["action"] == "sync")
        if m["action"] == "sync":
            assert inv["textures"][m["key"]]["sharing"] == "item_unique"
    for name, item in current.items():
        expected = Counter(tuple(b[k] for k in BINDING) for b in inv["bindings"]
                           if b["texture"] in groups[name])
        assert Counter(tuple(b[k] for k in BINDING) for b in item["bindings"]) == expected
    sj1, = [e for e in entries if e["name"] == batch.BORROWED]
    borrowed = [b for b in sj1["bindings"] if b["templateId"] in owners]
    assert len(borrowed) == 6 and all(b["role"] == "UsePrefab" for b in borrowed)


def test_full_chains_and_native_protected_art():
    current = {e["name"]: e for e in read(ROOT / "manifest.localized.json")["textures"][107:]}
    for _, spec, main, maps in batch.batch(ROOT):
        for item in [main] + [m for _, m, sync in maps.values() if sync]:
            entry = current[item["name"]]
            assert entry == dict(item, payloadSha256=entry["payloadSha256"])
            layout, raw = batch.original(ROOT, entry)
            path = ROOT / entry["file"]
            data = payload(path, layout, entry["payloadSha256"])
            assert raw != data
            with Image.open(path.with_suffix(".mask.png")) as mask:
                levels = verify(layout, raw, data, mask, normal=entry["bindings"][0]["property"] == "_BumpMap")
            assert len(levels) == entry["mipCount"]
            before, after = (layout.preview(buf) for buf in (raw, data))
            for box in spec["protect"]:
                assert before.crop(box).tobytes() == after.crop(box).tobytes()
