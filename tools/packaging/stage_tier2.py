"""Stage only the verified unified manifest, Release plugin, and its DDS files."""
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.output import output_dir
from tools.packaging.stage_phase1 import DLL, PLUGIN, ROOT, copy_runtime
from tools.tier2.qa_tier2 import gate
from tools.verification.qa_gate import read, require

DEST = ROOT / "dist" / "tier2" / "BepInEx" / "plugins" / PLUGIN


def stage(folder, dll=DLL, dest=DEST):
    if not dll.is_file():
        raise FileNotFoundError(f"Missing Release plugin: {dll}")
    report = gate(folder)
    manifest = read(folder / "manifest.localized.json")
    require(report["totals"]["textures"] == len(manifest["textures"]) and
            len(report["barter_a"]["categories"]) + len(report["barter_b"]["categories"]) == 9,
            "Incomplete unified Tier 2 package")
    copy_runtime(folder, dll, dest, [t["file"] for t in manifest["textures"]])


if __name__ == "__main__":
    stage(output_dir("tier2"))
