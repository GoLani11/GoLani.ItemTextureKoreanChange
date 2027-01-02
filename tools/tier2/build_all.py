"""Merge ammo DDS with the immutable Tier 1 runtime files."""
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jsonschema import validate
from tools.compositing.crop_manager import ROOT
from tools.output import output_dir, write_json
from tools.tier2 import build_ammo
from tools.verification.qa_gate import read, require


def build(folder):
    first = folder.parent / "phase2"
    manifest = read(first / "manifest.localized.json")
    original = manifest["textures"]
    require(len(original) == 140, "Tier 1 package incomplete")
    ammo = build_ammo.build(folder)
    merged = dict(manifest, textures=original + ammo)
    validate(merged, read(ROOT / "schemas/runtime.schema.json"))
    files = {e["file"].casefold() for e in merged["textures"]}
    require(len(files) == len(merged["textures"]), "Duplicate DDS path")
    for e in original:
        shutil.copyfile(first / e["file"], folder / e["file"])
    write_json(folder / "manifest.localized.json", merged)
    print(f"Tier 1 {len(original)} + ammo {len(ammo)} = {len(files)} DDS")
    return merged


if __name__ == "__main__":
    build(output_dir("tier2"))
