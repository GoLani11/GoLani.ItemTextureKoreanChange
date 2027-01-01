"""Diagnostic decal in upright image coordinates, with a matching binary mask."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MALGUN = Path(r"C:\Windows\Fonts\malgunbd.ttf")


# Label rectangles in the upright Phase 0 atlases, right and bottom exclusive.
COLA = [(120, 200, 404, 324), (444, 200, 728, 324)]
SPRATS = [(716, 96, 984, 208), (56, 24, 536, 96), (480, 424, 960, 496)]
LABELS = {
    "item_tarcola_LOD0_diff": COLA,
    "item_ratcola_LOD0_diff": COLA,
    "item_food_sprats_D": SPRATS,
    "item_food_sprats_LOD0_diff": SPRATS,
    "item_food_sprats_LOD1_diff": [(84, 144, 516, 324), (136, 664, 884, 792)],
    "item_analgin_LOD0_diff": [(24, 296, 244, 364), (268, 420, 488, 488)],
    "stimulator_SJ6": [(460, 596, 832, 732)],
}


def marker(image: Image.Image, name: str, font_path: Path = MALGUN) -> tuple[Image.Image, Image.Image]:
    rgb = image.convert("RGB")
    mask = Image.new("1", rgb.size)
    draw = ImageDraw.Draw(rgb)
    for x, y, r, b in LABELS[name]:
        if r > rgb.width or b > rgb.height:
            raise ValueError(f"Label outside {name} atlas")
        box = (x, y, r - 1, b - 1)
        ImageDraw.Draw(mask).rectangle(box, fill=1)
        edge = max(3, (b - y) // 16)
        draw.rectangle(box, fill="#091332", outline="#ff0082", width=edge)
        draw.rectangle((x + edge, y + edge, r - edge - 1, b - edge - 1),
                       outline="#00ffef", width=edge)
        font = ImageFont.truetype(str(font_path), min((r - x) // 6, (b - y) // 2))
        label = "한글 테스트"
        left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
        origin = ((x + r - right - left) // 2, (y + b - bottom - top) // 2)
        draw.text(origin, label, font=font, fill="#ffff30")
    return rgb, mask
