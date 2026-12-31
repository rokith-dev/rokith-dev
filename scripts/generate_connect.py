#!/usr/bin/env python3
"""Generate the three consistently styled Connect button panels."""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "assets" / "connect"
BUTTON_WIDTH = 150
BUTTON_HEIGHT = 44
PANEL_HEIGHT = 52
BUTTON_Y = 4
SECTION_WIDTH = 860
BUTTON_GAP = 12

GITHUB_ICON = (
    '<path transform="translate({icon_x} 16) scale(0.8333333333)" '
    'fill="#FFFFFF" d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 '
    '9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04'
    '-3.338.724-4.042-1.61-4.042-1.61-.546-1.387-1.333-1.756-1.333-'
    '1.756-1.09-.745.083-.73.083-.73 1.205.085 1.84 1.237 1.84 1.237 '
    '1.07 1.835 2.807 1.305 3.492.998.108-.776.42-1.305.763-1.605-'
    '2.665-.3-5.467-1.332-5.467-5.93 0-1.31.467-2.38 1.235-3.22-.124-'
    '.303-.535-1.523.117-3.176 0 0 1.008-.322 3.3 1.23.957-.266 1.984-'
    '.399 3.003-.404 1.02.005 2.047.138 3.006.404 2.29-1.552 3.295-'
    '1.23 3.295-1.23.655 1.653.244 2.873.12 3.176.77.84 1.233 1.91 '
    '1.233 3.22 0 4.61-2.807 5.625-5.48 5.92.43.372.814 1.102.814 '
    '2.222 0 1.606-.015 2.9-.015 3.293 0 .322.216.694.825.576C20.565 '
    '22.09 24 17.592 24 12.297c0-6.627-5.373-12-12-12"/>'
)
LINKEDIN_ICON = (
    '<path transform="translate({icon_x} 16) scale(0.8333333333)" '
    'fill="#FFFFFF" d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-'
    '1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.35V9h3.414v1.561'
    'h.049c.476-.9 1.637-1.85 3.37-1.85 3.602 0 4.27 2.37 4.27 5.455v6.286'
    'zM5.337 7.433a2.062 2.062 0 1 1 0-4.124 2.062 2.062 0 0 1 0 4.124'
    'zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 '
    '0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 '
    '24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z"/>'
)

BUTTONS = (
    ("connect-github.svg", "GitHub", 343, 193, GITHUB_ICON),
    ("connect-linkedin.svg", "LinkedIn", 162, 12, LINKEDIN_ICON),
    ("connect-email.svg", "Email", 355, 12, None),
)


def icon_markup(icon: str | None, button_x: int) -> str:
    if icon is None:
        return (
            f'<rect x="{button_x + 10}" y="18" width="20" height="16" '
            'rx="2" fill="none" stroke="#FFFFFF" stroke-width="1.5"/>'
            f'<path d="M{button_x + 11} 19L{button_x + 20} 27'
            f'L{button_x + 29} 19" fill="none" stroke="#FFFFFF" '
            'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    return icon.format(icon_x=button_x + 10)


def render_panel(
    label: str,
    panel_width: int,
    button_x: int,
    icon: str | None,
) -> str:
    rect_x = button_x + 0.5
    content = icon_markup(icon, button_x)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{panel_width}" height="{PANEL_HEIGHT}" viewBox="0 0 {panel_width} {PANEL_HEIGHT}" role="img" aria-label="{label}">
  <rect width="{panel_width}" height="{PANEL_HEIGHT}" fill="#000000"/>
  <rect x="{rect_x}" y="4.5" width="149" height="43" rx="5" fill="#111111" stroke="#454545" stroke-width="1"/>
  <rect x="{rect_x}" y="4.5" width="149" height="43" rx="5" fill="none" stroke="#FFFFFF" stroke-width="1" opacity="0.08">
    <animate attributeName="opacity" values="0.06;0.24;0.06" keyTimes="0;0.5;1" dur="4.8s" repeatCount="indefinite"/>
  </rect>
  {content}
  <text x="{button_x + 38}" y="31" font-family="'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace" font-size="10.5" font-weight="600" fill="#FFFFFF">{label}</text>
  <path d="M{button_x + 127} 30L{button_x + 135} 22M{button_x + 129} 22H{button_x + 135}V28" fill="none" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
'''


def validate_geometry() -> None:
    if sum(panel_width for _, _, panel_width, _, _ in BUTTONS) != SECTION_WIDTH:
        raise ValueError("Connect panel widths must fill the section.")

    positions = []
    panel_start = 0
    for _, _, panel_width, button_x, _ in BUTTONS:
        if button_x < 0 or button_x + BUTTON_WIDTH > panel_width:
            raise ValueError("Each button must fit inside its black panel.")
        positions.append(panel_start + button_x)
        panel_start += panel_width

    if positions != [
        (SECTION_WIDTH - (3 * BUTTON_WIDTH + 2 * BUTTON_GAP)) // 2,
        (SECTION_WIDTH - (3 * BUTTON_WIDTH + 2 * BUTTON_GAP)) // 2
        + BUTTON_WIDTH
        + BUTTON_GAP,
        (SECTION_WIDTH - (3 * BUTTON_WIDTH + 2 * BUTTON_GAP)) // 2
        + 2 * (BUTTON_WIDTH + BUTTON_GAP),
    ]:
        raise ValueError("Buttons must be centered with equal 12px gaps.")


def main() -> None:
    validate_geometry()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, label, panel_width, button_x, icon in BUTTONS:
        (OUTPUT_DIR / filename).write_text(
            render_panel(label, panel_width, button_x, icon),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
