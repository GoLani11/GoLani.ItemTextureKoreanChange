"""Audit Windows font faces using Unicode cmap and English family metadata."""
import os
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError

from tools.output import output_dir, write_json

SAMPLES = (0xAC00, 0xD55C)


def category(font, family):
    name = family.lower()
    if font["post"].isFixedPitch or name.endswith("che") or "mono" in name:
        return "mono"
    if any(word in name for word in ("batang", "gungsuh", "myeongjo", "serif")):
        return "serif"
    if any(word in name for word in ("gothic", "dotum", "gulim", "sans", "hygraphic")):
        return "sans"
    # Several decorative families share the same generic PANOSE serif metadata.
    if name.startswith(("hygungso", "hyheadline", "hypmokgak", "hypost", "hyshortsamul",
                        "moeumt ", "expo ", "yet ", "pyunji ", "ami ", "magic ", "headline ")):
        return "display"
    panose = font["OS/2"].panose
    if panose.bFamilyType == 2:
        if 2 <= panose.bSerifStyle <= 10:
            return "serif"
        if 11 <= panose.bSerifStyle <= 15:
            return "sans"
    return "display"


def audit():
    roots = [Path(os.environ["WINDIR"]) / "Fonts",
             Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts"]
    report = {"directories": list(map(str, roots)), "required": ["U+AC00", "U+D55C"],
              "filesChecked": 0, "facesChecked": 0, "fonts": [], "errors": []}
    for root in roots:
        for path in sorted(root.glob("*")):
            if path.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            report["filesChecked"] += 1
            try:
                with path.open("rb") as stream:
                    header = stream.read(12)
                count = int.from_bytes(header[8:12], "big") if header[:4] == b"ttcf" else 1
                for index in range(count):
                    with TTFont(path, fontNumber=index, lazy=True) as font:
                        report["facesChecked"] += 1
                        cmap = font.getBestCmap() or {}
                        if not all(cp in cmap and font.getGlyphID(cmap[cp]) for cp in SAMPLES):
                            continue
                        names = font["name"]
                        family = names.getBestFamilyName()
                        report["fonts"].append({"family": family, "style": names.getBestSubFamilyName(),
                                                "category": category(font, family),
                                                "path": str(path), "index": index,
                                                "variable": "fvar" in font})
            except (OSError, TTLibError, KeyError) as exc:
                report["errors"].append({"path": str(path), "error": str(exc)})
    return report


if __name__ == "__main__":
    write_json(output_dir("phase1") / "available_korean_fonts.json", audit())
