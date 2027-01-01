"""Import only verified injector originals from an explicitly supplied Windows bundle tree."""
import argparse
from hashlib import sha256
from pathlib import Path

import UnityPy

from tools.extraction import Layout
from tools.output import output_dir
from tools.phase2.build_stims import MAPS, batch
from tools.unity_compat import unity6_reader
from tools.verification.qa_gate import read, require


def cache(folder, windows):
    textures = read(folder / "tier1_inventory.json")["textures"]
    keys = {k for _, _, a in batch(folder) for k in a["textures"]}
    keys.update(k for k, t in textures.items() if t["name"] in MAPS.values())
    cache_objects(folder, windows, textures, keys)


def cache_objects(folder, windows, textures, keys):
    root = windows.resolve(strict=True)
    for key in sorted(keys):
        t = textures[key]
        path = (root / t["bundle"]).resolve(strict=True)
        require(path.is_relative_to(root), f"Unexpected bundle path: {path}")
        with unity6_reader():
            env = UnityPy.load(path.read_bytes())
            obj, = [o for o in env.objects if o.type.name == "Texture2D" and
                    o.path_id == int(t["pathId"]) and o.assets_file.name == t["cab"]]
            raw = bytes(obj.read().get_image_data())
        require(sha256(raw).hexdigest() == t["sha256"], f"Source changed: {key}")
        dds = Layout.from_texture(t).dds(raw)
        dest = folder / "originals" / (t["name"] + ".dds")
        if not dest.exists():
            dest.write_bytes(dds)
        require(dest.read_bytes() == dds, f"Cached original mismatch: {dest}")
    print(f"Verified {len(keys)} source objects")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windows", type=Path, help="Root of an offline StreamingAssets/Windows tree")
    cache(output_dir("phase2"), parser.parse_args().windows)
