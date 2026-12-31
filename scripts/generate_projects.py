from __future__ import annotations

import argparse
import copy
import html
import json
import os
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
PROJECT_ASSETS = ASSETS / "projects"
REFERENCE = ASSETS / "projects-reference.svg"
README = ROOT / "README.md"
OWNER = "rokith-dev"
PROFILE_REPOSITORY = f"{OWNER}/{OWNER}"
API_ROOT = f"https://api.github.com/users/{OWNER}/repos"
README_START = "<!-- DYNAMIC-PROJECTS:START -->"
README_END = "<!-- DYNAMIC-PROJECTS:END -->"
REPOSITORIES_URL = f"https://github.com/{OWNER}?tab=repositories"
PROJECTS_FOOTER_IMAGE = (
    '<img src="assets/projects/footer.svg" width="100%" '
    'alt="View all repositories" align="top"/>'
)
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

LANGUAGE_COLORS = {
    "Python": "#3572A5",
    "JavaScript": "#F1E05A",
    "TypeScript": "#3178C6",
    "HTML": "#E34C26",
    "CSS": "#663399",
    "Java": "#B07219",
    "C": "#555555",
    "C++": "#F34B7D",
    "C#": "#178600",
    "Clojure": "#db5855",
    "D": "#ba595e",
    "Elixir": "#6e4a7e",
    "Erlang": "#B83998",
    "F#": "#b845fc",
    "Fortran": "#4d41b1",
    "Groovy": "#4298b8",
    "Haskell": "#5e5086",
    "Jupyter Notebook": "#DA5B0B",
    "Julia": "#a270ba",
    "Shell": "#89E051",
    "Go": "#00ADD8",
    "Lua": "#000080",
    "Makefile": "#427819",
    "MATLAB": "#e16737",
    "Objective-C": "#438eff",
    "Perl": "#0298c3",
    "Rust": "#DEA584",
    "Ruby": "#701516",
    "PHP": "#4F5D95",
    "R": "#198ce7",
    "Scala": "#c22d40",
    "Swift": "#F05138",
    "Kotlin": "#A97BFF",
    "Dart": "#00B4AB",
    "Vue": "#41b883",
    "PowerShell": "#012456",
    "Dockerfile": "#384d54",
    "TeX": "#3D6117",
}


class ProjectsError(RuntimeError):
    pass


MAX_API_ATTEMPTS = 3
MAX_RETRY_DELAY_SECONDS = 16.0


def _retry_delay_seconds(attempt: int, retry_after: str | None = None) -> float:
    if retry_after is not None:
        try:
            delay = float(retry_after.strip())
            if delay >= 0:
                return min(delay, MAX_RETRY_DELAY_SECONDS)
        except ValueError:
            pass
    return min(float(2 ** (attempt - 1)), MAX_RETRY_DELAY_SECONDS)


def _is_retryable_http(error: HTTPError) -> bool:
    if error.code == 429 or 500 <= error.code <= 599:
        return True
    if error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0":
        return False
    if error.code == 403 and error.headers.get("Retry-After"):
        return True
    return False


def api_request(url: str) -> tuple[list[dict], str | None]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "rokith-dev-profile-projects",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(1, MAX_API_ATTEMPTS + 1):
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                if getattr(response, "status", 200) != 200:
                    raise ProjectsError(
                        f"GitHub API returned HTTP status {response.status}."
                    )
                data = json.loads(response.read().decode("utf-8"))
                link_header = response.headers.get("Link")
                break
        except HTTPError as error:
            if attempt < MAX_API_ATTEMPTS and _is_retryable_http(error):
                time.sleep(
                    _retry_delay_seconds(attempt, error.headers.get("Retry-After"))
                )
                continue
            remaining = error.headers.get("X-RateLimit-Remaining")
            reset = error.headers.get("X-RateLimit-Reset")
            if error.code in (403, 429):
                reset_text = ""
                if reset:
                    try:
                        reset_text = (
                            " Rate limit resets at "
                            + datetime.fromtimestamp(
                                int(reset), tz=timezone.utc
                            ).isoformat()
                            + "."
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass
                raise ProjectsError(
                    f"GitHub API rate limit/request limit reached "
                    f"(HTTP {error.code}, remaining={remaining or 'unknown'})."
                    f"{reset_text}"
                ) from error
            raise ProjectsError(
                f"GitHub API request failed with HTTP {error.code}."
            ) from error
        except (TimeoutError, OSError) as error:
            if attempt < MAX_API_ATTEMPTS:
                time.sleep(_retry_delay_seconds(attempt))
                continue
            raise ProjectsError(f"GitHub API network failure: {error}") from error
        except URLError as error:
            if attempt < MAX_API_ATTEMPTS:
                time.sleep(_retry_delay_seconds(attempt))
                continue
            raise ProjectsError(f"GitHub API network failure: {error.reason}") from error
        except json.JSONDecodeError as error:
            raise ProjectsError("GitHub API returned invalid JSON.") from error

    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ProjectsError("GitHub API returned an invalid repository page.")
    return data, link_header


def next_page_url(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for entry in link_header.split(","):
        match = re.fullmatch(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"\s*', entry)
        if match and match.group(2) == "next":
            url = match.group(1)
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != "api.github.com":
                raise ProjectsError("GitHub API returned an unsafe pagination URL.")
            if parsed.path != f"/users/{OWNER}/repos":
                raise ProjectsError("GitHub API pagination left the repository endpoint.")
            return url
    return None


def fetch_repositories(api_url: str = API_ROOT) -> list[dict]:
    url: str | None = api_url
    seen_urls: set[str] = set()
    repositories: list[dict] = []
    while url:
        if url in seen_urls:
            raise ProjectsError("GitHub API pagination returned a repeated URL.")
        seen_urls.add(url)
        page, link_header = api_request(url)
        repositories.extend(page)
        url = next_page_url(link_header)

    return select_repositories(repositories)


def select_repositories(repositories: list[dict]) -> list[dict]:
    eligible = []
    for repository in repositories:
        full_name = repository.get("full_name")
        if not isinstance(full_name, str) or "/" not in full_name:
            raise ProjectsError("GitHub API repository is missing a valid full_name.")
        if full_name.partition("/")[0].casefold() != OWNER.casefold():
            raise ProjectsError(
                f"GitHub API returned a repository outside {OWNER}'s account."
            )
        for flag in ("private", "fork", "archived"):
            if not isinstance(repository.get(flag), bool):
                raise ProjectsError(
                    f"GitHub API repository {full_name} has invalid {flag} status."
                )
        if full_name.casefold() == PROFILE_REPOSITORY.casefold():
            continue
        if repository.get("private") or repository.get("fork") or repository.get("archived"):
            continue
        eligible.append(validate_repository(repository))

    eligible.sort(key=lambda item: item["pushed_at"], reverse=True)
    return eligible[:6]


def validate_repository(repository: dict) -> dict:
    name = repository.get("name")
    full_name = repository.get("full_name")
    pushed_at = repository.get("pushed_at")
    url = repository.get("html_url")
    stars = repository.get("stargazers_count")

    if not isinstance(name, str) or not name.strip():
        raise ProjectsError("GitHub API repository has no usable name.")
    if not isinstance(pushed_at, str) or not pushed_at:
        raise ProjectsError(f"GitHub API repository {full_name} has no pushed_at date.")
    try:
        datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))
    except ValueError as error:
        raise ProjectsError(
            f"GitHub API repository {full_name} has an invalid pushed_at date."
        ) from error
    if not isinstance(stars, int) or isinstance(stars, bool) or stars < 0:
        raise ProjectsError(f"GitHub API repository {full_name} has invalid star data.")
    parsed_url = urlparse(url if isinstance(url, str) else "")
    if (
        parsed_url.scheme != "https"
        or parsed_url.netloc != "github.com"
        or parsed_url.path.strip("/") != full_name
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ProjectsError(f"GitHub API repository {full_name} has an invalid URL.")
    language = repository.get("language")
    description = repository.get("description")
    if language is not None and not isinstance(language, str):
        raise ProjectsError(f"GitHub API repository {full_name} has invalid language data.")
    if description is not None and not isinstance(description, str):
        raise ProjectsError(
            f"GitHub API repository {full_name} has invalid description data."
        )
    return repository


def local_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def fit_text(value: object, max_chars: int, fallback: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return fallback
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "\u2026"
    return text


def pushed_label(value: str) -> str:
    pushed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return "Pushed " + pushed.astimezone(timezone.utc).strftime("%Y-%m-%d")


def reference_structure() -> tuple[ET.Element, list[ET.Element]]:
    try:
        reference = ET.parse(REFERENCE).getroot()
    except (ET.ParseError, OSError) as error:
        raise ProjectsError(f"Could not read approved projects SVG: {error}") from error
    if (reference.get("width"), reference.get("height")) != ("860", "390"):
        raise ProjectsError("Approved projects reference has unexpected dimensions.")
    cards = [
        element
        for element in reference.iter(f"{{{SVG_NS}}}g")
        if element.get("class") == "repo-card"
    ]
    if len(cards) != 6:
        raise ProjectsError("Approved projects reference must contain six cards.")
    return reference, cards


def new_svg(width: int, height: int, view_box: str, label: str) -> ET.Element:
    return ET.Element(
        f"{{{SVG_NS}}}svg",
        {
            "width": str(width),
            "height": str(height),
            "viewBox": view_box,
            "role": "img",
            "aria-label": label,
        },
    )


def serialize_svg(root: ET.Element) -> bytes:
    from io import BytesIO

    for element in root.iter():
        if element.text and element.text.isspace():
            element.text = re.sub(
                r"[ \t]+(?=\r?$)",
                "",
                element.text,
                flags=re.MULTILINE,
            )
        if element.tail and element.tail.isspace():
            element.tail = re.sub(
                r"[ \t]+(?=\r?$)",
                "",
                element.tail,
                flags=re.MULTILINE,
            )

    stream = BytesIO()
    ET.ElementTree(root).write(
        stream,
        encoding="utf-8",
        xml_declaration=True,
        short_empty_elements=True,
    )
    return stream.getvalue()


def validate_svg(svg_bytes: bytes, expected_card: bool = False) -> None:
    try:
        root = ET.fromstring(svg_bytes)
    except ET.ParseError as error:
        raise ProjectsError(f"Generated SVG is invalid XML: {error}") from error
    if root.tag != f"{{{SVG_NS}}}svg":
        raise ProjectsError("Generated file is not an SVG.")
    try:
        width = float(root.get("width", "0"))
        height = float(root.get("height", "0"))
        view_box = [float(value) for value in root.get("viewBox", "").split()]
    except ValueError as error:
        raise ProjectsError("Generated SVG has invalid canvas dimensions.") from error
    if len(view_box) != 4 or view_box[2:] != [width, height]:
        raise ProjectsError("Generated SVG has transparent or mismatched canvas margins.")
    background = any(
        local_name(element) == "rect"
        and element.get("fill", "").lower() == "#000000"
        and float(element.get("width", "0")) >= width
        and float(element.get("height", "0")) >= height
        for element in list(root)
    ) or any(
        local_name(element) == "path"
        and element.get("fill", "").lower() == "#000000"
        and "Q" in element.get("d", "")
        for element in list(root)
    )
    if not background:
        raise ProjectsError("Generated SVG must have a full-canvas pure black background.")
    if any(
        local_name(element) in {"script", "foreignObject", "image", "a"}
        for element in root.iter()
    ):
        raise ProjectsError("SVG has external or executable content.")
    styles = "\n".join(
        element.text or ""
        for element in root.iter(f"{{{SVG_NS}}}style")
    )
    if "animation" in styles.lower() or "@keyframes" in styles:
        raise ProjectsError("Generated projects SVG must remain static.")
    if expected_card and not any(
        element.get("class") == "repo-card"
        for element in root.iter(f"{{{SVG_NS}}}g")
    ):
        raise ProjectsError("Generated card SVG is missing its repository card.")
    if expected_card:
        card_rect = next(
            (
                element
                for element in root.iter(f"{{{SVG_NS}}}rect")
                if element.get("stroke") == "#262626"
            ),
            None,
        )
        if card_rect is None or card_rect.get("fill") != "#000000":
            raise ProjectsError("Generated card lost its black fill or subtle border.")


def generate_header(reference: ET.Element) -> bytes:
    header = new_svg(860, 58, "0 0 860 58", "GitHub projects")
    direct = list(reference)

    background = next(
        (e for e in direct if local_name(e) == "rect" and e.get("fill") == "#000000"),
        None,
    )
    if background is None:
        raise ProjectsError("Reference SVG is missing its background.")
    background = copy.deepcopy(background)
    background.set("height", "58")
    background.attrib.pop("rx", None)
    header.append(background)

    title = next(
        (
            e for e in direct
            if local_name(e) == "text"
            and "projects" in "".join(e.itertext()).casefold()
        ),
        None,
    )
    if title is None:
        raise ProjectsError("Reference SVG is missing its projects heading.")
    header.append(copy.deepcopy(title))

    for element in direct:
        if (
            (local_name(element) == "rect" and element.get("x") == "744")
            or (local_name(element) == "circle" and element.get("cx") == "756")
            or (
                local_name(element) == "text"
                and "".join(element.itertext()).strip() == "AUTO SYNC"
            )
        ):
            header.append(copy.deepcopy(element))

    separator = next(
        (
            e for e in direct
            if local_name(e) == "line" and e.get("y1") == "50"
        ),
        None,
    )
    if separator is None:
        raise ProjectsError("Reference SVG is missing its section separator.")
    header.append(copy.deepcopy(separator))
    data = serialize_svg(header)
    validate_svg(data)
    return data


def generate_card(template: ET.Element, repository: dict) -> bytes:
    group = copy.deepcopy(template)
    group.attrib.pop("id", None)
    group.attrib.pop("style", None)

    card_rect = group.find(f"./{{{SVG_NS}}}rect")
    if card_rect is None:
        raise ProjectsError("Reference card is missing its background rectangle.")
    x = float(card_rect.get("x", "0"))
    y = float(card_rect.get("y", "0"))
    width = int(float(card_rect.get("width", "394")))
    height = int(float(card_rect.get("height", "84")))
    card_rect.set("fill", "#000000")

    text_nodes = group.findall(f"./{{{SVG_NS}}}text")
    if len(text_nodes) != 5:
        raise ProjectsError("Reference card text layout is malformed.")
    repo_name = fit_text(repository["name"], 40, "Unnamed repository")
    description = fit_text(repository.get("description"), 54, "No description")
    language = fit_text(repository.get("language"), 22, "Other")
    stars = str(repository["stargazers_count"])
    date_text = pushed_label(repository["pushed_at"])
    for node, value in zip(
        text_nodes,
        (repo_name, description, language, stars, date_text),
    ):
        node.text = value

    original_language = repository.get("language") or ""
    language_dot = group.find(f"./{{{SVG_NS}}}circle")
    if language_dot is not None:
        language_dot.set(
            "fill",
            LANGUAGE_COLORS.get(original_language, "#8A8A8A"),
        )

    language_node = text_nodes[2]
    stars_node = text_nodes[3]
    star_icon = next(
        (
            element for element in group.findall(f"./{{{SVG_NS}}}path")
            if "l1.3 2.6" in element.get("d", "")
        ),
        None,
    )
    if star_icon is None:
        raise ProjectsError("Reference card is missing its star icon.")
    language_x = float(language_node.get("x", "0"))
    desired_star_x = max(
        x + 108,
        language_x + len(language) * 5.8 + 14,
    )
    star_origin = re.match(r"M([\d.]+)", star_icon.get("d", ""))
    if star_origin is None:
        raise ProjectsError("Reference card star icon has invalid geometry.")
    old_star_x = float(star_origin.group(1))
    delta = desired_star_x - old_star_x
    star_icon.set("transform", f"translate({delta:g} 0)")
    stars_node.set("x", f"{desired_star_x + 8:g}")

    canvas_width = 430
    canvas_height = 90
    scale = 0.49 * 860 / width
    offset_x = (canvas_width - width * scale) / 2
    offset_y = (canvas_height - height * scale) / 2
    card_svg = new_svg(
        canvas_width,
        canvas_height,
        f"0 0 {canvas_width} {canvas_height}",
        f"{repository['full_name']} repository card",
    )
    ET.SubElement(
        card_svg,
        f"{{{SVG_NS}}}rect",
        {
            "x": "0",
            "y": "0",
            "width": str(canvas_width),
            "height": str(canvas_height),
            "fill": "#000000",
        },
    )
    group.set(
        "transform",
        f"translate({offset_x:g} {offset_y:g}) "
        f"scale({scale:g}) translate({-x:g} {-y:g})",
    )
    card_svg.append(group)
    data = serialize_svg(card_svg)
    validate_svg(data, expected_card=True)
    return data


def generate_footer(count: int) -> bytes:
    footer = new_svg(860, 22, "0 0 860 22", "View all repositories on GitHub")
    ET.SubElement(
        footer,
        f"{{{SVG_NS}}}rect",
        {
            "width": "860",
            "height": "22",
            "fill": "#000000",
        },
    )
    noun = "repository" if count == 1 else "repositories"
    summary = ET.SubElement(
        footer,
        f"{{{SVG_NS}}}text",
        {
            "x": "28",
            "y": "15.5",
            "font-family": "'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace",
            "font-size": "10",
            "fill": "#666666",
        },
    )
    summary.text = f"Showing {count} recently pushed public {noun}"
    label = ET.SubElement(
        footer,
        f"{{{SVG_NS}}}text",
        {
            "x": "424",
            "y": "15.5",
            "text-anchor": "middle",
            "font-family": "'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace",
            "font-size": "10",
            "fill": "#D4D4D4",
        },
    )
    label.text = "View all repositories"
    ET.SubElement(
        footer,
        f"{{{SVG_NS}}}path",
        {
            "d": "M492 12.5 H500 M496.5 9 L500 12.5 L496.5 16",
            "fill": "none",
            "stroke": "#8A8A8A",
            "stroke-width": "1.2",
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
        },
    )
    data = serialize_svg(footer)
    validate_svg(data)
    return data


class _AnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.urls.append(href)


def make_readme_block(repositories: list[dict]) -> str:
    elements = [
        '<img src="assets/projects/header.svg" width="100%" alt="GitHub projects" align="top"/>'
    ]
    for pair_start in range(0, len(repositories), 2):
        for index in range(pair_start, min(pair_start + 2, len(repositories))):
            repository = repositories[index]
            asset = f"assets/projects/project-{index + 1}.svg"
            href = html.escape(repository["html_url"], quote=True)
            alt = html.escape(f"{repository['full_name']} repository card", quote=True)
            elements.append(
                f'<a href="{href}"><img src="{asset}" width="50%" alt="{alt}" align="top"/></a>'
            )
    elements.extend(
        (
            f'<a href="{REPOSITORIES_URL}">{PROJECTS_FOOTER_IMAGE}</a>',
        )
    )
    return "".join(elements)


def update_readme(readme: str, block: str) -> str:
    start_count = readme.count(README_START)
    end_count = readme.count(README_END)
    if start_count != end_count or start_count > 1:
        raise ProjectsError("README dynamic project markers are duplicated or unpaired.")

    if start_count == 1:
        start = readme.index(README_START) + len(README_START)
        end = readme.index(README_END)
        if end < start:
            raise ProjectsError("README dynamic project markers are out of order.")
        suffix_start = end + len(README_END)
        suffix = readme[suffix_start:]
        if re.match(
            r'\s*(?=<img\b(?=[^>]*\bsrc=["\']assets/github-core\.svg["\']))',
            suffix,
        ):
            suffix = suffix.lstrip()
        return readme[:start] + "\n" + block + "\n" + README_END + suffix

    image = 'src="assets/projects.svg"'
    image_at = readme.find(image)
    if image_at < 0:
        raise ProjectsError("README has no existing projects SVG integration to migrate.")
    block_start = readme.rfind("<p", 0, image_at)
    block_end = readme.find("</p>", image_at)
    if block_start < 0 or block_end < 0:
        raise ProjectsError("README projects SVG integration is malformed.")
    block_end += len("</p>")

    trailing = readme[block_end:]
    separate_link = re.match(
        r'\s*<p\b[^>]*>\s*<a href="https://github\.com/rokith-dev\?tab=repositories">'
        r"View all repositories</a>\s*</p>",
        trailing,
    )
    if separate_link:
        block_end += separate_link.end()

    replacement = f"{README_START}\n{block}\n{README_END}"
    return readme[:block_start] + replacement + readme[block_end:]


def validate_readme(readme: str, repositories: list[dict]) -> None:
    if readme.count(README_START) != 1 or readme.count(README_END) != 1:
        raise ProjectsError("Generated README has invalid project markers.")
    start = readme.index(README_START) + len(README_START)
    end = readme.index(README_END)
    block = readme[start:end]
    collector = _AnchorCollector()
    collector.feed(block)
    expected = [repository["html_url"] for repository in repositories]
    expected.append(REPOSITORIES_URL)
    if collector.urls != expected:
        raise ProjectsError("Generated README hyperlinks do not match repository cards.")
    footer_link = f'<a href="{REPOSITORIES_URL}">{PROJECTS_FOOTER_IMAGE}</a>'
    if block.count(footer_link) != 1:
        raise ProjectsError("View all repositories must link to the Projects footer SVG.")
    if f'<a href="{REPOSITORIES_URL}">View all repositories</a>' in block:
        raise ProjectsError("README must not contain a standalone repositories link.")
    if "<table" in block.lower() or "<td" in block.lower():
        raise ProjectsError("Project cards must not use a table layout.")
    if block.count('width="50%"') != len(repositories):
        raise ProjectsError("Project card images must fill two black half-width columns.")
    expected_rows = (len(repositories) + 1) // 2
    for index in range(1, len(repositories) + 1):
        if block.count(f"assets/projects/project-{index}.svg") != 1:
            raise ProjectsError("README card images do not match the repository list.")
    if "assets/projects.svg" in block:
        raise ProjectsError("README still references the combined projects SVG.")


def prepare_outputs(repositories: list[dict]) -> tuple[dict[Path, bytes | None], str]:
    reference, templates = reference_structure()
    outputs: dict[Path, bytes | None] = {
        PROJECT_ASSETS / "header.svg": generate_header(reference),
        PROJECT_ASSETS / "footer.svg": generate_footer(len(repositories)),
    }
    for index, repository in enumerate(repositories, 1):
        outputs[PROJECT_ASSETS / f"project-{index}.svg"] = generate_card(
            templates[index - 1],
            repository,
        )
    for index in range(len(repositories) + 1, 7):
        outputs[PROJECT_ASSETS / f"project-{index}.svg"] = None
    outputs[ASSETS / "projects.svg"] = None

    if not README.is_file():
        raise ProjectsError(f"README was not found at {README}.")
    old_readme = README.read_text(encoding="utf-8")
    new_readme = update_readme(old_readme, make_readme_block(repositories))
    validate_readme(new_readme, repositories)
    outputs[README] = new_readme.encode("utf-8")
    return outputs, new_readme


def install_transactionally(outputs: dict[Path, bytes | None]) -> None:
    originals = {
        path: path.read_bytes() if path.is_file() else None
        for path in outputs
    }
    staged: dict[Path, Path] = {}
    replaced: list[Path] = []
    try:
        for path, content in outputs.items():
            if content is None:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
                staged[path] = Path(handle.name)
            if path.suffix.lower() == ".svg":
                validate_svg(content, expected_card=path.name.startswith("project-"))

        for path, content in outputs.items():
            if content is None:
                if path.exists():
                    path.unlink()
                    replaced.append(path)
            else:
                os.replace(staged[path], path)
                replaced.append(path)
        for path in staged.values():
            if path.exists():
                path.unlink()
    except (OSError, ProjectsError) as error:
        for path in reversed(replaced):
            original = originals[path]
            try:
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(original)
            except OSError as rollback_error:
                raise ProjectsError(
                    f"Asset update failed ({error}); rollback also failed "
                    f"for {path}: {rollback_error}"
                ) from error
        raise ProjectsError(f"Could not publish generated project assets: {error}") from error
    finally:
        for path in staged.values():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate clickable, dynamic GitHub project cards."
    )
    parser.add_argument(
        "--api-url",
        default=f"{API_ROOT}?per_page=100&type=owner&sort=pushed&direction=desc",
        help="GitHub repositories API URL.",
    )
    parser.add_argument(
        "--api-response",
        help="Local JSON file for deterministic API and failure tests.",
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    try:
        if arguments.api_response:
            with Path(arguments.api_response).open("r", encoding="utf-8") as source:
                data = json.load(source)
            if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
                raise ProjectsError("Local API response must contain repository objects.")
            repositories = select_repositories(data)
        else:
            repositories = fetch_repositories(arguments.api_url)

        outputs, _ = prepare_outputs(repositories)
        install_transactionally(outputs)
        print(
            f"Generated header, {len(repositories)} project card(s), footer, "
            "and marked README section."
        )
        return 0
    except (
        ProjectsError,
        json.JSONDecodeError,
        OSError,
        ValueError,
        TypeError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        print("Existing project assets and README section were preserved.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
