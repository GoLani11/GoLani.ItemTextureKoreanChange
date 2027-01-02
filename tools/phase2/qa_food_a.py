"""Independent mask, protected art and runtime checks on decoded food chains."""
from hashlib import sha256

import numpy as np
from PIL import Image

from tools.phase1_build import verify
from tools.phase2 import build_food_a, build_food_b
from tools.phase2.food_renderer import bounds
from tools.phase2.qa_meds import sheet
from tools.verification.qa_gate import check_png, payload, read, require


def comparisons(rows, name, views, scale, before, after, diff):
    for i, (x, y, r, b, *rotation) in enumerate(views, 1):
        box = bounds((x, y, r, b), scale)
        if not diff[box[1]:box[3], box[0]:box[2]].any():
            continue
        angle = rotation[0] if rotation else 0
        pair = [im.crop(box).rotate(angle, Image.Resampling.BICUBIC, expand=True)
                for im in (before, after)]
        require(pair[0].width <= 1328, f"QA view too wide: {name}")
        rows.append((f"{name}    /    {i:02}", *pair))


def inspect(folder, entries, *, illustrated=False, sheets=True):
    batch = build_food_b if illustrated else build_food_a
    tag = "food_b" if illustrated else "food_a"
    require(read(folder / f"{tag}_audit.json") == batch.audit(folder), "Food audit drift")
    pages = [[], [], []]
    secondary = []
    results = {}
    index = -1
    for actual, row in zip(entries, batch.render(folder), strict=True):
        item, spec, layout, raw, expected, mask = row
        name = item["name"]
        prop = item["bindings"][0]["property"]
        require(actual == dict(item, payloadSha256=sha256(expected).hexdigest()), f"Metadata drift: {name}")
        if not illustrated:
            require({b["templateId"] for b in actual["bindings"]} == {spec["templateId"]}, "Unsafe food binding")
        path = folder / item["file"]
        data = payload(path, layout, actual["payloadSha256"])
        require(data == expected and data != raw, f"Incorrect food mip chain: {name}")
        check_png(path.with_suffix(".mask.png"), mask)
        levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap",
                        alpha_mask=mask if spec.get("syncAlpha") and prop == "_MainTex" else None)
        base, decoded = (build_food_a.preview(layout, buf, prop) for buf in (raw, data))
        check_png(path.with_suffix(".rgb.png"), decoded)
        diff = np.any(np.asarray(base) != np.asarray(decoded), axis=2)
        protected = ~np.asarray(mask).reshape(layout.height//4, 4, -1, 4).any((1, 3))
        protected = protected.repeat(4, 0).repeat(4, 1)
        require(diff.any() and not (diff & protected).any(), f"Protected pixel drift: {name}")
        scale = 1 if illustrated else layout.width/512
        for rect in spec["protect"]:
            x, y, r, b = bounds(rect, scale)
            require(not diff[y:b, x:r].any(), f"Protected artwork changed: {name} {rect}")
        if spec.get("templateId") == build_food_a.ICE:
            require(prop == "_MainTex" and not diff[576:].any(), "Borrowed lid changed")
        allowed = np.zeros(diff.shape, bool)
        for zone in spec["zones"]:
            if ((prop == "_MainTex" and zone.get("specOnly"))
                    or (prop == "_SpecMap" and "gloss" not in zone)
                    or (prop == "_BumpMap" and "depth" not in zone)):
                continue
            x, y, r, b = bounds(zone["box"], scale)
            allowed[y:b, x:r] = True
            if zone["text"]:
                require(diff[y:b, x:r].any(), f"Missing print: {name} {zone['box']}")
        require(not (np.asarray(mask) & ~allowed).any(), f"Out-of-zone mask: {name}")
        if prop == "_MainTex":
            index += 1
            rows = pages[2 if illustrated and index >= 15 else index//9]
        else:
            rows = secondary
        start = len(rows)
        comparisons(rows, name, spec["views"], scale, base, decoded, diff)
        require(len(rows) > start, f"Missing comparison: {name}")
        results[name] = dict(format=layout.format, payload_bytes=len(data), levels=levels,
                             keep_regions=len(spec["protect"]), protected_pixels=int(protected.sum()),
                             protected_differences=0)
    if illustrated:
        require(index == 16 and len(results) == 28, "Incomplete illustrated replay")
        if sheets:
            sheet(folder / "qa_obdolbos_compare.png", "OBDOLBOS    /    MARKER + PEN", pages.pop())
    else:
        require(index == 26 and len(results) == 40, "Incomplete food replay")
    if not sheets:
        return results
    for number, rows in enumerate(pages, 1):
        sheet(folder / f"qa_{tag}_compare_{number}.png", f"FOOD + DRINK    /    {number:02}", rows)
    sheet(folder / f"qa_{tag}_pbr_compare.png", "FOOD + DRINK    /    SPECULAR + TANGENT NORMAL", secondary)
    return results
