#!/usr/bin/env python3
"""Insert the generated portrait into the approved animated Stitch SVG."""

from __future__ import annotations

import argparse
import copy
from pathlib import Path
import re
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SVG_NS = "http://www.w3.org/2000/svg"
MOTION_FALLBACK_CSS = """
.type-username { clip-path: none; animation-fill-mode: both; }
.row-1, .row-2, .row-3, .row-4, .row-5, .row-6, .row-7,
.row-palette { opacity: 1; animation-fill-mode: both; }
.cursor { opacity: 1; animation-fill-mode: both; }
@media (prefers-reduced-motion: reduce) {
  .hd circle, .type-username, .row-1, .row-2, .row-3, .row-4,
  .row-5, .row-6, .row-7, .row-palette, .cursor {
    animation: none !important;
  }
  .type-username { clip-path: inset(0) !important; }
  .row-1, .row-2, .row-3, .row-4, .row-5, .row-6, .row-7,
  .row-palette, .cursor { opacity: 1 !important; }
}
"""
TRANSLATE_RE = re.compile(
    r"translate\((-?\d+(?:\.\d+)?)px,\s*(-?\d+(?:\.\d+)?)px\)"
)
PARTICLE_MOTION_SCALE = 0.9


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reference",
        type=Path,
        default=ROOT / "assets" / "stitch-reference.svg",
        help="approved Stitch SVG template",
    )
    parser.add_argument(
        "--portrait",
        type=Path,
        default=ROOT / "assets" / "portrait.svg",
        help="generated portrait SVG",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "assets" / "hero.svg",
        help="destination hero SVG",
    )
    return parser


def find_class(root: ET.Element, tag: str, class_name: str) -> ET.Element | None:
    qualified_tag = f"{{{SVG_NS}}}{tag}"
    for element in root.iter(qualified_tag):
        if class_name in element.get("class", "").split():
            return element
    return None


def replace_outer_frame(root: ET.Element) -> None:
    background = next(
        (
            element
            for element in root.findall(f"./{{{SVG_NS}}}rect")
            if element.get("width") == "860"
            and element.get("height") == "264"
            and element.get("fill") == "#000000"
        ),
        None,
    )
    border = next(
        (
            element
            for element in root.findall(f"./{{{SVG_NS}}}rect")
            if element.get("fill") == "none"
            and element.get("stroke") == "#262626"
            and element.get("width") == "859"
        ),
        None,
    )
    if background is None or border is None:
        raise ValueError("reference SVG must contain the expected outer frame")

    background_index = list(root).index(background)
    border_index = list(root).index(border)
    background_path = ET.Element(
        f"{{{SVG_NS}}}path",
        {
            "d": "M0 8 Q0 0 8 0 H852 Q860 0 860 8 V264 H0 Z",
            "fill": "#000000",
        },
    )
    top_border = ET.Element(
        f"{{{SVG_NS}}}path",
        {
            "d": "M0.5 8 Q0.5 0.5 8 0.5 H852 Q859.5 0.5 859.5 8",
            "fill": "none",
            "stroke": "#262626",
            "stroke-width": "1",
        },
    )
    root.remove(background)
    root.insert(background_index, background_path)
    root.remove(border)
    root.insert(min(border_index, len(root)), top_border)

    if not any(
        element.tag == f"{{{SVG_NS}}}line"
        and element.get("x1") == "28"
        and element.get("x2") == "832"
        and element.get("y1") == "263.5"
        for element in root.findall(f"./{{{SVG_NS}}}line")
    ):
        root.append(
            ET.Element(
                f"{{{SVG_NS}}}line",
                {
                    "x1": "28",
                    "y1": "263.5",
                    "x2": "832",
                    "y2": "263.5",
                    "stroke": "#262626",
                    "stroke-width": "1",
                },
            )
        )


def reduce_particle_motion(css: str) -> str:
    lines: list[str] = []
    for line in css.splitlines():
        if "@keyframes d" in line:
            line = TRANSLATE_RE.sub(
                lambda match: (
                    "translate("
                    f"{float(match.group(1)) * PARTICLE_MOTION_SCALE:.2f}px, "
                    f"{float(match.group(2)) * PARTICLE_MOTION_SCALE:.2f}px)"
                ),
                line,
            )
        lines.append(line.rstrip())
    return "\n".join(lines) + ("\n" if css.endswith(("\n", "\r")) else "")


def render_hero(reference_path: Path, portrait_path: Path, output_path: Path) -> int:
    ET.register_namespace("", SVG_NS)
    reference = ET.parse(reference_path).getroot()
    portrait = ET.parse(portrait_path).getroot()

    expected_dimensions = ("860", "264", "0 0 860 264")
    for name, root in (("reference", reference), ("portrait", portrait)):
        dimensions = (
            root.get("width"),
            root.get("height"),
            root.get("viewBox"),
        )
        if dimensions != expected_dimensions:
            raise ValueError(f"{name} SVG dimensions must be 860 x 264")

    target_group = find_class(reference, "g", "hd")
    portrait_group = find_class(portrait, "g", "hd")
    if target_group is None or portrait_group is None:
        raise ValueError("both SVG files must contain a group with class 'hd'")

    command_spans = [
        element
        for element in reference.iter(f"{{{SVG_NS}}}tspan")
        if (element.text or "").strip() == "neofetch"
    ]
    if len(command_spans) != 1:
        raise ValueError("reference SVG must contain exactly one '$ neofetch' command")
    command_spans[0].text = "rokith"

    avatar_borders = [
        element
        for element in reference.findall(f"{{{SVG_NS}}}circle")
        if (
            element.get("cx"),
            element.get("cy"),
            element.get("r"),
            element.get("fill"),
            element.get("stroke"),
        )
        == ("132", "146", "78", "#000000", "#262626")
    ]
    if len(avatar_borders) != 1:
        raise ValueError("reference SVG must contain exactly one circular avatar border")
    reference.remove(avatar_borders[0])
    replace_outer_frame(reference)

    target_group.clear()
    target_group.set("class", "hd")
    for color_group in portrait_group:
        target_group.append(copy.deepcopy(color_group))

    style = reference.find(f"{{{SVG_NS}}}style")
    if style is None:
        raise ValueError("reference SVG does not contain its animation stylesheet")
    style.text = reduce_particle_motion(style.text or "")
    if "prefers-reduced-motion" not in (style.text or ""):
        style.text = (style.text or "") + MOTION_FALLBACK_CSS
    style.text = "\n".join(line.rstrip() for line in (style.text or "").splitlines())
    for element in reference.iter():
        if element.tail is not None and not element.tail.strip():
            element.tail = None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(
        ET.tostring(reference, encoding="utf-8", xml_declaration=True)
    )
    return len(portrait_group.findall(f".//{{{SVG_NS}}}circle"))


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    for label, path in (
        ("reference SVG", args.reference),
        ("portrait SVG", args.portrait),
    ):
        if not path.is_file():
            parser.error(f"{label} does not exist: {path}")
    if args.output.resolve() in (args.reference.resolve(), args.portrait.resolve()):
        parser.error("output path must not overwrite the reference or portrait SVG")

    try:
        dot_count = render_hero(args.reference, args.portrait, args.output)
    except (ET.ParseError, OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Generated {args.output} with {dot_count:,} embedded portrait dots.")


if __name__ == "__main__":
    main()
