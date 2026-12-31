#!/usr/bin/env python3
"""Generate fine grayscale halftone dots positioned for the Stitch banner."""

from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps


ROOT = Path(__file__).resolve().parents[1]
SVG_WIDTH = 860
SVG_HEIGHT = 264
PORTRAIT_WIDTH = 210
PORTRAIT_HEIGHT = 218
PORTRAIT_ORIGIN = (27.0, 37.0)
PALETTE = ("#8A8A8A", "#B2B2B2", "#DADADA")
BACKGROUND_THRESHOLD = 18


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=ROOT / "assets" / "profile.png",
        help="source photograph (default: assets/profile.png)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "assets" / "portrait.svg",
        help="destination SVG (default: assets/portrait.svg)",
    )
    parser.add_argument(
        "--dot-spacing",
        type=float,
        default=1.15,
        help="distance between dot centers in banner pixels",
    )
    parser.add_argument(
        "--dot-radius",
        type=float,
        default=0.55,
        help="maximum dot radius in banner pixels",
    )
    parser.add_argument("--contrast", type=float, default=1.12)
    parser.add_argument("--brightness", type=float, default=1.18)
    parser.add_argument("--sharpness", type=float, default=1.2)
    parser.add_argument(
        "--background-threshold",
        type=int,
        default=18,
        help="omit grayscale samples darker than this value (0-255)",
    )
    return parser


def sample_dots(
    image_path: Path,
    dot_spacing: float,
    dot_radius: float,
    contrast: float,
    brightness: float,
    sharpness: float,
    background_threshold: int,
) -> tuple[list[list[str]], int]:
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        source_width, source_height = image.size
        crop = image.crop(
            (
                round(source_width * 0.08),
                0,
                round(source_width * 0.92),
                source_height,
            )
        )
        image = ImageOps.fit(
            crop,
            (PORTRAIT_WIDTH, PORTRAIT_HEIGHT),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.1),
        )
        grayscale = ImageOps.grayscale(image)
        grayscale = ImageEnhance.Contrast(grayscale).enhance(contrast)
        grayscale = ImageEnhance.Brightness(grayscale).enhance(brightness)
        grayscale = ImageEnhance.Sharpness(grayscale).enhance(sharpness)
        pixels = grayscale.load()

        dot_groups: list[list[str]] = [[] for _ in PALETTE]
        columns = math.ceil(PORTRAIT_WIDTH / dot_spacing)
        rows = math.ceil(PORTRAIT_HEIGHT / dot_spacing)
        particle_rng = random.Random(860264)
        dot_count = 0

        for row in range(rows):
            local_y = dot_spacing / 2 + row * dot_spacing
            if local_y >= PORTRAIT_HEIGHT:
                continue
            for column in range(columns):
                local_x = dot_spacing / 2 + column * dot_spacing
                if local_x >= PORTRAIT_WIDTH:
                    continue
                level = pixels[int(local_x), int(local_y)]
                if level < background_threshold:
                    if level < 5 or local_y < 158:
                        continue
                    if local_y < 184:
                        shoulder_half_width = 35 + (local_y - 158) * 65 / 26
                    elif local_y < 198:
                        shoulder_half_width = 100
                    else:
                        shoulder_half_width = max(68, 100 - (local_y - 198) * 1.4)
                    if abs(local_x - PORTRAIT_WIDTH / 2) > shoulder_half_width:
                        continue

                if level < 88:
                    color_index = 0
                elif level < 168:
                    color_index = 1
                else:
                    color_index = 2

                radius = dot_radius * (0.2 + 0.8 * level / 255)
                particle_classes = (
                    f"p{particle_rng.randrange(24)} "
                    f"t{particle_rng.randrange(7)} "
                    f"y{particle_rng.randrange(16)}"
                )
                x = PORTRAIT_ORIGIN[0] + local_x
                y = PORTRAIT_ORIGIN[1] + local_y
                dot_groups[color_index].append(
                    f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius:.2f}" '
                    f'class="{particle_classes}"/>'
                )
                dot_count += 1

    return dot_groups, dot_count


def render_svg(
    image_path: Path,
    output_path: Path,
    dot_spacing: float,
    dot_radius: float,
    contrast: float,
    brightness: float,
    sharpness: float,
    background_threshold: int,
) -> int:
    groups, dot_count = sample_dots(
        image_path,
        dot_spacing,
        dot_radius,
        contrast,
        brightness,
        sharpness,
        background_threshold,
    )
    dot_layers = "".join(
        f'<g fill="{color}">{"".join(circles)}</g>'
        for color, circles in zip(PALETTE, groups)
        if circles
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" '
        f'height="{SVG_HEIGHT}" viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}" '
        'role="img" aria-labelledby="portrait-title portrait-description">'
        '<title id="portrait-title">Grayscale halftone portrait</title>'
        '<desc id="portrait-description">A natural head-and-shoulders portrait '
        'composed of fine grayscale halftone dots on black.</desc>'
        f'<rect width="{SVG_WIDTH}" height="{SVG_HEIGHT}" fill="#000000"/>'
        f'<g class="hd">{dot_layers}</g></svg>'
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg, encoding="utf-8")
    return dot_count


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not args.input.is_file():
        parser.error(f"input photograph does not exist: {args.input}")
    if args.input.resolve() == args.output.resolve():
        parser.error("output path must be different from the source photograph")
    if not math.isfinite(args.dot_spacing) or args.dot_spacing <= 0:
        parser.error("dot spacing must be finite and greater than zero")
    if (
        not math.isfinite(args.dot_radius)
        or args.dot_radius <= 0
        or args.dot_radius > args.dot_spacing / 2
    ):
        parser.error("dot radius must be positive and no greater than half the spacing")
    adjustments = (args.contrast, args.brightness, args.sharpness)
    if not all(math.isfinite(value) and value >= 0 for value in adjustments):
        parser.error("contrast, brightness, and sharpness must be finite and non-negative")
    if not 0 <= args.background_threshold <= 255:
        parser.error("background threshold must be between 0 and 255")
    sample_count = (
        math.ceil(PORTRAIT_WIDTH / args.dot_spacing)
        * math.ceil(PORTRAIT_HEIGHT / args.dot_spacing)
    )
    if sample_count > 100_000:
        parser.error("dot spacing would require more than 100,000 sample points")

    dot_count = render_svg(
        args.input,
        args.output,
        args.dot_spacing,
        args.dot_radius,
        args.contrast,
        args.brightness,
        args.sharpness,
        args.background_threshold,
    )
    print(f"Generated {args.output} with {dot_count:,} fine grayscale dots.")


if __name__ == "__main__":
    main()
