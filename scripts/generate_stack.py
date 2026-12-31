from pathlib import Path
import re
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "assets" / "stack-reference.svg"
OUTPUT = ROOT / "assets" / "stack.svg"
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def validate(
    root: ET.Element,
    *,
    expected_height: int,
    expected_clip_y: int,
) -> tuple[int, int]:
    if (root.get("width"), root.get("height"), root.get("viewBox")) != (
        "860",
        str(expected_height),
        f"0 0 860 {expected_height}",
    ):
        raise ValueError(f"SVG must retain its 860x{expected_height} canvas.")
    if expected_height == 240:
        outer_rectangles = root.findall(f"./{{{SVG_NS}}}rect")
        background = next(
            (
                element
                for element in outer_rectangles
                if element.get("fill") == "#000000"
                and element.get("width") == "860"
                and element.get("height") == "240"
            ),
            None,
        )
        if background is None or "rx" in background.attrib:
            raise ValueError("Tech Stack must have a square black canvas.")
        if any(
            element.get("fill") == "none" and element.get("stroke") == "#262626"
            for element in outer_rectangles
        ):
            raise ValueError("Tech Stack must not retain an outer border.")
        if not any(
            element.get("x1") == "28"
            and element.get("x2") == "832"
            and element.get("y1") == "239.5"
            for element in root.findall(f"./{{{SVG_NS}}}line")
        ):
            raise ValueError("Tech Stack bottom divider is missing.")

    rows = [
        element
        for element in root.iter(f"{{{SVG_NS}}}g")
        if element.get("class") in {"track-fwd", "track-rev"}
    ]
    if [row.get("class") for row in rows] != [
        "track-fwd",
        "track-rev",
        "track-fwd",
    ]:
        raise ValueError("Expected right-left, left-right, right-left row motion.")

    labels = 0
    for row in rows:
        row_icons = row.findall(f".//{{{SVG_NS}}}svg")
        flips = row.findall(f".//{{{SVG_NS}}}g[@class='icon-flip']")
        row_labels = row.findall(f".//{{{SVG_NS}}}text")
        if len(row_icons) != 14 or len(flips) != 14 or len(row_labels) != 14:
            raise ValueError("Each row must contain 14 labeled, animated logos.")
        labels += len(row_labels)

    style = "\n".join(
        element.text or ""
        for element in root.iter(f"{{{SVG_NS}}}style")
    )
    normalized_style = " ".join(style.split())
    required_css = (
        "@keyframes slideRow",
        "@keyframes flipIcon",
        ".track-fwd",
        ".track-rev",
        ".icon-flip",
        "0% { transform: translateX(0px); }",
        "100% { transform: translateX(-492px); }",
        "animation: slideRow 14s ease-in-out infinite alternate;",
        "animation: slideRow 14s ease-in-out infinite alternate-reverse;",
        "@media (prefers-reduced-motion: reduce)",
        ".track-fwd, .track-rev, .icon-flip { animation: none; }",
    )
    if any(fragment not in normalized_style for fragment in required_css):
        raise ValueError("Required row, flip, or reduced-motion CSS is missing.")

    clip_path = next(
        (
            element
            for element in root.iter(f"{{{SVG_NS}}}clipPath")
            if element.get("id") == "lanes-clip"
        ),
        None,
    )
    clip_rect = clip_path.find(f"{{{SVG_NS}}}rect") if clip_path is not None else None
    if clip_rect is None:
        raise ValueError("Technology rows must retain their viewport clip.")
    clip_left = float(clip_rect.get("x", "0"))
    clip_top = float(clip_rect.get("y", "0"))
    clip_right = clip_left + float(clip_rect.get("width", "0"))
    clip_bottom = clip_top + float(clip_rect.get("height", "0"))
    if (
        clip_left != 32
        or clip_top != expected_clip_y
        or float(clip_rect.get("width", "0")) != 796
        or float(clip_rect.get("height", "0")) != 188
    ):
        raise ValueError("Technology row viewport geometry changed unexpectedly.")
    for row in rows:
        for wrapper in row.findall(f"./{{{SVG_NS}}}g[@transform]"):
            transform = re.fullmatch(
                r"translate\(([-\d.]+),\s*([-\d.]+)\)",
                wrapper.get("transform", ""),
            )
            icon = wrapper.find(f".//{{{SVG_NS}}}svg")
            if transform is None or icon is None:
                raise ValueError("Each row logo must have a positioned inline SVG.")
            x, y = map(float, transform.groups())
            left = x + float(icon.get("x", "0"))
            top = y + float(icon.get("y", "0"))
            right = left + float(icon.get("width", "0"))
            bottom = top + float(icon.get("height", "0"))
            if (
                max(-492, clip_left - left) > min(0, clip_right - right)
                or top < clip_top
                or bottom > clip_bottom
            ):
                raise ValueError("A technology logo cannot fully enter the clipped viewport.")

    if any(
        local_name(element.tag) in {"image", "script", "foreignObject"}
        for element in root.iter()
    ):
        raise ValueError("SVG must not contain external images or executable content.")

    for element in root.iter():
        for name, value in element.attrib.items():
            if local_name(name) == "href" and not value.startswith("#"):
                raise ValueError(f"External SVG reference is not allowed: {value}")
    for url in re.findall(r"url\(([^)]+)\)", style):
        if not url.strip(" '\"").startswith("#"):
            raise ValueError(f"External CSS resource is not allowed: {url}")

    return len(rows), labels


def remove_header_and_collapse(root: ET.Element) -> None:
    def remove_first(predicate, error: str) -> ET.Element:
        element = next(
            (child for child in list(root) if predicate(child)),
            None,
        )
        if element is None:
            raise ValueError(error)
        root.remove(element)
        return element

    remove_first(
        lambda element: local_name(element.tag) == "path"
        and element.get("fill") == "#0A0A0A",
        "Terminal header bar is missing.",
    )
    remove_first(
        lambda element: local_name(element.tag) == "line"
        and element.get("x1") == "0"
        and element.get("y1") == "28"
        and element.get("x2") == "860"
        and element.get("y2") == "28",
        "Terminal header separator is missing.",
    )
    control_dots = root.findall(f"./{{{SVG_NS}}}circle")
    if (
        len(control_dots) != 3
        or [circle.get("cx") for circle in control_dots] != ["20", "33", "46"]
        or any(circle.get("cy") != "14" for circle in control_dots)
    ):
        raise ValueError("Expected three terminal window control dots.")
    for circle in control_dots:
        root.remove(circle)
    remove_first(
        lambda element: local_name(element.tag) == "text"
        and "".join(element.itertext()).strip() == "rokith-dev@github: ~",
        "Terminal header title is missing.",
    )

    command = next(
        (
            element
            for element in root.findall(f"./{{{SVG_NS}}}text")
            if len(element.findall(f"./{{{SVG_NS}}}tspan")) == 2
            and element.findall(f"./{{{SVG_NS}}}tspan")[0].text == "$"
        ),
        None,
    )
    if command is None:
        raise ValueError("Expected terminal command was not found.")
    tspans = command.findall(f"./{{{SVG_NS}}}tspan")
    if len(tspans) != 2 or tspans[1].text != "tech-stack --all":
        raise ValueError("Terminal command formatting differs from the reference.")
    tspans[1].text = "tech-stack"
    command.set("y", str(int(float(command.get("y", "0")) - 28)))
    command_separator = next(
        (
            element
            for element in root.findall(f"./{{{SVG_NS}}}line")
            if element.get("y1") == "64" and element.get("y2") == "64"
        ),
        None,
    )
    if command_separator is None:
        raise ValueError("Command separator is missing.")
    command_separator.set("y1", "36")
    command_separator.set("y2", "36")

    clip_path = next(
        element
        for element in root.iter(f"{{{SVG_NS}}}clipPath")
        if element.get("id") == "lanes-clip"
    )
    clip_rect = clip_path.find(f"{{{SVG_NS}}}rect")
    if clip_rect is None:
        raise ValueError("Technology row clip is missing.")
    clip_rect.set("y", str(int(float(clip_rect.get("y", "0")) - 28)))

    tracks = [
        element
        for element in root.iter(f"{{{SVG_NS}}}g")
        if element.get("class") in {"track-fwd", "track-rev"}
    ]
    for track in tracks:
        for wrapper in track.findall(f"./{{{SVG_NS}}}g[@transform]"):
            transform = re.fullmatch(
                r"translate\(([-\d.]+),\s*([-\d.]+)\)",
                wrapper.get("transform", ""),
            )
            if transform is None:
                raise ValueError("Unexpected technology icon positioning.")
            x, y = transform.groups()
            wrapper.set("transform", f"translate({x}, {float(y) - 28:g})")
        for label in track.findall(f"./{{{SVG_NS}}}text"):
            label.set("y", str(int(float(label.get("y", "0")) - 28)))

    root.set("height", "240")
    root.set("viewBox", "0 0 860 240")
    for rectangle in root.findall(f"./{{{SVG_NS}}}rect"):
        if rectangle.get("fill") == "#000000" and rectangle.get("width") == "860":
            rectangle.set("height", "240")
            rectangle.attrib.pop("rx", None)
        elif rectangle.get("fill") == "none" and rectangle.get("stroke") == "#262626":
            root.remove(rectangle)
    root.append(
        ET.Element(
            f"{{{SVG_NS}}}line",
            {
                "x1": "28",
                "y1": "239.5",
                "x2": "832",
                "y2": "239.5",
                "stroke": "#262626",
                "stroke-width": "1",
            },
        )
    )


def compact_formatting(root: ET.Element) -> None:
    text_tags = {"text", "tspan", "style", "title", "desc"}
    for element in root.iter():
        if local_name(element.tag) not in text_tags:
            if element.text and element.text.isspace():
                element.text = None
        if element.tail and element.tail.isspace():
            element.tail = None


def generate() -> None:
    tree = ET.parse(REFERENCE)
    root = tree.getroot()
    validate(root, expected_height=268, expected_clip_y=72)
    remove_header_and_collapse(root)
    validate(root, expected_height=240, expected_clip_y=44)

    rows = [
        element
        for element in root.iter(f"{{{SVG_NS}}}g")
        if element.get("class") in {"track-fwd", "track-rev"}
    ]
    delay_seconds = 0
    for row in rows:
        for icon in row.findall(f".//{{{SVG_NS}}}g[@class='icon-flip']"):
            icon.set("style", f"animation-delay: {delay_seconds * 0.55:.2f}s")
            delay_seconds += 1

    compact_formatting(root)
    tree.write(OUTPUT, encoding="utf-8", xml_declaration=True, short_empty_elements=True)
    generated = ET.parse(OUTPUT).getroot()
    row_count, logo_count = validate(
        generated,
        expected_height=240,
        expected_clip_y=44,
    )
    if delay_seconds != 42:
        raise ValueError(f"Expected 42 staggered flips, got {delay_seconds}.")
    command = next(
        element
        for element in generated.findall(f"./{{{SVG_NS}}}text")
        if element.findall(f"./{{{SVG_NS}}}tspan")
    )
    command_tspans = command.findall(f"./{{{SVG_NS}}}tspan")
    if (
        len(command_tspans) != 2
        or command_tspans[0].text != "$"
        or command_tspans[1].text != "tech-stack"
    ):
        raise ValueError("Generated terminal command was not simplified.")
    direct_elements = list(generated)
    if (
        generated.findall(f"./{{{SVG_NS}}}circle")
        or any(
            local_name(element.tag) == "text"
            and "".join(element.itertext()).strip() == "rokith-dev@github: ~"
            for element in direct_elements
        )
        or any(
            local_name(element.tag) == "path"
            and element.get("fill") == "#0A0A0A"
            for element in direct_elements
        )
    ):
        raise ValueError("Generated SVG still contains terminal header elements.")

    print(f"Generated {OUTPUT.relative_to(ROOT)}")
    print(f"Canvas: {generated.get('width')}x{generated.get('height')}")
    print(f"Rows: {row_count}; labeled logos with staggered flips: {logo_count}")
    print(f"File size: {OUTPUT.stat().st_size:,} bytes")


if __name__ == "__main__":
    generate()
