"""Remove old print and lay down supersampled ink in upright panel coordinates."""
import json
from functools import lru_cache
from pathlib import Path
from zlib import crc32

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from tools.compositing.crop_manager import upright

SS = 4
FAMILIES = {
    "serif": ["NanumMyeongjoExtraBold.ttf", "NotoSerifKR-VF.ttf", "batang.ttc"],
    "bold": ["NotoSansKR-Bold.ttf", "KoPubDotumBold.ttf", "malgunbd.ttf"],
    "body": ["NotoSansKR-Medium.ttf", "KoPubDotumMedium.ttf", "malgun.ttf"],
}


def font_paths(audit: Path):
    faces = json.loads(audit.read_bytes())["fonts"]
    files = {Path(f["path"]).name.lower(): f["path"] for f in faces if not f["index"]}
    chosen = {}
    for style, names in FAMILIES.items():
        for name in names:
            if name.lower() in files and Path(files[name.lower()]).is_file():
                chosen[style] = files[name.lower()]
                break
        else:
            raise ValueError(f"No audited {style} face. Run python -m tools.audit_fonts")
    return chosen


@lru_cache(maxsize=128)
def font(path, px):
    return ImageFont.truetype(path, px * SS)


def recycle_badge(original, region, fonts):
    """Remove purple print on the original tail and set both lines at 4x."""
    box = region["edit_boxes"][2]
    panel = original.crop(box)
    rgb = np.asarray(panel)
    r, g, b = rgb.astype(np.int16).transpose(2, 0, 1)
    marks = (b-g > 12) & (r-g > 8)
    ink = tuple(np.median(rgb[marks & (b-g > 65)], axis=0).astype(int))
    mask = cv2.dilate(marks.astype(np.uint8), np.ones((5, 5), np.uint8))
    plate = Image.fromarray(cv2.inpaint(rgb, mask, 4, cv2.INPAINT_NS))
    alpha = Image.new("L", (panel.width*SS, panel.height*SS))
    draw = ImageDraw.Draw(alpha)
    face = font(fonts["bold"], 20)
    first, second = region["target_text"][2].split(" ", 1)
    for text, y in ((first, 13), (second, 34)):
        l, t, r, b = draw.textbbox((0, 0), text, font=face)
        draw.text(((alpha.width-l-r)//2, y*SS-(t+b)//2), text, fill=255, font=face)
    plate.paste(ink, mask=alpha.resize(panel.size, Image.Resampling.LANCZOS))
    return plate


def wrap(text, face, width):
    lines = []
    for word in text.split():
        if lines and face.getlength(lines[-1] + " " + word) <= width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    # Avoid a single short word orphaned at the end of a paragraph.
    if len(lines) > 1:
        while " " in lines[-2]:
            head, tail = lines[-2].rsplit(" ", 1)
            joined = tail + " " + lines[-1]
            if face.getlength(joined) > min(width, face.getlength(lines[-2])):
                break
            lines[-2:] = [head, joined]
    return "\n".join(lines)


def clean_plate(rgb, editable, panel, rng):
    # Separate print by pigment, then expand over antialiasing and BC fringes.
    f = rgb.astype(np.float32)
    gray = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
    if panel == "tarcola_nutrition":
        ink = (f[:, :, 0]-f[:, :, 1] < 42) | (f[:, :, 1] > 119)
        grain, radius = 2.6, 1
    elif panel == "alyonka_back_info":
        ink = (f[:, :, 1] < 188) | (f[:, :, 0] < 205)
        grain, radius = 3.2, 2
    elif panel == "sj6_label":
        ink = gray < 195
        grain, radius = 1.4, 1
    else:
        ink = (gray < 93) | (f[:, :, 0]-f[:, :, 2] > 24)
        grain, radius = 5.2, 1
    marks = cv2.dilate((editable & ink).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=radius)
    # Extend the underlying stock from its unprinted neighbours. Work in RGB.
    repaired = cv2.inpaint(rgb, marks, 4, cv2.INPAINT_NS).astype(np.float32)
    smooth = cv2.GaussianBlur(repaired, (0, 0), 2.1)
    noise = rng.normal(size=gray.shape).astype(np.float32)
    fiber = noise + 0.7 * cv2.GaussianBlur(noise, (3, 5), 0.5, sigmaY=1.2)
    filled = 0.35 * repaired + 0.65 * smooth + (fiber * grain)[:, :, None]
    plate = np.where(marks[:, :, None] != 0, filled, f)
    return plate, ink & editable


class Press:
    def __init__(self, panel, rgb, editable, fonts, copy):
        self.copy, self.fonts = copy, fonts
        self.size = (rgb.shape[1], rgb.shape[0])
        rng = np.random.default_rng(crc32(panel.encode()))
        self.plate, marks = clean_plate(rgb, editable, panel, rng)
        samples = rgb[marks]
        if not samples.size:
            raise ValueError(f"No source ink found on {panel}")
        level = 90 if panel == "tarcola_nutrition" else 6
        self.ink = tuple(np.percentile(samples, level, axis=0).astype(int))
        self.layers = {}
        gray = cv2.cvtColor(self.plate, cv2.COLOR_RGB2GRAY)
        high = gray - cv2.GaussianBlur(gray, (0, 0), 1.1)
        roughness = 0.5 if panel == "sj6_label" else 1
        # Local paper fibres and scratches break the ink, with sparse pinholes.
        self.wear = roughness * (np.clip((abs(high)-6)/60, 0, .28)
                                 + rng.beta(.55, 21, gray.shape) + (rng.random(gray.shape) < .003)*.45)
        self.light = high.clip(-20, 20) * .52

    def draw(self, color):
        key = color or self.ink
        if key not in self.layers:
            self.layers[key] = Image.new("L", tuple(v * SS for v in self.size))
        return ImageDraw.Draw(self.layers[key])

    def rule(self, box, width=1, color=None):
        self.draw(color).rectangle(tuple(round(v*SS) for v in box), outline=255,
                                   width=max(1, round(width*SS)))

    def text(self, index, box, size, style="body", align="center", color=None, multiline=False):
        draw = self.draw(color)
        x, y, r, b = [v * SS for v in box]
        for px in range(size, 3, -1):
            face = font(self.fonts[style], px)
            text = self.copy[index]
            if multiline:
                text = wrap(text, face, r-x)
            options = dict(font=face, spacing=SS, align=align)
            l, t, right, bottom = draw.multiline_textbbox((0, 0), text, **options)
            w, h = right-l, bottom-t
            if w <= r-x and h <= b-y:
                dx = {"left": 0, "center": (r-x-w)//2, "right": r-x-w}[align]
                draw.multiline_text((x+dx-l, y+(b-y-h)//2-t), text, fill=255, **options)
                return
        raise ValueError(f"Copy {index} does not fit {box}")

    def print(self):
        image = self.plate
        for color, layer in self.layers.items():
            alpha = layer.filter(ImageFilter.GaussianBlur(.21*SS)).resize(self.size, Image.Resampling.LANCZOS)
            a = (np.asarray(alpha) / 255 * (1 - self.wear))[:, :, None]
            image = image*(1-a) + (color + self.light[:, :, None])*a
        return Image.fromarray(np.rint(image.clip(0, 255)).astype(np.uint8))


def nutrition(p):
    p.rule((13, 10, 275, 396), 2)
    p.text(0, (22, 14, 267, 49), 35, "bold", "left")
    p.text(1, (22, 50, 267, 71), 17, align="left")
    for y, height in [(74, 6), (100, 1), (126, 5), (153, 1), (181, 1), (208, 1),
                      (235, 1), (260, 1), (286, 1), (311, 5), (363, 1)]:
        p.rule((22, y, 266, y+height), height)
    p.text(2, (22, 81, 267, 99), 14, "bold", "left")
    p.text(3, (22, 101, 267, 125), 18, "bold", "left")
    p.text(4, (22, 132, 267, 152), 14, align="right")
    for i, y in [(5, 154), (7, 182), (9, 209), (11, 236), (12, 261), (14, 287)]:
        p.text(i, (40 if i == 11 else 22, y, 216, y+23), 17, "bold", "left")
        if i not in (11, 14):
            p.text(i+1, (218, y, 266, y+23), 17, "bold", "right")
    p.text(15, (22, 318, 266, 361), 13, align="left", multiline=True)
    p.text(16, (22, 365, 266, 392), 12, align="left", multiline=True)


def chocolate(p):
    p.text(0, (30, 9, 103, 32), 20, "bold", "left")
    p.text(1, (100, 10, 239, 32), 13, "bold", "right")
    p.rule((30, 35, 239, 36))
    p.text(2, (30, 40, 239, 83), 13, align="left", multiline=True)
    p.rule((30, 88, 239, 89))
    p.text(3, (30, 95, 139, 121), 18, "bold", "left")
    p.text(4, (161, 95, 239, 121), 13, "bold", "right")
    p.rule((30, 124, 151, 198))
    for j in range(4):
        x = 30 + j*30
        if j:
            p.rule((x, 124, x+.5, 198), .5)
        p.text(5+j, (x+1, 130, x+29, 155), 10, "bold", multiline=True)
        p.text(9+j, (x+1, 164, x+29, 192), 10, "bold")
    p.rule((30, 159, 151, 160))
    p.text(13, (30, 206, 137, 227), 12, "bold", "left")
    p.text(14, (147, 206, 239, 227), 12, "bold", "right")
    p.text(15, (30, 228, 137, 250), 10, align="left", multiline=True)


def milk(p, panel):
    light = (109, 80, 53)
    if panel == "milk_front_title":
        p.text(0, (40, 15, 248, 76), 62, "serif")
        p.text(1, (170, 234, 266, 258), 20, "serif", color=light)
    elif panel == "milk_left_seam":
        p.text(0, (0, 30, 62, 81), 54, "serif")
        p.text(1, (34, 239, 134, 263), 20, "serif", color=light)
    elif panel == "milk_side_rotated":
        p.text(0, (51, 6, 111, 55), 54, "serif")
    elif panel == "milk_top_flap":
        p.text(0, (41, 98, 138, 112), 11, "bold")
        p.text(1, (308, 10, 373, 25), 10, "bold", "left")
        p.text(2, (308, 46, 364, 62), 10, "bold", "left")
    elif panel == "milk_back_info":
        p.text(0, (71, 18, 182, 50), 32, "serif")
        p.text(1, (73, 51, 180, 67), 14, "serif", color=light)
        for i, y in enumerate((74, 101, 135, 160, 186, 243, 285), 2):
            p.text(i, (15, y, 245, y+24), 18 if i < 4 else 15, "bold")
    elif panel == "milk_right_ingredients":
        for i, (a, b) in enumerate(((24, 53), (61, 110), (120, 157), (166, 234), (249, 275), (286, 314))):
            p.text(i, (29, a, 248, b), 15, "bold", "left", multiline=True)
    else:
        raise ValueError(panel)


def medical(p):
    red, blue, black = (151, 29, 39), (31, 68, 114), (37, 33, 33)
    p.text(0, (11, 13, 146, 26), 9, "bold", color=red)
    p.text(1, (9, 29, 146, 46), 9, "bold", color=black)
    for i, y in enumerate((50, 70, 89), 2):
        p.text(i, (9, y, 145, y+17), 10, color=black)
    p.text(5, (69, 135, 122, 147), 9, "bold", color=black)
    p.text(6, (12, 173, 126, 188), 13, "bold", "left", black)
    # Index 7 is the existing blue SJ6 TGLABS masthead.
    p.text(8, (10, 232, 140, 246), 14, "bold", "left", black)
    p.text(9, (10, 247, 140, 257), 10, "bold", "left", blue)
    p.rule((9, 259, 126, 274), 1, red)
    p.text(10, (11, 260, 124, 273), 10, "bold", color=red)
    p.text(11, (10, 275, 138, 292), 10, "bold", "left", black)
    p.text(12, (10, 294, 140, 316), 9, "body", "left", black, True)


def render(original, region, fonts):
    panel = region["crop_id"]
    mask = Image.new("L", original.size)
    for box in region["edit_boxes"]:
        mask.paste(255, tuple(box))
    for box in region["keep_regions"]:
        mask.paste(0, tuple(box))
    press = Press(panel, np.asarray(upright(original, region)),
                  np.asarray(upright(mask, region)) > 0, fonts, region["target_text"])
    if panel.startswith("milk_"):
        milk(press, panel)
    else:
        {"tarcola_nutrition": nutrition, "sj6_label": medical, "alyonka_back_info": chocolate}[panel](press)
    return press.print()
