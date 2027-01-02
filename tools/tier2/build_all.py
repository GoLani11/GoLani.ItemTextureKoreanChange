"""Extend the immutable Tier 1 and ammo packages with both Barter batches."""
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jsonschema import validate
from tools.compositing.crop_manager import ROOT
from tools.output import output_dir, write_json
from tools.tier2 import build_barter_a, build_barter_b
from tools.verification.qa_gate import read, require


def build(folder):
    first = folder.parent / "phase2"
    manifest = read(first / "manifest.localized.json")
    original = manifest["textures"]
    require(len(original) == 140, "Tier 1 package incomplete")
    ammo = read(folder / "manifest.ammo.json")["textures"]
    require(len(ammo) == 68, "Ammo package incomplete")
    barter = build_barter_a.build(folder) + build_barter_b.build(folder)
    merged = dict(manifest, textures=original + ammo + barter)
    validate(merged, read(ROOT / "schemas/runtime.schema.json"))
    files = {e["file"].casefold() for e in merged["textures"]}
    require(len(files) == len(merged["textures"]), "Duplicate DDS path")
    for e in original:
        dst = folder / e["file"]
        if not dst.exists():
            shutil.copyfile(first / e["file"], dst)
        require(dst.read_bytes() == (first / e["file"]).read_bytes(), f"Tier 1 drift: {dst}")
    write_json(folder / "manifest.localized.json", merged)
    print(f"Tier 1 {len(original)} + ammo {len(ammo)} + barter {len(barter)} = {len(files)} DDS")
    return merged


if __name__ == "__main__":
    build(output_dir("tier2"))
