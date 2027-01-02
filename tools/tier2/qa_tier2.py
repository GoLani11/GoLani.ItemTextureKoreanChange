"""Replay both tiers, verify every DDS mip, then commit Tier 2 queue updates."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jsonschema import validate
import numpy as np

from tools.compositing.crop_manager import ROOT
from tools.output import output_dir, write_json
from tools.phase1_build import verify
from tools.phase2 import qa_phase2
from tools.tier2 import ammo_sheets, build_ammo, build_barter_a, build_barter_b, build_info_money, state_db
from tools.tier2.ammo_pbr import selection
from tools.tier2.ammo_renderer import frozen
from tools.verification.qa_gate import check_png, payload, read, require


def inspect(folder, actual, row, rows, materials, *, info=False):
    name = row.entry["name"]
    prop = row.entry["bindings"][0]["property"]
    expected = dict(row.entry, payloadSha256=sha256(row.data).hexdigest())
    require(actual == expected, f"Binding or payload drift: {name}")
    path = folder / actual["file"]
    data = payload(path, row.layout, actual["payloadSha256"])
    require(data == row.data and data != row.raw, f"Incorrect mip chain: {name}")
    check_png(path.with_suffix(".mask.png"), row.mask)
    check_png(path.with_suffix(".rgb.png"), build_ammo.preview(row.layout, data, prop))
    if row.alpha is not None:
        check_png(path.with_suffix(".alpha.mask.png"), row.alpha)
    levels = verify(row.layout, row.raw, data, row.mask, normal=prop == "_BumpMap", alpha_mask=row.alpha,
                    single_level=(info and row.layout.mip_count == 1) or name in {"Item_barter_info_diskette_" + suffix for suffix in "DGN"})
    if info:
        for level, keep in build_info_money.protected_blocks(row):
            old, new = (np.frombuffer(buf[level.span], np.uint8).reshape(len(keep), -1)
                        for buf in (row.raw, data))
            require(np.array_equal(old[keep], new[keep]), f"Protected mip drift: {name}")
    images = [row.layout.preview(buf) for buf in (row.raw, data)]
    diff = np.asarray(images[0]) != np.asarray(images[1])
    spec = row.spec
    allowed = np.zeros(diff.shape[:2], bool)
    channel = build_ammo.PROPERTIES.get(prop, "alpha")
    indices = selection(spec, channel)
    if prop == "_MainTex":
        if spec.get("hidden"):
            require(np.array_equal(np.frombuffer(row.raw, "<u8")[1::2], np.frombuffer(data, "<u8")[1::2]),
                    "RGB drift on alpha-only wrapper")
        else:
            for z in spec["zones"]:
                x, y, r, b = z["box"]
                require(diff[y:b, x:r, :3].any(), f"Missing text: {name} {z}")
                allowed[y:b, x:r] = True
    channel_area = np.zeros_like(allowed)
    for i in indices:
        x, y, r, b = spec["zones"][i]["box"]
        channel_area[y:b, x:r] = True
        plane = diff[y:b, x:r, 3] if channel == "alpha" else diff[y:b, x:r]
        require(plane.any(), f"Missing {channel} change: {name} {i}")
    if row.alpha is not None:
        require(not np.asarray(row.alpha)[~channel_area].any(), f"Alpha outside labels: {name}")
        if prop == "_SpecMap":
            for i in selection(spec, "specAlpha"):
                x, y, r, b = spec["zones"][i]["box"]
                require(diff[y:b, x:r, 3].any(), f"Missing gloss alpha: {name} {i}")
            materials.append((f"SPEC ALPHA   /   {name}",
                              *ammo_sheets.pair(images, spec["zones"][indices[0]], "alpha")))
    allowed |= channel_area
    mask = np.asarray(row.mask, bool)
    require(not mask[~allowed].any(), f"Mask exceeds labels: {name}")
    locked = ~mask.reshape(row.layout.height//4, 4, -1, 4).any((1, 3))
    protected = locked.repeat(4, 0).repeat(4, 1) | frozen(row.mask.size, spec)
    differences = int(diff[protected].any(axis=1).sum())
    require(differences == 0, f"Protected pixel drift: {name}")
    ammo_sheets.collect(rows, materials, dict(actual, name=path.stem), spec, images)
    return dict(format=row.layout.format, levels=levels, payload_bytes=len(data),
                keep_regions=len(spec["protect"]), protected_pixels=int(protected.sum()),
                protected_differences=differences, syncAlpha=row.alpha is not None,
                property=prop, measurements=row.metrics)


def ammo(folder, entries):
    audit, inv, specs = build_ammo.inputs(folder)
    results, rows, materials = {}, [], []
    states = {"texture": {}, "item": {}}
    for key, a in audit["diffuse"].items():
        tex = inv["textures"][key]
        # Verify all original hashes, including the maps deliberately left out.
        for k in [key, *tex["secondaryMaps"]]:
            t = inv["textures"][k]
            build_ammo.source(folder, t)
            if set(t["sharedByTemplates"]) <= audit["templates"].keys():
                states["texture"][k] = "no_text"
        status = "no_text" if "no_text" in specs[a["name"]] else "qa_passed"
        for item in a["templates"]:
            states["item"][item] = status
    for e, row in zip(entries, build_ammo.render(folder), strict=True):
        results[e["name"]] = inspect(folder, e, row, rows, materials)
        states["texture"][row.key] = "qa_passed"
    counts = Counter(t["property"] for t in results.values())
    ids = {b["templateId"] for t in entries for b in t["bindings"]}
    require(ids == {k for k, v in states["item"].items() if v == "qa_passed"}, "Template coverage")
    summary = dict(templates=len(states["item"]), localized_templates=len(ids),
                   no_text_templates=len(states["item"])-len(ids), diffuse=counts["_MainTex"],
                   no_text=45-counts["_MainTex"], alpha=sum(t["syncAlpha"] for t in results.values()),
                   spec=counts["_SpecMap"], normal=counts["_BumpMap"], zones=len(rows),
                   dds=len(entries), bindings=sum(len(t["bindings"]) for t in entries))
    require(len(results) == len(entries) and len(materials) ==
            summary["normal"]+summary["alpha"]+summary["spec"], "Incomplete material previews")
    return summary, results, states, rows, materials


def barter(folder, entries, sheets, builder=build_barter_a):
    second = builder is build_barter_b
    audit, inv, specs = builder.inputs(folder)
    sources = builder.objects(audit, inv)
    require(len(sources) == (728 if second else 218), "Incomplete barter source set")
    states = {"texture": {}, "item": {}}
    results, rows, materials = {}, [], []
    for key, tex in build_barter_a.objects(audit, inv).items():
        if key in sources:
            build_ammo.source(folder, tex)
        else:
            require(second and tex["format"] in {"RGB24", "RGBA32"}, "Unexpected non-BC asset")
        if tex["sharing"] != "cross_product_shared":
            states["texture"][key] = "no_text"
    by_category = {}
    for category, group in audit.items():
        localized, owners, names = set(), set(), set()
        for key, a in group["diffuse"].items():
            if "no_text" in specs[a["name"]]:
                states["texture"][key] = "no_text"
            else:
                localized.add(key)
                names.add(a["name"])
                owners.update(a["templates"])
        for item in group["templates"]:
            states["item"][item] = "qa_passed" if item in owners else "no_text"
        by_category[category] = dict(diffuse=len(localized), localized_templates=len(owners),
                                     no_text=len(group["diffuse"])-len(localized),
                                     no_text_templates=len(group["templates"])-len(owners))
        if second:
            by_category[category].update(unique_localized=len(names),
                                         unique_no_text=group["summary"]["uniqueDiffuse"]-len(names),
                                         reused=int("lighters_d" in names))
    for e, row in zip(entries, builder.render(folder), strict=True):
        results[Path(e["file"]).stem] = inspect(folder, e, row, rows, materials)
        states["texture"][row.key] = "qa_passed"
    ids = {b["templateId"] for e in entries for b in e["bindings"]}
    aliases = ids - states["item"].keys()
    for key in aliases:
        item = inv["templates"][key]
        require(second and item["category"] == "info_money" and
                set(item["packaging"]) <= states["texture"].keys(), f"Unexpected alias: {key}")
        states["item"][key] = "qa_passed"
    require(ids == {k for k, v in states["item"].items() if v == "qa_passed"}, "Barter owners")
    counts = Counter(r["property"] for r in results.values())
    alpha = Counter(r["property"] for r in results.values() if r["syncAlpha"])
    summary = dict(categories=by_category, sources=len(sources), templates=len(states["item"]),
                   localized_templates=len(ids), no_text_templates=len(states["item"])-len(ids),
                   diffuse=counts["_MainTex"], no_text=sum(g["no_text"] for g in by_category.values()),
                   spec=counts["_SpecMap"], normal=counts["_BumpMap"], alpha=alpha["_MainTex"],
                   spec_alpha=alpha["_SpecMap"], zones=len(rows), dds=len(entries),
                   bindings=sum(len(e["bindings"]) for e in entries))
    require(len(materials) == summary["spec"]+summary["normal"]+sum(alpha.values()), "PBR previews")
    if second:
        summary["additional_info_templates"] = len(aliases)
        summary["material_views"] = len(materials)
        if sheets:
            for kind, views, pages in (("compare", rows, 4), ("pbr", materials, 2)):
                for n in range(1, pages+1):
                    suffix = "" if kind == "pbr" and n == 1 else f"_{n}"
                    ammo_sheets.sheet(folder / f"qa_barter_b_{kind}{suffix}.png",
                                      f"BARTER B    /    {kind.upper()}    /    {n:02}",
                                      views[(n-1)*len(views)//pages:n*len(views)//pages])
    elif sheets:
        for i in range(4):
            ammo_sheets.sheet(folder / f"qa_barter_a_compare_{i+1}.png", f"BARTER A    /    {i+1:02}",
                              rows[i*len(rows)//4:(i+1)*len(rows)//4])
        ammo_sheets.sheet(folder / "qa_barter_a_pbr.png", "BARTER A    /    MATERIALS", materials)
    return summary, results, states


def info_category(name):
    name = name.lower()
    if "keycard" in name or name.startswith("key_card"):
        return "keycards"
    if name in {"money_d", "item_money_d", "item_barter_valuable_gp_d", "item_barter_valuable_tarcoin_d"}:
        return "currency"
    if "recorder_tape" in name:
        return "cassettes"
    if "poster" in name or "flyers" in name:
        return "posters"
    return "documents"


def info_sheets(folder, kind, views):
    # Fit pages at up to 2x, keeping tall note comparisons together.
    start, page = 0, 0
    while start < len(views):
        heights = [128]*3
        end = start
        for _, left, _ in views[start:]:
            scale = min(2, 630/left.width, 430/left.height)
            col = heights.index(min(heights))
            heights[col] += round(left.height*scale) + 66
            if heights[col] > 7480:
                break
            end += 1
        page += 1
        suffix = "" if kind == "pbr" and page == 1 else f"_{page}"
        ammo_sheets.sheet(folder / f"qa_info_money_{kind}{suffix}.png",
                          f"INFO + MONEY    /    {kind.upper()}    /    {page:02}", views[start:end])
        start = end


def info_money(folder, entries, sheets):
    audit, inv, specs = build_info_money.inputs(folder)
    prior = read(build_barter_b.SPEC)["textures"]
    sources = build_barter_a.objects({"info": audit}, inv)
    for tex in sources.values():
        build_ammo.source(folder, tex)
    results, rows, materials = {}, [], []
    previous = {build_info_money.key(e) for e in read(folder / "manifest.barter_b.json")["textures"]}
    states = {"texture": {k: "qa_passed" if k in previous else "no_text" for k in sources}, "item": {}}
    for e, row in zip(entries, build_info_money.render(folder), strict=True):
        result = inspect(folder, e, row, rows, materials, info=True)
        results[Path(e["file"]).stem] = result
        states["texture"][row.key] = "qa_passed"
    categories = {}
    ids = set()
    for category in sorted({info_category(n) for n in specs}):
        names = {n for n in specs if info_category(n) == category}
        localized = {n for n in names if "zones" in specs[n]}
        reused = {n for n in names if "reuse" in specs[n]}
        covered = {n for n in reused if "zones" in prior[n]}
        owners, all_owners = set(), set()
        for k, a in audit["diffuse"].items():
            name = a["name"]
            if name not in names:
                continue
            all_owners.update(a["templates"])
            passed = name in localized | covered
            require(passed == (states["texture"][k] == "qa_passed"), f"Coverage mismatch: {name}")
            if passed:
                owners.update(a["templates"])
        ids.update(owners)
        categories[category] = dict(unique=len(names), new=len(localized), reused=len(reused),
                                    reused_localized=len(covered), localized=len(localized | covered),
                                    no_text=len(names-localized-covered), templates=len(all_owners),
                                    localized_templates=len(owners))
    states["item"] = {k: "qa_passed" if k in ids else "no_text" for k in audit["templates"]}
    bound = {b["templateId"] for e in entries for b in e["bindings"]}
    require(ids == bound | {b["templateId"] for e in read(folder / "manifest.barter_b.json")["textures"]
                             for b in e["bindings"] if b["templateId"] in audit["templates"]},
            "Info/money template mismatch")
    counts = Counter(r["property"] for r in results.values())
    alpha = Counter(r["property"] for r in results.values() if r["syncAlpha"])
    summary = dict(categories=categories, templates=len(states["item"]), localized_templates=len(ids),
                   new_templates=len(bound), no_text_templates=len(states["item"])-len(ids),
                   unique_localized=sum(c["localized"] for c in categories.values()),
                   no_text=sum(c["no_text"] for c in categories.values()),
                   diffuse=counts["_MainTex"], spec=counts["_SpecMap"], normal=counts["_BumpMap"],
                   alpha=alpha["_MainTex"], spec_alpha=alpha["_SpecMap"], zones=len(rows),
                   dds=len(entries), bindings=sum(len(e["bindings"]) for e in entries),
                   material_views=len(materials), sources=len(sources))
    require(len(materials) == summary["spec"]+summary["normal"]+sum(alpha.values()), "Info PBR previews")
    if sheets:
        info_sheets(folder, "compare", rows)
        info_sheets(folder, "pbr", materials)
    return summary, results, states


def complete_queue(folder, *groups):
    inv = read(folder / "tier2_inventory.json")
    states = {"item": {}, "texture": {}}
    for group in groups:
        for kind, updates in group.items():
            for k, status in updates.items():
                require(states[kind].setdefault(k, status) == status, f"Conflicting status: {k}")
    # Cross-product surfaces and tint masks are excluded from the print pipeline.
    # Only close known non-diffuse exclusions, never an unclassified main texture.
    exclusions = Counter()
    for k, tex in inv["textures"].items():
        if k not in states["texture"]:
            tint = tex["properties"] == ["_TintMask"]
            require(tint or (tex["sharing"] == "cross_product_shared" and
                    "_MainTex" not in tex["properties"]), f"Unreviewed texture: {k}")
            exclusions["tint" if tint else "cross_product"] += 1
            states["texture"][k] = "no_text"
    require(states["item"].keys() == inv["templates"].keys(), "Incomplete Tier 2 queue")
    return states, dict(exclusions=exclusions, **{k: Counter(v.values()) for k, v in states.items()})



def record(folder, states):
    audit = read(folder / "barter_triage.json")
    info = read(folder / "info_money_audit.json")
    inventory = read(folder / "tier2_inventory.json")
    with closing(state_db.connect(folder / "tier2_state.sqlite")) as db, db:
        for kind, updates in states.items():
            table = state_db.TABLES[kind]
            current = dict(db.execute(f"SELECT id,status FROM {table}"))
            for key, target in updates.items():
                status = current[key]
                if status != target:
                    if status == "discovered":
                        state_db.transition(db, kind, key, "extracted")
                        status = "extracted"
                    if status == "extracted" and target == "qa_passed":
                        state_db.transition(db, kind, key, "ready_track_b")
                    state_db.transition(db, kind, key, target)
                if kind == "item":
                    for group in (*audit["categories"].values(), info):
                        items = group["templates"]
                        if key in items:
                            items[key]["status"] = target
                inventory["templates" if kind == "item" else "textures"][key]["status"] = target
    write_json(folder / "tier2_inventory.json", inventory)
    write_json(folder / "barter_triage.json", audit)
    write_json(folder / "info_money_audit.json", info)


def check(folder, *, sheets=True):
    first = folder.parent / "phase2"
    manifest = read(folder / "manifest.localized.json")
    validate(manifest, read(ROOT / "schemas/runtime.schema.json"))
    previous = read(first / "manifest.localized.json")
    entries = manifest["textures"]
    require(len(previous["textures"]) == 140 and dict(manifest, textures=entries[:140]) == previous,
            "Tier 1 manifest drift")
    files = {e["file"] for e in entries}
    require(len(files) == len(entries) and files == {p.relative_to(folder).as_posix()
            for p in (folder / "localized").rglob("*.dds")}, "Unexpected DDS set")
    for e in entries[:140]:
        require((first / e["file"]).read_bytes() == (folder / e["file"]).read_bytes(),
                f"Tier 1 file drift: {e['name']}")
    require(entries[140:208] == read(folder / "manifest.ammo.json")["textures"] and
            entries[208:298] == read(folder / "manifest.barter_a.json")["textures"] and
            entries[298:572] == read(folder / "manifest.barter_b.json")["textures"] and
            entries[572:] == read(folder / "manifest.info_money.json")["textures"], "Tier 2 merge drift")
    info_summary, info, info_states = info_money(folder, entries[572:], sheets)
    print("Info/money", info_summary, flush=True)
    new_summary, new, states = barter(folder, entries[298:572], sheets, build_barter_b)
    print("Barter B", new_summary, flush=True)
    barter_summary, extra, prior = barter(folder, entries[208:298], sheets)
    for kind, updates in prior.items():
        require(all(states[kind].get(k, v) == v for k, v in updates.items()), "Barter queue conflict")
        states[kind].update(updates)
    print("Barter", barter_summary, flush=True)
    summary, added, ammo_states, _, _ = ammo(folder, entries[140:208])
    print("Ammo", summary, flush=True)
    states, queue = complete_queue(folder, states, ammo_states, info_states)
    report = qa_phase2.check(first, sheets=False)
    textures = {**report["textures"], **added, **extra, **new, **info}
    levels = [level for t in textures.values() for level in t["levels"]]
    require(len(textures) == len(entries) and len(levels) == sum(t["mipCount"] for t in entries),
            "Missing DDS or mip results")
    totals = dict(textures=len(entries), mips=len(levels), bindings=sum(len(e["bindings"]) for e in entries),
                  items=len({b["templateId"] for e in entries for b in e["bindings"]}),
                  payload_bytes=sum((folder / e["file"]).stat().st_size-128 for e in entries))
    for field in ("untouched_verified", "alpha_verified", "changed"):
        totals[field] = sum(level[field] for level in levels)
    for field in ("protected_pixels", "protected_differences", "keep_regions"):
        totals[field] = sum(t.get(field, 0) for t in textures.values())
    require(totals["protected_differences"] == 0, "Protected pixel differences")
    return dict(status="pass", totals=totals, ammo=summary, barter_a=barter_summary,
                barter_b=new_summary, info_money=info_summary, queue=queue, textures=textures), states


def gate(folder):
    path = folder / "qa_report.json"
    try:
        report, states = check(folder)
        record(folder, states)
    except Exception as exc:
        write_json(path, dict(status="fail", error=str(exc)))
        raise
    write_json(path, report)
    print("PASS", report["totals"])
    return report


if __name__ == "__main__":
    gate(output_dir("tier2"))
