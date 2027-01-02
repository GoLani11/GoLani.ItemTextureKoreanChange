"""Merge Phase 1, injectors, medical packaging and food into one verified runtime."""
import argparse
import shutil
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.output import output_dir, write_json
from tools.phase2 import build_food_a, build_food_b, build_meds, build_stims, state_db
from tools.phase2.qa_phase2 import gate
from tools.phase2 import bugfix
from tools.verification.qa_gate import read, require


def record(folder):
    labels = read(folder / "stims_audit.json")["labels"]
    targets = {entry["name"] for entry, _, _ in build_stims.batch(folder)}
    with closing(state_db.connect(folder / "tier1_state.sqlite")) as db, db:
        for label in labels:
            if label["name"] in targets:
                steps = ["ready_track_b", "qa_passed"]
            else:
                continue
            for kind, keys in (("item", [label["templateId"]]), ("texture", label["textures"])):
                table = state_db.TABLES[kind]
                for key in keys:
                    status, = db.execute(f"SELECT status FROM {table} WHERE id=?", (key,)).fetchone()
                    if status == steps[-1] or status == "released" and steps[-1] == "qa_passed":
                        continue
                    for step in steps:
                        if status != step:
                            state_db.transition(db, kind, key, step)
        inventory, groups, spec = build_meds.catalog(folder)
        for keys, _, _, maps in build_meds.batch(folder):
            keys.extend(key for key, _, sync in maps.values() if sync)
            for key in keys:
                mark(db, "texture", key, "qa_passed")
        for name in spec["no_text"]:
            for key in groups[name]:
                mark(db, "texture", key, "no_text")
        for key, item in inventory["templates"].items():
            if item["category"] == "meds" and item["status"] != "phase1_done":
                names = {inventory["textures"][k]["name"] for k in item["packaging"]}
                mark(db, "item", key, "no_text" if names <= set(spec["no_text"]) else "qa_passed")
        build_food_a.record(folder, db, mark)
        build_food_b.record(folder, db, mark)
        # Historical templates may still have queue rows after an inventory rescan.
        states = Counter(status for key, status in db.execute("SELECT id,status FROM items")
                         if key in inventory["templates"])
        require(states.get("phase1_done") == 8 and states.get("no_text") == 7
                and states.get("qa_passed", 0) + states.get("released", 0) == 77
                and sum(states.values()) == 92, "Unfinished Tier 1 queue")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "Broken state links")


def mark(db, kind, key, target):
    table = state_db.TABLES[kind]
    current, = db.execute(f"SELECT status FROM {table} WHERE id=?", (key,)).fetchone()
    if current == target or current == "released":
        return
    if current == "discovered":
        state_db.transition(db, kind, key, "extracted")
        current = "extracted"
    if target == "qa_passed" and current == "extracted":
        state_db.transition(db, kind, key, "ready_track_b")
    state_db.transition(db, kind, key, target)


def build(folder, *, record_qa=False):
    phase1 = folder.parent / "phase1"
    manifest = read(phase1 / "manifest.localized.json")
    entries = build_stims.build(folder)
    entries.extend(build_meds.build(folder))
    entries.extend(build_food_a.build(folder))
    entries.extend(build_food_b.build(folder))
    for entry in manifest["textures"]:
        path = entry["file"]
        require(path == f"localized/{entry['name']}.dds" and Path(path).parent == Path("localized"),
                "Unexpected Phase 1 path")
        shutil.copyfile(phase1 / path, folder / path)
    manifest["textures"].extend(entries)
    write_json(folder / "manifest.localized.json", manifest)
    bugfix.build(folder)
    report = gate(folder)
    if record_qa:
        record(folder)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-qa", action="store_true", help="Update the queue after successful QA")
    build(output_dir("phase2"), **vars(parser.parse_args()))
