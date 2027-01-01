"""Contact sheets for RGB previews and orientation-corrected label readings."""
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size):
    try:
        return ImageFont.truetype("arial.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


def sheet(path: Path, title: str, tiles: list, labels=False):
    cols, width = (4, 518) if labels else (5, 300)
    if labels:
        tiles.sort(key=lambda t: t[0].height > t[0].width)
    rows = [tiles[n:n + cols] for n in range(0, len(tiles), cols)]
    heights = [max(min(im.height, 500) for im, *_ in row) if labels else 256 for row in rows]
    page = Image.new("RGB", (width * cols + 16, 80 + sum(ceil(h) + 82 for h in heights)), "#101722")
    draw = ImageDraw.Draw(page)
    draw.text((22, 18), title, font=font(26), fill="#f1f5fa")
    draw.text((page.width - 24, 24), f"{len(tiles)} TEXTURES", anchor="ra",
              font=font(16), fill="#72dacf")
    y = 66
    for row, h in zip(rows, heights):
        for j, (im, short, name, size) in enumerate(row):
            x = 12 + j * width
            draw.rounded_rectangle((x, y, x + width - 10, y + h + 70), 8, "#212c3c")
            im.thumbnail((width - 24 if labels else 256, h), Image.Resampling.LANCZOS)
            page.paste(im, (x + (width - 10 - im.width)//2, y + 9 + (h - im.height)//2))
            draw.text((x + 10, y + h + 17), short, font=font(17), fill="white")
            draw.text((x + width - 20, y + h + 19), size, font=font(14),
                      anchor="ra", fill="#72dacf")
            face = font(14)
            while face.getlength(name) > width - 30 and face.size > 8:
                face = font(face.size - 1)
            draw.text((x + 10, y + h + 43), name, font=face, fill="#c4d1e2")
        y += h + 82
    page.save(path)


def contacts(out, groups):
    paths = []
    for group, entries in groups.items():
        entries.sort(key=lambda t: (t[1].lower(), t[2]))
        limit = 24 if group == "food_drinks" else len(entries)
        for start in range(0, len(entries), limit):
            index = f"_{1 + start//limit}" if group == "food_drinks" else ""
            path = f"sheets/{group}_sheet{index}.png"
            sheet(out / path, group.replace("_", " ").title() + index.replace("_", "  /  "),
                  entries[start:start + limit], group == "stims_labels")
            paths.append(path)
    return paths
