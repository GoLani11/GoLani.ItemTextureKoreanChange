"""Rebuild just the five live corrections from cached inputs. Run as a module."""
from hashlib import sha256

import cv2
from PIL import Image

from tools.compositing.crop_manager import ROOT
from tools.compression import patch_rgb
from tools.output import output_dir, write_json
from tools.phase2 import build_meds, food_renderer, illustrated, med_renderer, surfaces
from tools.phase2.stim_renderer import faces
from tools.phase2.surfaces import AI, CMS, GAL, GLASS, LOOT, PILLS
from tools.verification.qa_gate import payload, read, require

CAR = "590c661e86f7741e566b646a"
# Sanitar's surgical kit has a different ID from his medical bag.
OWNERS = {
    AI: {"5755356824597772cb798962", "590c657e86f77412b013051d", "544fb45d4bdc2dee738b4568"},
    CMS: {"5d02778e86f774203e7dedbe", "5e99735686f7744bfc4af32c"},
    GAL: {"5448ff904bdc2d6f028b456e"},
    GLASS: {"5d40407c86f774318526545a", "614451b71e5874611e2c7ae5"},
    PILLS: {"544fb37f4bdc2dee738b4567", CAR},
}
OWNERS[LOOT] = OWNERS[GLASS]
EXTRA = (AI+"nrm", AI+"gloss", GLASS+"nrm", LOOT+"G", CMS+"gloss")
ANALGIN = (PILLS+"diff", PILLS+"gloss")
DIFFUSE = (AI+"diff", CMS+"diff", GAL+"diff", GLASS+"diff")
TARGETS = DIFFUSE + ANALGIN + EXTRA


def entries(folder):
    inv = read(folder / "tier1_inventory.json")
    textures = inv["textures"]
    result = {}
    for name in (LOOT+"D",) + TARGETS:
        key, = [k for k, t in textures.items() if t["name"] == name]
        prop, = textures[key]["properties"]
        item = build_meds.entry(inv, [key], prop)
        prefix = next(p for p in OWNERS if name.startswith(p))
        owners = OWNERS[prefix] | ({CAR} if name == AI+"diff" else set())
        require({b["templateId"] for b in item["bindings"]} == owners, f"Owner drift: {name}")
        if prop != "_MainTex":
            main = result[prefix+("D" if prefix == LOOT else "diff")]
            for b in item["bindings"]:
                require(dict(b, property="_MainTex") in main["bindings"], f"Unpaired slot: {name}")
        result[name] = item
    return result


def specs():
    for tag in ("meds", "food_a", "food_b"):
        for s in read(ROOT / f"localization/specs/phase2_{tag}.json")["textures"]:
            if s["source_texture"] in DIFFUSE + (LOOT+"D",):
                yield s


def render(folder):
    items = entries(folder)
    phase1 = folder.parent / "phase1"
    fonts = faces(phase1)
    art_fonts = illustrated.faces(phase1)
    for spec in specs():
        name = spec["source_texture"]
        item = items[name]
        layout, raw = build_meds.original(folder, item)
        base = layout.preview(raw).convert("RGB")
        if name == LOOT+"D":
            gloss = items[LOOT+"G"]
            gl, gr = build_meds.original(folder, gloss)
            plate, mask = surfaces.loot_gloss(gl.preview(gr).convert("RGB"), spec, art_fonts)
            yield gloss, gl, gr, patch_rgb(gl, gr, plate, mask), mask, None, [], spec
            continue
        if "panels" in spec:
            canvas, mask, prints = med_renderer.compose(base, spec["panels"], fonts)
        elif name == GAL+"diff":
            canvas, mask, prints = food_renderer.compose(base, spec, fonts)
        else:
            canvas, mask, prints = illustrated.compose(base, spec, art_fonts)
            normal = items[GLASS+"nrm"]
            nl, nr = build_meds.original(folder, normal)
            zone, ink = surfaces.glass_print(spec, prints)
            canvas, mask = surfaces.glass_diffuse(base, canvas, mask, zone, ink, nl.preview(nr))
            data, area, measurements = surfaces.relief(nl, nr, [(zone["box"], ink, True)])
            yield normal, nl, nr, data, area, None, measurements, spec
        data, mask, alpha = surfaces.diffuse(layout, raw, spec, canvas, mask, prints)
        yield item, layout, raw, data, mask, alpha, [], spec
        if name == AI+"diff":
            normal = items[AI+"nrm"]
            nl, nr = build_meds.original(folder, normal)
            ink, _ = surfaces.medical_layers(base.size, prints)
            small = cv2.resize(ink, (nl.width, nl.height), interpolation=cv2.INTER_AREA)
            regions = [([v//2 for v in box], small[surfaces.region(box, .5)], False)
                       for box in surfaces.LID + surfaces.TUBES]
            data, area, measurements = surfaces.relief(nl, nr, regions)
            yield normal, nl, nr, data, area, None, measurements, spec
        if name in (AI+"diff", CMS+"diff"):
            gloss = items[name[:-4]+"gloss"]
            gl, gr = build_meds.original(folder, gloss)
            transfer = surfaces.plastic if name == AI+"diff" else surfaces.cms
            plate, mask = transfer(gl.preview(gr).convert("RGB"), prints, True, base)
            yield gloss, gl, gr, patch_rgb(gl, gr, plate, mask), mask, None, [], spec

    original = read(phase1 / "manifest.localized.json")["textures"]
    spec = next(s for s in read(ROOT / "localization/specs/phase1_specs.json")["regions"]
                if s["crop_id"] == "analgin_foil_panel")
    for name in ANALGIN:
        item = items[name]
        layout, raw = build_meds.original(phase1, item)
        if name == PILLS+"diff":
            path = phase1 / item["file"]
            digest = next(t["payloadSha256"] for t in original if t["name"] == name)
            data = payload(path, layout, digest)
            mask = Image.open(path.with_suffix(".mask.png")).convert("1")
        else:
            with Image.open(phase1 / "crops_out/analgin_foil_panel.png") as art:
                data, mask = surfaces.analgin(layout, raw, art)
        yield item, layout, raw, data, mask, None, [], spec


def build(folder):
    path = folder / "manifest.localized.json"
    manifest = read(path)
    current = {t["name"]: t for t in manifest["textures"]}
    require(all(n in current for n in DIFFUSE + ANALGIN), "Missing base package")
    changed = {}
    for item, layout, raw, data, mask, alpha, _, _ in render(folder):
        name = item["name"]
        require(name in TARGETS and data != raw, name)
        dest = folder / item["file"]
        digest = sha256(data).hexdigest()
        if name == PILLS+"diff":
            payload(dest, layout, digest)  # Binding-only change.
        else:
            dest.write_bytes(layout.dds(data))
            mask.save(dest.with_suffix(".mask.png"))
            build_meds.preview(layout, data, item["bindings"][0]["property"]).save(
                dest.with_suffix(".rgb.png"))
            if alpha is not None:
                alpha.save(dest.with_suffix(".alpha.mask.png"))
        changed[name] = dict(item, payloadSha256=digest)
    require(changed.keys() == set(TARGETS), "Incomplete repair")
    manifest["textures"] = [changed.get(t["name"], t) for t in manifest["textures"]
                            if t["name"] not in EXTRA] + [changed[n] for n in EXTRA]
    write_json(path, manifest)


if __name__ == "__main__":
    from tools.phase2.qa_phase2 import focused
    folder = output_dir("phase2")
    build(folder)
    focused(folder)
