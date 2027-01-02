"""Replay medical edits and compare native upright panels from decoded DDS files."""
from hashlib import sha256

import numpy as np
from PIL import Image, ImageDraw

from tools.phase1_build import verify
from tools.phase2 import build_meds
from tools.phase2.med_renderer import panel
from tools.phase2.sheets import font
from tools.verification.qa_gate import check_png, payload, read, require


def inspect(folder, entries, *, sheets=True):
    require(read(folder / "meds_audit.json") == build_meds.audit(folder), "Medical audit drift")
    results = {}
    diffuse, secondary = [], []
    for actual, row in zip(entries, build_meds.render(folder), strict=True):
        item, spec, layout, raw, expected, mask, scale = row
        name = item["name"]
        prop = item["bindings"][0]["property"]
        require(actual == dict(item, payloadSha256=sha256(expected).hexdigest()), f"Metadata drift: {name}")
        path = folder / item["file"]
        data = payload(path, layout, actual["payloadSha256"])
        require(data == expected and raw != data, f"Incorrect medical mip chain: {name}")
        check_png(path.with_suffix(".mask.png"), mask)
        levels = verify(layout, raw, data, mask, normal=prop == "_BumpMap",
                        alpha_mask=mask if spec.get("syncAlpha") and prop == "_MainTex" else None)
        base, decoded = (build_meds.preview(layout, buf, prop) for buf in (raw, data))
        check_png(path.with_suffix(".rgb.png"), decoded)
        diff = np.any(np.asarray(base) != np.asarray(decoded), axis=2)
        protected = ~np.asarray(mask).reshape(layout.height//4, 4, -1, 4).any((1, 3))
        protected = protected.repeat(4, 0).repeat(4, 1)
        require(diff.any() and not (diff & protected).any(), f"Protected pixel drift: {name}")
        count = 0
        for index, p in enumerate(spec["panels"], 1):
            left, right = (panel(im, p, scale) for im in (base, decoded))
            if ((prop != "_MainTex" and p.get("skipPbr"))
                    or (prop != "_BumpMap" and p.get("normalOnly"))):
                require(left.tobytes() == right.tobytes(), f"Text-free panel changed: {name}")
                continue
            for rect in p["protect"]:
                box = tuple(round(c*scale) for c in rect)
                require(left.crop(box).tobytes() == right.crop(box).tobytes(),
                        f"Damaged protected region: {name} {box}")
                count += 1
            require(left.tobytes() != right.tobytes(), f"Missing print: {name} {index}")
            for _, x, y, r, b, *_ in p["print"]:
                box = tuple(round(c*scale) for c in (x, y, r, b))
                require(left.crop(box).tobytes() != right.crop(box).tobytes(), f"Missing line: {name} {box}")
            target = diffuse if prop == "_MainTex" else secondary
            target.append((f"{name}   /   {index:02}", left, right))
        results[name] = dict(format=layout.format, payload_bytes=len(data), levels=levels,
                             keep_regions=count, protected_pixels=int(protected.sum()), protected_differences=0)
    if not sheets:
        return results
    split = next(i for i, (tag, *_) in enumerate(diffuse) if tag.startswith("item_grizzly_"))
    for number, rows in enumerate((diffuse[:split], diffuse[split:]), 1):
        sheet(folder / f"qa_meds_compare_{number}.png", f"MEDICAL    /    {number:02}", rows)
    sheet(folder / "qa_meds_pbr_compare.png", "MEDICAL    /    SPECULAR + TANGENT NORMAL", secondary)
    return results


def sheet(path, title, rows):
    # Two balanced columns. Keep the large splint at native resolution.
    columns = [[], []]
    heights = [0, 0]
    width = 2752
    for tag, left, right in rows:
        zoom = min(5, (width-96)//(2*left.width), max(2, 1152//left.height))
        col = heights.index(min(heights))
        columns[col].append((tag, left, right, zoom))
        heights[col] += left.height*zoom+108
    page = Image.new("RGB", (width*2, max(heights)+126), "#101722")
    draw = ImageDraw.Draw(page)
    draw.text((38, 26), title, font=font(52), fill="#f3f7fa")
    for col, entries in enumerate(columns):
        x, y = col*width, 115
        for tag, before, after, zoom in entries:
            height = before.height*zoom+108
            draw.rounded_rectangle((x+14, y, x+width-14, y+height-16), 15, "#212c3c")
            draw.text((x+36, y+14), f"{tag}    /    {zoom}x", font=font(30), fill="white")
            for side, (label, im) in enumerate((("ORIGINAL", before), ("DECODED DDS", after))):
                cx = x+width*(2*side+1)//4
                draw.text((cx, y+49), label, font=font(23), anchor="ma", fill="#72dacf")
                scaled = im.resize((im.width*zoom, im.height*zoom), Image.Resampling.NEAREST)
                page.paste(scaled, (cx-scaled.width//2, y+80))
            y += height
    page.save(path, compress_level=2)

