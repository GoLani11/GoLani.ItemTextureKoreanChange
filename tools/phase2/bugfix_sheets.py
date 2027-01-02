"""Native DDS comparisons. Unbound channels are explicitly labelled as references."""
from PIL import Image, ImageDraw

from tools.extraction import Layout
from tools.pbr.normals import tangent
from tools.phase2.sheets import font
from tools.phase2.surfaces import AI, CMS, GAL, GLASS, LOOT, PILLS
from tools.verification.qa_gate import read, payload


def comparisons(folder, manifest):
    inv = read(folder / "tier1_inventory.json")
    localized = {e["name"]: e for e in manifest["textures"]}
    for kind in ("alpha", "pbr"):
        rows = []
        def add(label, name, rect, angle=0, alpha=False, gain=1, offset=0):
            tex, = [t for t in inv["textures"].values() if t["name"] == name]
            layout = Layout.from_texture(tex)
            original = folder.parent / "phase1" if name.startswith(PILLS) else folder
            path = original / "originals" / (name+".dds")
            if name == PILLS+"nrm":
                with Image.open(folder / "bugfix_inspect" / ("nrm_"+name+".png")) as im:
                    pair = [im.convert("RGB")]*2
                label += "   /   inspection PNG, unchanged"
            else:
                raw = payload(path, layout, tex["sha256"])
                if name in localized:
                    item = localized[name]
                    data = payload(folder / item["file"], layout, item["payloadSha256"])
                else:
                    data = raw
                    label += "   /   unchanged source"
                pair = [layout.preview(buf) for buf in (raw, data)]
                if name.endswith(("nrm", "_N")):
                    pair = [tangent(im) for im in pair]
            if alpha:
                if layout.format == "DXT1":
                    label += "   /   BC1, no specular alpha"
                pair = [im.getchannel("A") for im in pair]
            if gain != 1:
                label += f"   /   display x{gain}"
            images = []
            for im in pair:
                view = im.crop(rect).rotate(angle, expand=True).convert("RGB")
                images.append(view.point(lambda v: (v-offset)*gain))
            rows.append((label, images))

        if kind == "alpha":
            for channel in (False, True):
                suffix = "specular alpha" if channel else "diffuse"
                add("AI-2 lid   /   "+suffix, AI+"diff", (12, 708, 396, 888), 180,
                    channel, 10 if channel else 1, 9 if channel else 0)
                add("AI-2 inserts   /   "+suffix, AI+"diff", (602, 144, 904, 758), -90,
                    channel, 5 if channel else 1)
                add("Vodka shoulder   /   "+suffix, GLASS+"diff", (104, 108, 356, 268), 0, channel)
                add("Vodka loot   /   "+suffix, LOOT+"D", (384, 332, 512, 512), 0, channel)
                add("Army Crackers   /   "+suffix, GAL+"diff", (0, 0, 1024, 1024), 0, channel)
                add("CMS   /   "+suffix, CMS+"diff", (308, 1680, 732, 1936), 0, channel)
                add("Analgin   /   "+suffix, PILLS+"diff", (0, 272, 512, 512), 0, channel)
        else:
            for suffix in ("nrm", "gloss"):
                add("AI-2 lid   /   "+suffix, AI+suffix, (6, 354, 198, 444), 180)
                add("AI-2 inserts   /   "+suffix, AI+suffix, (301, 72, 452, 379), -90)
                if suffix == "nrm":
                    add("Vodka shoulder   /   nrm", GLASS+suffix, (104, 108, 356, 268))
                    add("Vodka loot   /   nrm", LOOT+"N", (384, 332, 512, 512))
                else:
                    add("Vodka loot   /   gloss", LOOT+"G", (384, 332, 512, 512))
                w = 1024 if suffix == "nrm" else 512
                add("Army Crackers   /   "+suffix, GAL+suffix, (0, w//3, w, w*3//4))
                add("CMS   /   "+suffix, CMS+suffix, (308, 1680, 732, 1936),
                    gain=3 if suffix == "gloss" else 1)
                add("Analgin   /   "+suffix, PILLS+suffix, (0, 272, 512, 512),
                    gain=4 if suffix == "gloss" else 1, offset=124 if suffix == "gloss" else 0)
        sheet(folder / f"qa_bugfix_{kind}.png", kind, rows)


def sheet(path, kind, rows):
    width = 1080
    def zoom(im):
        return min(5, (width-32)//im.width, max(1, 580//im.height))
    height = 98 + sum(90+pair[0].height*zoom(pair[0]) for _, pair in rows)
    page = Image.new("RGB", (2*width, height), "#101722")
    draw = ImageDraw.Draw(page)
    title = "Diffuse and specular alpha" if kind == "alpha" else "Tangent normals and gloss"
    draw.text((32, 18), "LIVE REPAIRS    /    "+title, font=font(42), fill="#f4f7fa")
    top = 88
    for label, pair in rows:
        factor = zoom(pair[0])
        draw.text((32, top), label, font=font(26), fill="#f4f7fa")
        for j, im in enumerate(pair):
            cx = width*j+width//2
            draw.text((cx, top+35), ("ORIGINAL", "DECODED DDS  /  REFERENCE")[j],
                      font=font(20), anchor="ma", fill="#72dacf")
            scaled = im.resize((im.width*factor, im.height*factor), Image.Resampling.NEAREST)
            page.paste(scaled, (cx-scaled.width//2, top+62))
        top += scaled.height+90
    page.save(path, compress_level=3)
