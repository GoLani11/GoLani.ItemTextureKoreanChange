"""Stage the local Release DLL and only the verified Phase 1 runtime files."""
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import ROOT
from tools.output import output_dir
from tools.packaging.stage_phase0 import PLUGIN
from tools.verification.qa_gate import gate

DEST = ROOT / "dist" / "phase1" / "BepInEx" / "plugins" / PLUGIN
DLL = ROOT / "src" / PLUGIN / "bin" / "Release" / "net10.0" / f"{PLUGIN}.dll"


def stage(folder, dll, dest):
    if not dll.is_file():
        raise FileNotFoundError(f"Missing Release plugin: {dll}")
    report = gate(folder)
    if len(report["textures"]) != 17:
        raise ValueError("Expected ten diffuse, six specular and one normal texture")
    copy_runtime(folder, dll, dest, [f"localized/{name}.dds" for name in report["textures"]])


def copy_runtime(folder, dll, dest, paths):
    files = {dll.name: dll, "manifest.localized.json": folder / "manifest.localized.json"}
    for relative in paths:
        files[relative] = folder / relative
    for name in files:
        target = dest / name
        if target.resolve() != target.absolute() or not target.is_relative_to(ROOT / "dist"):
            raise ValueError(f"Unsafe staging path: {target}")
    existing = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
    if existing - files.keys():
        raise ValueError(f"Unexpected staged files: {sorted(existing - files.keys())}")
    for name, source in files.items():
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            shutil.copyfile(source, target)
        if target.read_bytes() != source.read_bytes():
            raise OSError(f"Staged byte mismatch: {name}")
    if (ROOT / "src" / PLUGIN / "PluginConfig.cs").stat().st_mtime > dll.stat().st_mtime:
        print("Release DLL predates PluginConfig.cs. Set [General] Mode = Localized or rebuild and restage.")
    print(f"Verified {len(files)} files under {dest}")


if __name__ == "__main__":
    stage(output_dir("phase1"), DLL, DEST)
