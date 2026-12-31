from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from scripts.generate_connect import BUTTONS as PANEL_SPECS
from scripts.generate_connect import render_panel, validate_geometry


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "connect"
SVG_NS = "http://www.w3.org/2000/svg"
BUTTONS = {
    filename: (label, panel_width, button_x, icon)
    for filename, label, panel_width, button_x, icon in PANEL_SPECS
}
README_LINKS = {
    "https://github.com/rokith-dev": (
        "assets/connect/connect-github.svg",
        "39.8837209302%",
    ),
    "https://www.linkedin.com/in/rokithb/": (
        "assets/connect/connect-linkedin.svg",
        "18.8372093023%",
    ),
    "mailto:rokith466@gmail.com": (
        "assets/connect/connect-email.svg",
        "41.2790697674%",
    ),
}


class ConnectAssetsTests(unittest.TestCase):
    def test_header_footer_and_panels_are_valid_and_self_contained(self) -> None:
        expected_assets = {"header.svg", "footer.svg", *BUTTONS}
        self.assertEqual(
            {path.name for path in ASSETS.glob("*.svg")},
            expected_assets,
        )
        for name in sorted(expected_assets):
            with self.subTest(asset=name):
                root = ET.parse(ASSETS / name).getroot()
                self.assertEqual(root.tag, f"{{{SVG_NS}}}svg")
                self.assertFalse(
                    any(
                        node.tag.rsplit("}", 1)[-1]
                        in {"script", "foreignObject", "image", "a"}
                        for node in root.iter()
                    )
                )
                background = root.find(f"./{{{SVG_NS}}}rect")
                self.assertIsNotNone(background)
                self.assertEqual(
                    (
                        background.get("width"),
                        background.get("height"),
                        background.get("fill"),
                    ),
                    (root.get("width"), root.get("height"), "#000000"),
                )

    def test_panels_use_shared_template_and_centered_12px_spacing(self) -> None:
        validate_geometry()
        for filename, (label, panel_width, button_x, icon) in BUTTONS.items():
            with self.subTest(button=label):
                path = ASSETS / filename
                root = ET.parse(path).getroot()
                self.assertEqual(
                    path.read_text(encoding="utf-8"),
                    render_panel(label, panel_width, button_x, icon),
                )
                self.assertEqual(
                    (root.get("width"), root.get("height"), root.get("viewBox")),
                    (
                        str(panel_width),
                        "52",
                        f"0 0 {panel_width} 52",
                    ),
                )
                self.assertEqual(root.get("aria-label"), label)
                base = next(
                    node
                    for node in root.iter(f"{{{SVG_NS}}}rect")
                    if node.get("fill") == "#111111"
                )
                self.assertEqual(
                    (
                        base.get("x"),
                        base.get("y"),
                        base.get("width"),
                        base.get("height"),
                        base.get("rx"),
                        base.get("stroke"),
                        base.get("stroke-width"),
                    ),
                    (f"{button_x + 0.5}", "4.5", "149", "43", "5", "#454545", "1"),
                )
                animations = list(root.iter(f"{{{SVG_NS}}}animate"))
                self.assertEqual(len(animations), 1)
                self.assertEqual(animations[0].get("attributeName"), "opacity")
                self.assertEqual(animations[0].get("repeatCount"), "indefinite")
                self.assertIn(label, "".join(root.itertext()))
                label_node = root.find(f"./{{{SVG_NS}}}text")
                self.assertIsNotNone(label_node)
                self.assertEqual(label_node.get("font-size"), "10.5")
                arrow = next(
                    node
                    for node in root.iter(f"{{{SVG_NS}}}path")
                    if node.get("stroke-width") == "1.3"
                )
                self.assertRegex(
                    arrow.get("d", ""),
                    r"M\d+ 30L\d+ 22M\d+ 22H\d+V28",
                )

        percentages = [
            float(width.rstrip("%"))
            for _, width in README_LINKS.values()
        ]
        display_widths = [860 * percentage / 100 for percentage in percentages]
        scales = [
            display_width / panel_width
            for display_width, (_, panel_width, _, _) in zip(
                display_widths,
                BUTTONS.values(),
            )
        ]
        starts = []
        cursor = 0.0
        for display_width, scale, (_, _, button_x, _) in zip(
            display_widths,
            scales,
            BUTTONS.values(),
        ):
            starts.append(cursor + scale * button_x)
            cursor += display_width
        gaps = [
            starts[index + 1] - (starts[index] + 150 * scales[index])
            for index in range(2)
        ]
        self.assertAlmostEqual(sum(percentages), 100)
        self.assertAlmostEqual(scales[0], scales[1])
        self.assertAlmostEqual(scales[1], scales[2])
        self.assertAlmostEqual(gaps[0], 12)
        self.assertAlmostEqual(gaps[1], 12)
        self.assertAlmostEqual(
            (starts[0] + starts[2] + 150 * scales[2]) / 2,
            430,
        )

    def test_readme_has_three_unspaced_panel_links_after_contributions(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        expected = README_LINKS
        contribution_end = readme.index('src="assets/contributions.svg"')
        section_start = readme.index('src="assets/connect/header.svg"')
        self.assertGreater(section_start, contribution_end)
        self.assertEqual(
            [readme.count(f'href="{url}"') for url in expected],
            [1, 1, 1],
        )
        connect = re.search(
            r'(<img src="assets/connect/header\.svg"[^>]+/>)(.*?)'
            r'(<img src="assets/connect-footer\.svg"[^>]+/>)',
            readme,
        )
        self.assertIsNotNone(connect)
        self.assertEqual(
            re.search(r'width="([^"]+)"', connect.group(1)).group(1),
            "100%",
        )
        self.assertEqual(
            re.search(r'width="([^"]+)"', connect.group(3)).group(1),
            "100%",
        )
        group_markup = connect.group(2)
        self.assertNotIn("<p", group_markup)
        self.assertNotIn("<br", group_markup)
        panels = re.findall(
            r'<a href="([^"]+)"><img src="([^"]+)" width="([^"]+)" alt="[^"]+" align="top"/></a>',
            group_markup,
        )
        self.assertEqual(
            panels,
            [
                (url, source, width)
                for url, (source, width) in expected.items()
            ],
        )
        self.assertEqual(group_markup.count("</a><a"), 2)
        self.assertNotRegex(group_markup, r"</a>\s+<a")
        self.assertNotIn("height=", group_markup)
        self.assertNotIn("spacer.svg", readme)
        self.assertNotIn("margin.svg", readme)
        self.assertAlmostEqual(
            sum(float(width.rstrip("%")) for _, width in expected.values()),
            100,
        )
        self.assertNotIn("Portfolio", readme[section_start:])

    def test_combined_connect_footer_is_centered_and_static(self) -> None:
        footer_path = ROOT / "assets" / "connect-footer.svg"
        root = ET.parse(footer_path).getroot()
        self.assertEqual(
            (root.get("width"), root.get("height"), root.get("viewBox")),
            ("860", "99", "0 0 860 99"),
        )
        panel = root.find(f"./{{{SVG_NS}}}path")
        self.assertEqual(
            panel.get("fill"),
            "#000000",
        )
        self.assertEqual(
            panel.get("d"),
            "M0 0H860V91Q860 99 852 99H8Q0 99 0 91Z",
        )
        divider = root.findall(f"./{{{SVG_NS}}}path")[1]
        self.assertEqual(divider.get("stroke"), "#292929")
        self.assertFalse(list(root.iter(f"{{{SVG_NS}}}animate")))

        text_elements = root.findall(f"./{{{SVG_NS}}}text")
        connect_text = text_elements[0]
        self.assertEqual(
            "".join(connect_text.itertext()).strip(),
            "Let's connect, collaborate and build.",
        )
        self.assertEqual(connect_text.get("x"), "430")
        self.assertEqual(connect_text.get("text-anchor"), "middle")
        self.assertEqual(connect_text.get("font-size"), "10.5")
        self.assertEqual(connect_text.get("fill"), "#737373")

        closing_tag = text_elements[1]
        self.assertEqual(closing_tag.get("x"), "430")
        self.assertEqual(closing_tag.get("y"), "59")
        self.assertEqual(closing_tag.get("text-anchor"), "middle")
        self.assertEqual(closing_tag.get("font-size"), "18")
        spans = closing_tag.findall(f"./{{{SVG_NS}}}tspan")
        self.assertEqual([span.text for span in spans], ["</", "rokith-dev", ">"])
        self.assertEqual(
            [span.get("fill") for span in spans],
            ["#737373", "#FFFFFF", "#737373"],
        )
        self.assertEqual(spans[1].get("font-weight"), "500")

        subtitle = text_elements[2]
        self.assertEqual("".join(subtitle.itertext()).strip(), "Learn. Build. Innovate.")
        self.assertEqual(subtitle.get("x"), "430")
        self.assertEqual(subtitle.get("y"), "82")
        self.assertEqual(subtitle.get("text-anchor"), "middle")
        self.assertEqual(subtitle.get("font-size"), "11")
        self.assertEqual(subtitle.get("fill"), "#737373")

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.count('src="assets/connect-footer.svg"'), 1)
        self.assertNotIn('src="assets/connect/footer.svg"', readme)
        self.assertNotIn('src="assets/footer.svg"', readme)
        self.assertIn(
            '<a href="mailto:rokith466@gmail.com"><img '
            'src="assets/connect/connect-email.svg" width="41.2790697674%" '
            'alt="Send email" align="top"/></a>'
            '<img src="assets/connect-footer.svg" width="100%" '
            'alt="Connect closing tag and developer motto" align="top"/>',
            readme,
        )


if __name__ == "__main__":
    unittest.main()
