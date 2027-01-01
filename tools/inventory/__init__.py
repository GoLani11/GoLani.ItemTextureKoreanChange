"""Trace item prefabs through Unity pointers, retaining CAB-scoped identities."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Iterable

import UnityPy
from UnityPy.classes import PPtr
from UnityPy.enums import TextureFormat
from UnityPy.files import ObjectReader, SerializedFile

from tools.unity_compat import unity6_reader
from .catalog import DEFAULT_ROOT, SAMPLES, Record, catalog


@dataclass
class Inventory:
    report: Record
    payloads: dict[str, bytes]


def identity(obj: ObjectReader) -> str:
    return f"{obj.assets_file.name}:{obj.path_id}"


class Scanner:
    def __init__(self, windows: Path, graph: Record):
        self.env = UnityPy.Environment()
        self.bundles: dict[str, list[SerializedFile]] = {}
        self.sources: dict[str, str] = {}
        self.shaders: dict[str, str] = {}
        self.textures: Record = {}
        self.payloads: dict[str, bytes] = {}
        self.bindings: list[Record] = []
        self.renderers: list[Record] = []
        self.game_objects: Record = {}
        with unity6_reader():
            for path, info in graph.items():
                raw = (windows / path).read_bytes()
                if not raw.startswith(b"UnityFS\0"):
                    raise ValueError(f"Expected UnityFS in {path}")
                bundle = self.env.load_file(raw, name=path)
                files = [f for f in bundle.files.values() if isinstance(f, SerializedFile)]
                if not files:
                    raise ValueError(f"No serialized files in {path}")
                self.bundles[path] = files
                for f in files:
                    self.sources[f.name] = path
                    info["cabs"].append({"name": f.name, "version": f.header.version,
                                         "unity": f.unity_version})

    def texture(self, obj: ObjectReader, template: str) -> str:
        key = identity(obj)
        if key not in self.textures:
            tex = obj.read()
            data = bytes(tex.get_image_data())
            self.payloads[key] = data
            self.textures[key] = {
                "bundle": self.sources[obj.assets_file.name],
                "cab": obj.assets_file.name, "pathId": str(obj.path_id), "name": tex.m_Name,
                "width": tex.m_Width, "height": tex.m_Height,
                "format": TextureFormat(tex.m_TextureFormat).name, "mipCount": tex.m_MipCount,
                "colorSpace": tex.m_ColorSpace, "sRGB": tex.m_ColorSpace == 1,
                "isReadable": tex.m_IsReadable, "sha256": sha256(data).hexdigest(),
                "sharedByTemplates": [],
            }
        users = self.textures[key]["sharedByTemplates"]
        if template not in users:
            users.append(template)
        return key

    def renderer(self, obj: ObjectReader, owner: str, context: Record) -> None:
        entry = {**context, "gameObject": owner, "rendererPath": self.game_objects[owner]["path"],
                 "renderer": identity(obj),
                 "rendererType": obj.type.name, "bundle": self.sources[obj.assets_file.name]}
        self.renderers.append(entry)
        for slot, ptr in enumerate(obj.read().m_Materials):
            if not ptr:
                continue
            material = ptr.deref()
            mat = material.read()
            shader_id = None
            if mat.m_Shader:
                shader = mat.m_Shader.deref()
                shader_id = identity(shader)
                if shader_id not in self.shaders:
                    parsed = shader.read()
                    self.shaders[shader_id] = parsed.m_Name or parsed.m_ParsedForm.m_Name
            for prop, value in mat.m_SavedProperties.m_TexEnvs:
                if not value.m_Texture:
                    continue
                texture = value.m_Texture.deref()
                if texture.type.name != "Texture2D":
                    continue
                self.bindings.append({
                    **entry, "materialSlot": slot, "material": identity(material),
                    "materialName": mat.m_Name, "shaderId": shader_id,
                    "shader": self.shaders[shader_id] if shader_id else None, "property": prop,
                    "texture": self.texture(texture, context["templateId"]),
                })

    def walk(self, obj: ObjectReader, parent: str | None, context: Record, seen: set[str]) -> None:
        key = identity(obj)
        if key in seen:
            return
        seen.add(key)
        go = obj.read()
        path = f"{self.game_objects[parent]['path']}/{go.m_Name}" if parent else go.m_Name
        node = self.game_objects.setdefault(key, {
            "name": go.m_Name, "parent": parent, "path": path, "links": {},
        })
        for pair in go.m_Component:
            if not pair.component:
                continue
            component = pair.component.deref()
            kind = component.type.name
            if kind in ("Transform", "RectTransform"):
                for child in component.read().m_Children:
                    self.walk(child.deref_parse_as_object().m_GameObject.deref(), key, context, seen)
            elif kind.endswith("Renderer"):
                self.renderer(component, key, context)
            elif kind == "MonoBehaviour" and context["role"] == "UsePrefab" and not parent:
                # The actual usable models are separate prefab roots, sometimes
                # in other bundles containing multiple unrelated item variants.
                fields = component.read_typetree()
                for field in ("_weaponObject", "_weaponObjectSimple"):
                    if ref := fields.get(field):
                        ptr = PPtr(assetsfile=component.assets_file, **ref)
                        if ptr:
                            model = ptr.deref()
                            node["links"][field] = identity(model)
                            self.walk(model, None, {**context, "link": field}, seen)

    def prefab(self, template: str, role: str, path: str) -> None:
        candidates = [(name, ptr) for f in self.bundles[path] for name, ptr in f.container.items()
                      if name.lower().endswith(".prefab") and ptr.type.name == "GameObject"]
        matches = [(name, ptr) for name, ptr in candidates
                   if Path(name).stem.lower() == Path(path).stem.lower()]
        if len(matches or candidates) != 1:
            raise ValueError(f"Cannot identify a unique prefab for {path}")
        name, ptr = (matches or candidates)[0]
        root = ptr.deref()
        self.walk(root, None, {"templateId": template, "role": role, "prefab": name,
                               "prefabRoot": identity(root), "link": "root"}, set())


def scan(templates: Iterable[str] = (), categories: Iterable[str] = (),
         root: Path = DEFAULT_ROOT) -> Inventory:
    windows, items, graph = catalog(root, templates, categories)
    scanner = Scanner(windows, graph)
    for key, item in items.items():
        for role, path in item["prefabs"].items():
            scanner.prefab(key, role, path)
    return Inventory({"templates": items, "bundles": graph, "gameObjects": scanner.game_objects,
                      "renderers": scanner.renderers,
                      "bindings": scanner.bindings, "textures": scanner.textures}, scanner.payloads)
