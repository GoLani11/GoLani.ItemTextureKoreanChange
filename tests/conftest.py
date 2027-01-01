"""Optional replay of previously extracted assets for offline integration tests."""
import os
from hashlib import sha256

import pytest

from tools.inventory import Inventory, scan
from tools.inventory.catalog import read_json
from tools.output import WORKSPACE


@pytest.fixture(scope="module")
def phase_inventory():
    def load(phase, templates):
        if os.environ.get("GOLANI_OFFLINE", "1") == "0":
            return scan(templates)

        folder = WORKSPACE / phase
        report = read_json(folder / "inventory.json")
        assert set(report["templates"]) == set(templates)
        payloads = {}
        for key, tex in report["textures"].items():
            root = "passthrough" if phase == "phase0" else "originals"
            path = folder / root / (tex["name"] + ".dds")
            if path.is_file():
                data = path.read_bytes()[128:]
                assert sha256(data).hexdigest() == tex["sha256"]
                payloads[key] = data
        return Inventory(report, payloads)

    return load
