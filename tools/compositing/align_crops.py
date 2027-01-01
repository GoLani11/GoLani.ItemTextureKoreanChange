"""Register the twelve approved Phase 1 JPEGs in upright crop coordinates."""
import sys
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compositing.crop_manager import AI, read_specs
from tools.output import output_dir, write_json


# Inverse control points in pixel-edge coordinates (target, source after
# normalization). These are measured on the approved artwork. Interpolate
# between fixed seams rather than stretching the whole crop to fit one label.
GRIDS = {
    # Diamond vertices, certification mark, lower triangles and rust line.
    "condensed_milk_main": ([], [(26, 34), (117, 149), (197, 248), (228, 275),
                                  (313, 344), (357, 375), (385, 405)]),
    # The front wrapper's upper paper matches but the ribbon moved down.
    "alyonka_front_text": ([], [(23, 25), (76, 81), (126, 134), (192, 204), (248, 264)]),
    # Top and bottom edges of the row of miniature bars, then caption baseline.
    "alyonka_back_top": ([], [(28, 26), (67, 63), (105, 97), (201, 185),
                              (210, 189), (222, 197)]),
    "alyonka_chocolate_emboss": ([], [(16, 15), (172, 171), (316, 319)]),
    "sprats_lid": ([], [(109, 109), (126, 120), (224, 223), (252, 245),
                        (274, 266), (410, 398), (548, 534)]),
    # Gold stripe edges, wave, oil medallion and skyline.
    "sprats_band_top": ([(83, 94), (245, 249), (830, 792), (915, 897), (983, 974)],
                        [(7, 0), (18, 11), (27, 20), (69, 77), (84, 90),
                         (103, 107), (131, 139), (139, 147), (148, 158)]),
    "sprats_band_bottom": ([], [(18, 18), (30, 25), (58, 60), (67, 67), (141, 141)]),
    "ratcola_nutrition": ([], [(10, 12), (397, 396)]),
    "ratcola_brand": ([], [(599, 599), (732, 744)]),
    "tarcola_brand": ([(325, 325), (376, 378), (481, 488)],
                      [(195, 195), (346, 351), (403, 403), (513, 513), (659, 666)]),
}

# Untranslated landmarks only. NCC is measured before any original pixels
# are restored. Equal weight per patch prevents a large flat area dominating.
ANCHORS = {
    "tarcola_brand": [(0, 15, 140, 114), (150, 10, 259, 113), (0, 359, 564, 457)],
    "ratcola_brand": [(0, 15, 140, 114), (150, 10, 259, 113), (174, 477, 350, 598)],
    "ratcola_nutrition": [(119, 167, 211, 243), (139, 213, 246, 275), (9, 8, 280, 17)],
    "condensed_milk_main": [(151, 37, 238, 123), (440, 195, 608, 350), (864, 30, 931, 356)],
    "condensed_milk_seam": [(42, 20, 102, 138), (47, 194, 150, 357), (115, 203, 162, 243)],
    "alyonka_front_text": [(8, 1, 86, 93), (75, 204, 294, 272), (297, 1, 349, 46)],
    "alyonka_back_top": [(36, 104, 231, 199)],
    "alyonka_chocolate_emboss": [(8, 0, 352, 38), (168, 10, 201, 321), (11, 148, 352, 190)],
    "sprats_lid": [(179, 55, 330, 112), (53, 246, 167, 276), (50, 289, 393, 476)],
    "sprats_band_top": [(0, 7, 1024, 23), (0, 134, 1024, 148), (929, 26, 1019, 123)],
    "sprats_band_bottom": [(633, 25, 849, 136), (14, 14, 110, 102), (861, 29, 909, 124)],
    "analgin_foil_panel": [(779, 77, 984, 159), (285, 244, 490, 325),
                           (42, 75, 136, 124), (420, 75, 534, 127), (414, 187, 530, 236),
                           (966, 312, 1000, 399), (878, 416, 993, 480), (526, 317, 585, 372),
                           (524, 427, 597, 479), (389, 292, 523, 450)],
}


def bounds(key, rgb):
    height, width = rgb.shape[:2]
    if key == "sprats_band_top":
        # Both gold rules run across the entire strip, unlike the lettering.
        gold = (rgb[:, :, 0] > 60) & (rgb[:, :, 2] < rgb[:, :, 0] * .8)
        rows = np.flatnonzero(gold.mean(axis=1) > .85)
        runs = np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1)
        if len(runs) != 2 or min(map(len, runs)) < 5:
            raise ValueError("Missing full-width gold rules")
        return [0, int(rows[0]), width, int(rows[-1])+1]
    if key == "analgin_foil_panel":
        # The additional lower diamond seam starts *after* the foil panel.
        # Estimate the pitch from both horizontal green title bars.
        g = rgb[:, :, 1].astype(float) - rgb[:, :, 0]
        edges = []
        for l, r, start, stop in [(64, 420, 80, 208), (568, 924, 322, 448)]:
            stripe = g[:, l*width//1024:r*width//1024].mean(1)
            indices = np.flatnonzero(stripe > 55)
            # Discard the narrow underline.
            indices = max(np.split(indices, np.flatnonzero(np.diff(indices) > 1)+1), key=len)
            edges.extend([(start, indices[0]), (stop, indices[-1]+1)])
        slope, intercept = np.polyfit(*zip(*edges), 1)
        return [0, max(0, round(intercept)), width, min(height, round(slope*512+intercept))]
    return [0, 0, width, height]


def locate(template, moving, box):
    """Parabolic subpixel fit about the 2-D correlation peak."""
    l, t, r, b = box
    pad = 6
    scores = cv2.matchTemplate(moving[t-pad:b+pad, l-pad:r+pad],
                               template[t:b, l:r], cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < .8 or min(x, y, 2*pad-x, 2*pad-y) == 0:
        raise ValueError(f"Lost foil landmark {box}")

    def peak(row, i):
        a, m, c = map(float, row[i-1:i+2])
        return i-pad + .5*(a-c)/(a-2*m+c)

    return peak(scores[y], x), peak(scores[:, x], y)


def refine_foil(target, moving, boxes):
    h, w = moving.shape[:2]
    y, x = np.mgrid[:h, :w].astype(np.float32)
    weights = np.array([1 / (2500 + (x-(l+r)/2)**2 + (y-(t+b)/2)**2)**2
                        for l, t, r, b in boxes])
    weights /= weights.sum(0)
    shifts = np.zeros((len(boxes), 2))
    reference = cv2.GaussianBlur(target, (0, 0), 1)
    aligned = moving
    for _ in range(5):
        candidate = cv2.GaussianBlur(aligned, (0, 0), 1)
        errors = np.array([locate(reference, candidate, box) for box in boxes])
        residual = np.linalg.norm(errors, axis=1)
        if residual.max() < .45:
            return aligned, {"offsets_xy": shifts.tolist(), "residual_px": residual.tolist()}
        shifts += errors
        dx, dy = np.tensordot(shifts.T.astype(np.float32), weights, axes=1)
        aligned = cv2.remap(moving, x+dx, y+dy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    raise ValueError(f"Foil registration residuals {residual}")


def axis(size, knots):
    controls = [(0, 0), *knots, (size, size)]
    return np.interp(np.arange(size)+.5, *zip(*controls)).astype(np.float32) - .5


def finish_repeats(key, aligned, target):
    """Use intact lettering from the same JPEG where the generator cut a repeat."""
    if key == "ratcola_brand":
        # The second logo runs off the bottom of the supplied image. Finish
        # its dripping tips from the first logo before the nutrition rule.
        strip = aligned[717:, 73:291]
        strip[15:] = target[732:, 73:291]
        r, g, b = strip.astype(np.int16).transpose(2, 0, 1)
        marks = (g-b > 25) & (r-b > 6)
        marks[:10] = False
        strip[:] = cv2.inpaint(strip, cv2.dilate(marks.astype("uint8"), np.ones((5, 5), "uint8")),
                               4, cv2.INPAINT_NS)
        tips = cv2.resize(aligned[374:395, 73:291], (218, 19), interpolation=cv2.INTER_AREA)
        r, g, b = tips.astype(np.int16).transpose(2, 0, 1)
        green = (g-b > 26) & (r-b > 6)
        strip[:19][green] = tips[green]
    elif key == "ratcola_nutrition":
        # The old logo's last drip also intrudes on the adjacent table rule.
        # Bridge that short break with the intact rule directly above/below.
        aligned[346:358, 8:16] = np.linspace(aligned[345, 8:16], aligned[358, 8:16], 14)[1:-1]
    elif key == "condensed_milk_main":
        # The left word is cut mid-glyph. Reuse the complete central word
        # and the two subtitle words, retaining the seam panel's blue stock.
        panel = aligned[70:188, :142]
        mask = (panel[:, :, 0] > 130).astype("uint8")
        panel[:] = cv2.inpaint(panel, cv2.dilate(mask, np.ones((3, 3), "uint8")), 4, cv2.INPAINT_NS)
        title = cv2.resize(aligned[72:135, 276:466], (128, 56), interpolation=cv2.INTER_AREA)
        panel[6:62, 5:133] = title
        sub = np.hstack((aligned[142:171, 274:344], aligned[142:171, 405:471]))
        panel[73:102, 3:139] = sub


def align(key, raw, target):
    h, w = target.shape[:2]
    l, t, r, b = bounds(key, raw)
    resized = cv2.resize(raw[t:b, l:r], (w, h), interpolation=cv2.INTER_AREA)
    xx, yy = GRIDS.get(key, ([], []))
    transform = {"crop_xyxy": [l, t, r, b], "scale_xy": [w/(r-l), h/(b-t)],
                 "inverse_knots_x": xx, "inverse_knots_y": yy}
    if key == "analgin_foil_panel":
        aligned, fit = refine_foil(target, resized, ANCHORS[key])
        transform["landmarks"] = fit
    else:
        x, y = np.meshgrid(axis(w, xx), axis(h, yy))
        aligned = cv2.remap(resized, x, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        if key == "sprats_band_top":
            aligned[:7] = target[:7]
            aligned[148:] = target[148:]

    if key == "condensed_milk_main":
        # The JPEG stops at the rust line. The remaining rows are bare metal.
        aligned[385:] = target[385:]
    # Suppress fine rules and lettering over the illustrated arm.
    sigma = 4 if key == "ratcola_nutrition" else 1.5
    a, c = [cv2.GaussianBlur(im, (0, 0), sigma) for im in (target, aligned)]
    scores = [float(cv2.matchTemplate(a[y:v, x:u], c[y:v, x:u], cv2.TM_CCOEFF_NORMED)[0, 0])
              for x, y, u, v in ANCHORS[key]]
    info = {"raw_size": list(raw.shape[1::-1]), "target_size": [w, h], "transform": transform,
            "anchors": ANCHORS[key], "scores": scores, "anchor_ncc": float(np.mean(scores))}
    finish_repeats(key, aligned, target)
    return Image.fromarray(aligned), info


def register(folder):
    dest = folder / "crops_out"
    dest.mkdir(exist_ok=True)
    report = {}
    for region in read_specs()["regions"]:
        if region["track"] != AI:
            continue
        key = region["crop_id"]
        paths = [folder / "crops_raw" / (key+".jpg"), folder / "crops_in" / (key+".png")]
        images = []
        for path in paths:
            with Image.open(path) as image:
                images.append(np.asarray(image.convert("RGB")))
        aligned, info = align(key, *images)
        output = dest / (key+".png")
        aligned.save(output)
        info["sha256"] = {p.parent.name: sha256(p.read_bytes()).hexdigest() for p in [*paths, output]}
        report[key] = info
        print(key, info["raw_size"], "->", aligned.size, "NCC %.4f" % info["anchor_ncc"])
    write_json(folder / "alignment_report.json", report)


if __name__ == "__main__":
    register(output_dir("phase1"))
