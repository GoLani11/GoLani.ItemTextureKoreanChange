"""Upright atlas readings. Only use images decoded from the two DDS chains."""
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from tools.pbr.normals import vectors
from tools.phase2.sheets import font
from tools.phase2.surfaces import byte_image
from tools.tier2.ammo_pbr import selection
from tools.tier2.ammo_renderer import upright


def pair(images, zone, channel):
    if "angle" in zone:
        crops = [im.crop(zone["box"]).rotate(zone["angle"], Image.Resampling.BICUBIC, expand=True)
                 for im in images]
        if zone.get("mirror"):
            crops = [ImageOps.mirror(im) for im in crops]
    else:
        crops = [upright(im, zone) for im in images]
    if channel == "normal":
        return [byte_image(128+vectors(im)*440) for im in crops]
    if channel == "rgb":
        return [im.convert("RGB") for im in crops]
    planes = [np.float32(im.getchannel("A") if channel == "alpha" else im.convert("L"))
              for im in crops]
    low, high = np.percentile(planes, [.4, 99.6])
    return [byte_image((plane-low)*255/max(1, high-low)) for plane in planes]


def collect(rows, pbr, entry, spec, images):
    prop = entry["bindings"][0]["property"]
    name = entry["name"]
    zones = spec["zones"]
    if prop == "_MainTex":
        channel = "alpha" if spec.get("hidden") else "rgb"
        for n, z in enumerate(zones, 1):
            rows.append((f"{name}   /   {channel.upper()}   {n:02}", *pair(images, z, channel)))
    channel = {"_MainTex": "alpha", "_SpecMap": "spec", "_BumpMap": "normal"}[prop]
    indices = selection(spec, channel)
    if indices:
        # Pick the clearest actual change, not an empty portion of the UV atlas.
        def signal(i):
            a, b = pair(images, zones[i], channel)
            return np.abs(np.float32(a)-np.float32(b)).sum() / (a.width*a.height)**.67
        i = max(indices, key=signal)
        pbr.append((f"{channel.upper()}   /   {name}   /   {i+1:02}", *pair(images, zones[i], channel)))


def sheet(path, title, rows):
    width = 3960
    col = width//3
    for zoom in (4, 3.5, 3, 2.5, 2, 1.5, 1):
        heights = [128]*3
        layout = []
        for name, left, right in rows:
            scale = min(zoom, (col//2-30)/left.width, 430/left.height)
            w, h = round(left.width*scale), round(left.height*scale)
            j = heights.index(min(heights))
            layout.append((col*j, heights[j], name, left, right, w, h))
            heights[j] += h+66
        if max(heights) <= 7480:
            break
    if max(heights) > 7480:
        raise ValueError("Sheet exceeds decoded budget")
    page = Image.new("RGB", (width, max(heights)+20), "#101823")
    draw = ImageDraw.Draw(page)
    draw.text((30, 14), title, font=font(38), fill="#ecf1f7")
    draw.text((width-30, 17), f"{len(rows)} VIEWS    /    FULL RESOLUTION DDS",
              anchor="ra", font=font(26), fill="#a4b8cb")
    for i in range(6):
        draw.text(((2*i+1)*col//4, 76), "ORIGINAL" if i%2 == 0 else "LOCALIZED",
                  anchor="ma", font=font(25), fill="#80d9c6")
    for x, y, name, left, right, w, h in layout:
        draw.rounded_rectangle((x+10, y, x+col-10, y+h+54), radius=8, fill="#202e40")
        draw.text((x+24, y+6), name, font=font(21), fill="#dde6f2")
        for i, image in enumerate((left, right)):
            mode = Image.Resampling.NEAREST if w >= image.width else Image.Resampling.LANCZOS
            page.paste(image.resize((w, h), mode), (x+(2*i+1)*col//4-w//2, y+37))
    page.save(path, compress_level=3)


def save(folder, rows, pbr):
    for i in range(3):
        sheet(folder / f"qa_ammo_compare_{i+1}.png", f"AMMO BOXES    /    {i+1:02}",
              rows[i*len(rows)//3:(i+1)*len(rows)//3])
    sheet(folder / "qa_ammo_pbr.png", "AMMO BOXES    /    MATERIALS    /    MATCHED CONTRAST", pbr)
