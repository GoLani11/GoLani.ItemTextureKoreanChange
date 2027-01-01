"""SPT database, locales and Windows bundle dependency resolution."""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path(r"D:\SPT")
SAMPLES = {
    "TarCola": "57514643245977207f2c2d09",
    "RatCola": "60b0f93284c20f0feb453da7",
    "Sprats": "5bc9c29cd4351e003562b8a3",
    "Analgin": "544fb37f4bdc2dee738b4567",
    "SJ6": "5c0e531d86f7747fa23f4d42",
}
Record = dict[str, Any]


def read_json(path: Path) -> Record:
    return json.loads(path.read_bytes())


def select_items(items: Record, templates: Iterable[str], categories: Iterable[str]) -> list[str]:
    selected = dict.fromkeys(templates)
    parents = set(categories)
    if unknown := (set(selected) | parents) - items.keys():
        raise ValueError(f"Unknown IDs: {sorted(unknown)}")
    if parents:
        for key, item in items.items():
            if item.get("_type") != "Item":
                continue
            parent = item.get("_parent")
            seen = set()
            while parent and parent not in seen:
                if parent in parents:
                    selected[key] = None
                    break
                seen.add(parent)
                parent = items.get(parent, {}).get("_parent")
    if not selected:
        raise ValueError("No templates selected")
    return list(selected)


def catalog(root: Path, templates: Iterable[str], categories: Iterable[str]) -> tuple[Path, Record, Record]:
    windows = root / "EscapeFromTarkov_Data/StreamingAssets/Windows"
    runtime = root / "SPT_Runtime"
    db = runtime / "SPT_Data/database"
    items = read_json(db / "templates/items.json")
    locales = {lang: read_json(db / f"locales/global/{lang}.json") for lang in ("en", "kr", "ru")}
    mod = runtime / "user/mods/SPT-Korean/spt5/locale/global.kr.json"
    if mod.is_file():
        locales["SPT-Korean"] = read_json(mod)

    selected = {}
    for key in select_items(items, templates, categories):
        item = items[key]
        props = item["_props"]
        selected[key] = {
            "name": item["_name"], "parent": item["_parent"],
            "locales": {lang: {field: data.get(f"{key} {field}") for field in ("Name", "ShortName")}
                        for lang, data in locales.items()},
            "prefabs": {role: path for role in ("Prefab", "UsePrefab")
                        if (path := (props.get(role) or {}).get("path"))},
        }
    manifest = read_json(windows / "Windows.json")
    graph: Record = {}
    pending = [path for t in selected.values() for path in t["prefabs"].values()]
    while pending:
        path = pending.pop()
        if path not in graph:
            dependencies = manifest[path]["Dependencies"]
            graph[path] = {"dependencies": dependencies, "cabs": []}
            pending.extend(dependencies)
    return windows, selected, graph
