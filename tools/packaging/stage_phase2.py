"""Verify and stage the unified offline runtime package."""
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.output import output_dir
from tools.packaging.stage_phase1 import DLL, PLUGIN, ROOT, copy_runtime
from tools.phase2.qa_phase2 import gate
from tools.verification.qa_gate import read

DEST = ROOT / "dist" / "phase2" / "BepInEx" / "plugins" / PLUGIN


def stage(folder, dll=DLL, dest=DEST):
    if not dll.is_file():
        raise FileNotFoundError(f"Missing Release plugin: {dll}")
    gate(folder)
    manifest = read(folder / "manifest.localized.json")
    copy_runtime(folder, dll, dest, [t["file"] for t in manifest["textures"]])


if __name__ == "__main__":
    stage(output_dir("phase2"))
