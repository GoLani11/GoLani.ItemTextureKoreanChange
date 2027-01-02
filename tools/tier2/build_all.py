"""Merge the verified earlier batches with the final info/money build."""
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jsonschema import validate
from tools.compositing.crop_manager import ROOT
from tools.output import output_dir, write_json
from tools.tier2 import build_barter_a, build_barter_b, build_info_money
from tools.extraction import Layout
from tools.verification.qa_gate import payload
from tools.verification.qa_gate import read, require


def build(folder):
    first = folder.parent / "phase2"
    manifest = read(first / "manifest.localized.json")
    original = manifest["textures"]
    require(len(original) == 140, "Tier 1 package incomplete")
    ammo = read(folder / "manifest.ammo.json")["textures"]
    require(len(ammo) == 68, "Ammo package incomplete")
    barter = []
    for name, builder, count in (("a", build_barter_a, 90), ("b", build_barter_b, 274)):
        path = folder / f"manifest.barter_{name}.json"
        rows = read(path)["textures"] if path.exists() else builder.build(folder)
        require(len(rows) == count, f"Incomplete Barter {name}")
        barter.extend(rows)
    for e in ammo + barter:
        payload(folder / e["file"], Layout.from_texture(e), e["payloadSha256"])
    info = build_info_money.build(folder)
    merged = dict(manifest, textures=original + ammo + barter + info)
    validate(merged, read(ROOT / "schemas/runtime.schema.json"))
    files = {e["file"].casefold() for e in merged["textures"]}
    require(len(files) == len(merged["textures"]), "Duplicate DDS path")
    require(len(files) == len({build_info_money.key(e) for e in merged["textures"]}), "Duplicate object")
    for e in original:
        dst = folder / e["file"]
        if not dst.exists():
            shutil.copyfile(first / e["file"], dst)
        require(dst.read_bytes() == (first / e["file"]).read_bytes(), f"Tier 1 drift: {dst}")
    write_json(folder / "manifest.localized.json", merged)
    print(f"Tier 1 {len(original)} + ammo {len(ammo)} + barter {len(barter)} + info {len(info)} = {len(files)} DDS")
    return merged


if __name__ == "__main__":
    build(output_dir("tier2"))
