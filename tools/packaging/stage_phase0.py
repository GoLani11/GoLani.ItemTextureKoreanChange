"""Stage a Release build and both verified DDS sets locally. Never install them."""

import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = "GoLani.ItemTextureKoreanChange"
SOURCE = ROOT / "workspace" / "phase0"
DEST = ROOT / "dist" / "phase0" / "BepInEx" / "plugins" / PLUGIN


def inputs() -> dict[str, Path]:
    dll = ROOT / "src" / PLUGIN / "bin" / "Release" / "net10.0" / f"{PLUGIN}.dll"
    if not dll.is_file():
        raise FileNotFoundError(f"Build the Release solution first. Missing {dll}")
    files = {dll.name: dll}
    for mode in ("passthrough", "testpattern"):
        manifest = SOURCE / f"manifest.{mode}.json"
        data = json.loads(manifest.read_bytes())
        if data["version"] != 1 or data["mode"] != mode or len(data["textures"]) != 7:
            raise ValueError(f"Unexpected Phase 0 manifest: {manifest}")
        files[manifest.name] = manifest
        for texture in data["textures"]:
            name = texture["file"]
            if not re.fullmatch(rf"{mode}/[A-Za-z0-9_-]+\.dds", name) or name in files:
                raise ValueError(f"Unexpected or duplicate DDS path: {name}")
            file = SOURCE / name
            raw = file.read_bytes()
            header = 148 if raw[84:88] == b"DX10" else 128
            if raw[:4] != b"DDS " or hashlib.sha256(raw[header:]).hexdigest() != texture["payloadSha256"]:
                raise ValueError(f"DDS header or payload mismatch: {file}")
            files[name] = file
    return files


def main() -> None:
    files = inputs()
    for name in files:
        target = DEST / name
        if not target.resolve().is_relative_to(ROOT) or target.is_symlink():
            raise ValueError(f"Unsafe staging destination: {target}")
    if DEST.exists():
        extras = {p.relative_to(DEST).as_posix() for p in DEST.rglob("*") if p.is_file()} - files.keys()
        if extras:
            raise ValueError(f"Unexpected files in staging directory: {sorted(extras)}")
    for name, source in files.items():
        target = DEST / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if target.read_bytes() != source.read_bytes():
            raise OSError(f"Staging verification failed for {name}")

    print(f"Verified {len(files)} files under {DEST}")
    print("Manual PowerShell installation command (not executed)")
    print(rf"Copy-Item -LiteralPath '{str(DEST).replace("'", "''")}' -Destination 'D:\SPT\BepInEx\plugins' -Recurse -Force")


if __name__ == "__main__":
    main()
