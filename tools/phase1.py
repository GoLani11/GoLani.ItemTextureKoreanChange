"""Extract audited Phase 1 diffuse maps and stage packaging-only passthrough DDS."""
import argparse
import re
import sys
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image

from tools.extraction import Layout
from tools.inventory import DEFAULT_ROOT, Inventory, scan
from tools.inventory.catalog import read_json
from tools.output import output_dir, write_json
from jsonschema import validate

ROOT = Path(__file__).resolve().parents[1]
PRESET = read_json(ROOT / "localization/presets/phase1.json")
IDS = {label: item["templateId"] for label, item in PRESET.items()}
AUXILIARY = {
    "item_icegeen_LOD0_diff": ("RatCola", "Borrowed cup and pull-tab material"),
    "item_food_sprats_fishpiece_LOD0_diff": ("Sprats", "Fish piece only"),
}
BINDING = ("templateId", "role", "rendererPath", "materialSlot", "materialName", "shader", "property")
FIELDS = ("name", "cab", "pathId", "width", "height", "format", "mipCount", "sRGB")


def build(inventory: Inventory, out: Path) -> None:
    report = inventory.report
    expected = {(item["templateId"], name) for item in PRESET.values() for name in item["targets"]}
    manifest = {"version": 1, "mode": "passthrough", "textures": []}
    originals = out / "originals"
    originals.mkdir(parents=True, exist_ok=True)
    (out / "passthrough").mkdir(exist_ok=True)
    warnings = []
    seen = set()
    for key, tex in report["textures"].items():
        hits = [b for b in report["bindings"] if b["texture"] == key]
        props = {b["property"] for b in hits}
        name = tex["name"]
        users = tex["sharedByTemplates"]
        if len(users) > 1:
            warnings.append({"texture": key, "name": name, "properties": sorted(props),
                             "templates": users, "warning": "Shared within Phase 1. Excluded."})
        if "_MainTex" not in props:
            tex["audit"] = "Excluded: " + ", ".join(sorted(props))
            continue
        if name == "Untitled 14" and all(b["shader"] == "Custom/Additive" for b in hits):
            tex["audit"] = "Excluded: muzzle flash effect"
            continue
        if (props != {"_MainTex"} or len(users) != 1 or name.casefold() in seen
                or not re.fullmatch(r"[A-Za-z0-9_-]+", name)
                or any(b["shader"] != "p0/Reflective/Bumped Specular SMap" for b in hits)):
            raise ValueError(f"Review ambiguous or unexpected diffuse map: {key} {name}")
        seen.add(name.casefold())
        pair = users[0], name
        if pair in expected:
            expected.remove(pair)
            tex["audit"] = "Packaging"
        elif name in AUXILIARY and users[0] == IDS[AUXILIARY[name][0]]:
            tex["audit"] = "Inspection only: " + AUXILIARY[name][1]
        else:
            raise ValueError(f"Unreviewed diffuse map: {pair}")

        layout = Layout.from_texture(tex)
        target = originals / f"{name}.dds"
        data = inventory.payloads[key]
        layout.extract(data, target)
        payload = target.read_bytes()[128:]
        layout.validate(payload)
        if payload != data or sha256(payload).hexdigest() != tex["sha256"]:
            raise ValueError(f"Payload mismatch: {name}")
        with Image.open(target.with_suffix(".alpha.png")) as alpha:
            tex["alphaRange"] = list(alpha.getextrema())
        if name in AUXILIARY:
            continue
        relative = f"passthrough/{name}.dds"
        staged = copyfile(target, out / relative)
        if staged.read_bytes() != target.read_bytes():
            raise ValueError(f"Staged DDS mismatch: {name}")
        manifest["textures"].append({
            **{field: tex[field] for field in FIELDS}, "file": relative,
            "originalSha256": tex["sha256"], "payloadSha256": sha256(payload).hexdigest(),
            "bindings": [{field: b[field] for field in BINDING} for b in hits],
        })
    if expected:
        raise ValueError(f"Missing targets: {expected}")
    validate(manifest, read_json(ROOT / "schemas/runtime.schema.json"))
    write_json(out / "inventory.json", {**report, "sharedMapWarnings": warnings})
    write_json(out / "manifest.passthrough.json", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    build(scan(IDS.values(), root=parser.parse_args().root), output_dir("phase1"))
