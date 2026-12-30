#!/usr/bin/env python3
"""Generate a cyber-blue halftone SVG portrait from a raster photo."""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps


ROOT = Path(__file__).resolve().parents[1]
PALETTE = ("#2563EB", "#1C8BF1", "#0FAFED", "#00D9FF")
BACKGROUND = "#060B14"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=ROOT / "assets" / "profile.png",
        help="source photo (default: assets/profile.png)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "assets" / "portrait.svg",
        help="destination SVG (default: assets/portrait.svg)",
    )
    parser.add_argument("--width", type=int, default=720, help="SVG width in pixels")
    parser.add_argument("--height", type=int, default=720, help="SVG height in pixels")
    parser.add_argument(
        "--dot-spacing",
        type=float,
        default=6.0,
        help="distance between dot centers in pixels",
    )
    parser.add_argument(
        "--dot-radius",
        type=float,
        default=2.2,
        help="maximum dot radius in pixels",
    )
    parser.add_argument(
        "--contrast",
        type=float,
        default=1.15,
        help="Pillow contrast enhancement factor",
    )
    parser.add_argument(
        "--brightness",
        type=float,
        default=1.25,
        help="Pillow brightness enhancement factor",
    )
    parser.add_argument(
        "--sharpness",
        type=float,
        default=1.5,
        help="Pillow sharpness enhancement factor",
    )
    return parser


def render_svg(
    image_path: Path,
    output_path: Path,
    width: int,
    height: int,
    dot_spacing: float,
    dot_radius: float,
    contrast: float,
    brightness: float,
    sharpness: float,
) -> int:
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        image = ImageOps.fit(
            image,
            (width, height),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        image = ImageEnhance.Contrast(image).enhance(contrast)
        image = ImageEnhance.Brightness(image).enhance(brightness)
        image = ImageEnhance.Sharpness(image).enhance(sharpness)
        grayscale = image.convert("L")
        pixels = grayscale.load()

        dot_groups: list[list[str]] = [[] for _ in PALETTE]
        columns = math.ceil(width / dot_spacing)
        rows = math.ceil(height / dot_spacing)
        dot_count = 0

        for row in range(rows):
            y = dot_spacing / 2 + row * dot_spacing
            if y >= height:
                continue
            for column in range(columns):
                x = dot_spacing / 2 + column * dot_spacing
                if x >= width:
                    continue
                level = pixels[int(x), int(y)]
                if level < 6:
                    continue

                if level < 52:
                    color_index = 0
                elif level < 100:
                    color_index = 1
                elif level < 160:
                    color_index = 2
                else:
                    color_index = 3

                radius = dot_radius * (0.25 + 0.75 * level / 255)
                dot_groups[color_index].append(
                    f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius:.2f}"/>'
                )
                dot_count += 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    layers = "\n".join(
        f'<g fill="{color}">{"".join(circles)}</g>'
        for color, circles in zip(PALETTE, dot_groups)
        if circles
    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'role="img" aria-labelledby="portrait-title portrait-description">'
        "<title id=\"portrait-title\">Cyber blue halftone portrait</title>"
        '<desc id="portrait-description">A dot matrix portrait in electric '
        "blue and neon cyan on a dark navy background.</desc>"
        f'<rect width="{width}" height="{height}" fill="{BACKGROUND}"/>'
        f"{layers}</svg>\n"
    )
    output_path.write_text(svg, encoding="utf-8")
    return dot_count


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not args.input.is_file():
        parser.error(f"input image does not exist: {args.input}")
    if args.input.resolve() == args.output.resolve():
        parser.error("output path must be different from the source image")
    if args.width <= 0 or args.height <= 0:
        parser.error("width and height must be positive integers")
    if not math.isfinite(args.dot_spacing) or args.dot_spacing <= 0:
        parser.error("dot spacing must be greater than zero")
    if (
        not math.isfinite(args.dot_radius)
        or args.dot_radius <= 0
        or args.dot_radius > args.dot_spacing / 2
    ):
        parser.error("dot radius must be positive and no greater than half the spacing")
    adjustments = (args.contrast, args.brightness, args.sharpness)
    if not all(math.isfinite(value) and value >= 0 for value in adjustments):
        parser.error("contrast, brightness, and sharpness must be finite and non-negative")
    sample_count = math.ceil(args.width / args.dot_spacing) * math.ceil(
        args.height / args.dot_spacing
    )
    if sample_count > 1_000_000:
        parser.error("dot spacing would require more than 1,000,000 sample points")

    dot_count = render_svg(
        args.input,
        args.output,
        args.width,
        args.height,
        args.dot_spacing,
        args.dot_radius,
        args.contrast,
        args.brightness,
        args.sharpness,
    )
    print(f"Generated {args.output} with {dot_count:,} dots.")


if __name__ == "__main__":
    main()
