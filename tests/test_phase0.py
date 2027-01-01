"""Integration tests use installed assets or GOLANI_OFFLINE snapshots and temporary outputs."""

import json
import struct
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest
import texture2ddecoder
from PIL import Image

from tools.compression.phase0 import build
from tools.inventory import SAMPLES, Inventory

EXPECTED = {
    "item_tarcola_LOD0_diff": ("TarCola", 1024, 1024, "DXT5", 11, 6),
    "item_ratcola_LOD0_diff": ("RatCola", 1024, 1024, "DXT5", 11, 4),
    "item_food_sprats_D": ("Sprats", 1024, 512, "DXT5", 11, 1),
    "item_food_sprats_LOD0_diff": ("Sprats", 1024, 512, "DXT5", 11, 2),
    "item_food_sprats_LOD1_diff": ("Sprats", 1024, 1024, "DXT1", 11, 1),
    "item_analgin_LOD0_diff": ("Analgin", 512, 512, "DXT1", 10, 4),
    "stimulator_SJ6": ("SJ6", 1024, 1024, "DXT5", 11, 5),
}


@pytest.fixture(scope="module")
def inventory(phase_inventory) -> Inventory:
    return phase_inventory("phase0", SAMPLES.values())


@pytest.fixture(scope="module")
def output(inventory, tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("phase0")
    build(inventory, directory)
    return directory


def manifest(out, mode):
    data = json.loads((out / f"manifest.{mode}.json").read_bytes())
    assert data["version"] == 1 and data["mode"] == mode
    assert len(data["textures"]) == len(EXPECTED)
    entries = {tex["name"]: tex for tex in data["textures"]}
    assert entries.keys() == EXPECTED.keys()
    return entries


def test_v23_graph_and_extensionless_bundle(inventory):
    report = inventory.report
    graph = report["bundles"]
    assert set(report["templates"]) == set(SAMPLES.values())
    for key, template in report["templates"].items():
        assert all(template["locales"][lang]["Name"] for lang in ("en", "kr", "ru"))
        assert set(template["prefabs"]) == {"Prefab", "UsePrefab"}
        for role, bundle in template["prefabs"].items():
            assert bundle in graph
            assert any(b["templateId"] == key and b["role"] == role and b["property"] == "_MainTex"
                       and b["shader"] and "/" in b["rendererPath"] for b in report["bindings"])
    for info in graph.values():
        assert info["cabs"] and all(cab["version"] == 23 for cab in info["cabs"])
        assert set(info["dependencies"]) <= graph.keys()
    sj6 = next(t for t in report["textures"].values() if t["name"] == "stimulator_SJ6")
    assert sj6["bundle"].endswith("/stimulator_sj6_diff")
    assert sj6["bundle"] in graph
    assert sj6["sharedByTemplates"] == [SAMPLES["SJ6"]]


def test_shared_maps_and_accessory_exclusions(inventory, output):
    report = inventory.report
    for prop, suffix in (("_BumpMap", "nrm"), ("_SpecMap", "gloss")):
        key, tex = next((k, t) for k, t in report["textures"].items()
                        if t["name"] == f"item_tarcola_LOD0_{suffix}")
        users = {SAMPLES["TarCola"], SAMPLES["RatCola"]}
        assert set(tex["sharedByTemplates"]) == users
        assert {b["templateId"] for b in report["bindings"]
                if b["texture"] == key and b["property"] == prop} == users
    for mode in ("testpattern", "passthrough"):
        entries = manifest(output, mode)
        targeted = {f"{t['cab']}:{t['pathId']}" for t in entries.values()}
        assert all(b["property"] == "_MainTex" for b in report["bindings"] if b["texture"] in targeted)
        assert {p.stem for p in (output / mode).glob("*.dds")} == EXPECTED.keys()
        assert {t["name"] for k, t in report["textures"].items() if k in targeted} == EXPECTED.keys()


def test_renderer_paths_follow_actual_game_objects(inventory):
    objects = inventory.report["gameObjects"]
    for binding in inventory.report["bindings"]:
        key = binding["gameObject"]
        names = [objects[key]["name"]]
        while parent := objects[key]["parent"]:
            key = parent
            names.append(objects[key]["name"])
        assert "/".join(reversed(names)) == binding["rendererPath"]
        root = binding["prefabRoot"]
        if binding["link"] == "root":
            assert key == root
        else:
            assert key == objects[root]["links"][binding["link"]]
        assert binding["shaderId"] and binding["shader"]


@pytest.mark.parametrize("name", EXPECTED)
def test_dds_roundtrip_and_all_mip_blocks(name, inventory, output):
    item, width, height, fmt, count, bindings = EXPECTED[name]
    stride = 16 if fmt == "DXT5" else 8
    decoder = texture2ddecoder.decode_bc3 if stride == 16 else texture2ddecoder.decode_bc1
    payloads = []
    for mode in ("passthrough", "testpattern"):
        tex = manifest(output, mode)[name]
        assert (tex["width"], tex["height"], tex["format"], tex["mipCount"]) == (width, height, fmt, count)
        assert tex["sRGB"] is True
        assert len(tex["bindings"]) == bindings
        assert all(b["templateId"] == SAMPLES[item] and b["property"] == "_MainTex"
                   and b["materialSlot"] == 0 and b["shader"] for b in tex["bindings"])
        assert tex["file"] == f"{mode}/{name}.dds"
        file = output / tex["file"]
        dds = file.read_bytes()
        assert dds[:4] == b"DDS " and dds[84:88] == fmt.encode()
        assert struct.unpack_from("<7I", dds, 4) == (
            124, 0xA1007, height, width, width * height // 16 * stride, 0, count)
        assert struct.unpack_from("<II", dds, 76) == (32, 4)
        assert struct.unpack_from("<I", dds, 108)[0] == 0x401008
        data = dds[128:]
        assert sha256(data).hexdigest() == tex["payloadSha256"]
        original = inventory.payloads[f"{tex['cab']}:{tex['pathId']}"]
        assert sha256(original).hexdigest() == tex["originalSha256"]
        if mode == "passthrough":
            assert data == original and tex["originalSha256"] == tex["payloadSha256"]
        else:
            assert data != original
        payloads.append(data)
        pixels = np.frombuffer(decoder(data, width, height), np.uint8).reshape(height, width, 4)[::-1]
        with Image.open(file.with_suffix(".rgb.png")) as rgb, Image.open(file.with_suffix(".alpha.png")) as alpha:
            assert np.array_equal(np.asarray(rgb), pixels[:, :, 2::-1])
            assert np.array_equal(np.asarray(alpha), pixels[:, :, 3])

    # Independently project the top-level mask onto mip blocks. All seven
    # sample layouts have power-of-two sides. Clamp the short axis to one.
    with Image.open(output / "testpattern" / f"{name}.mask.png") as mask:
        y, x = np.nonzero(np.asarray(mask)[::-1])
    offset = 0
    for mip in range(count):
        w, h = max(1, width >> mip), max(1, height >> mip)
        nx, ny = (w + 3) // 4, (h + 3) // 4
        size = nx * ny * stride
        old, new = (data[offset:offset + size] for data in payloads)
        a, b = (np.frombuffer(raw, np.uint8).reshape(ny, nx, stride) for raw in (old, new))
        touched = np.zeros((ny, nx), dtype=bool)
        touched[(y >> mip) // 4, (x >> mip) // 4] = True
        assert np.array_equal(a[~touched], b[~touched]), mip
        if stride == 16:
            assert np.array_equal(a[:, :, :8], b[:, :, :8]), mip
        before, after = (np.frombuffer(decoder(raw, w, h), np.uint8).reshape(h, w, 4)
                         for raw in (old, new))
        changed = np.any(before[:, :, :3] != after[:, :, :3], axis=2)
        allowed = touched.repeat(4, axis=0).repeat(4, axis=1)[:h, :w]
        assert not np.any(changed & ~allowed), mip
        if mip == 0:
            assert changed.any() and not touched.all()
        offset += size
    assert len(payloads[0]) == len(payloads[1]) == offset
