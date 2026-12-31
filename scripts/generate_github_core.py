from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time as time_module
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
REFERENCE = ASSETS / "github-core-reference.svg"
OUTPUT = ASSETS / "github-core.svg"
README = ROOT / "README.md"
OWNER = "rokith-dev"
GRAPHQL_URL = "https://api.github.com/graphql"
PROJECTS_END = "<!-- DYNAMIC-PROJECTS:END -->"
SVG_NS = "http://www.w3.org/2000/svg"
SVG_TOP_CROP = 8
SVG_HEIGHT = 424
LANGUAGE_BAR_X = 32.0
LANGUAGE_BAR_WIDTH = 796.0
ET.register_namespace("", SVG_NS)

USER_CREATED_QUERY = """
query($login: String!) {
  user(login: $login) { createdAt }
}
"""

CONTRIBUTIONS_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(
      from: $from
      to: $to
    ) {
      contributionCalendar {
        weeks {
          contributionDays { date contributionCount }
        }
      }
      hasAnyRestrictedContributions
    }
  }
}
"""

LANGUAGES_QUERY = """
query($login: String!, $after: String) {
  user(login: $login) {
    repositories(
      first: 25
      after: $after
      ownerAffiliations: [OWNER]
      privacy: PUBLIC
    ) {
      nodes {
        nameWithOwner
        isPrivate
        isFork
        languages(first: 100) {
          edges { size node { name color } }
        }
      }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""


class CoreError(RuntimeError):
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


def graphql_request(query: str, variables: dict) -> dict:
    token = (
        os.environ.get("GH_CORE_TOKEN", "").strip()
        or os.environ.get("GITHUB_TOKEN", "").strip()
    )
    if not token:
        raise CoreError(
            "GitHub GraphQL requires authentication. Set GITHUB_TOKEN locally; "
            "if GitHub Actions' built-in token lacks access, configure the "
            "GH_CORE_TOKEN repository secret."
        )

    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "rokith-dev-profile-github-core",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    result = None
    for attempt in range(1, MAX_API_ATTEMPTS + 1):
        request = Request(GRAPHQL_URL, data=payload, headers=headers, method="POST")
        try:
            with urlopen(request, timeout=30) as response:
                if getattr(response, "status", 200) != 200:
                    raise CoreError(
                        f"GitHub GraphQL returned HTTP status {response.status}."
                    )
                result = json.loads(response.read().decode("utf-8"))
                break
        except HTTPError as error:
            if attempt < MAX_API_ATTEMPTS and _is_retryable_http(error):
                time_module.sleep(
                    _retry_delay_seconds(attempt, error.headers.get("Retry-After"))
                )
                continue
            remaining = error.headers.get("X-RateLimit-Remaining")
            if error.code in (403, 429):
                raise CoreError(
                    "GitHub GraphQL rate or permission limit reached "
                    f"(HTTP {error.code}, remaining={remaining or 'unknown'}). "
                    "If the built-in token lacks access, configure GH_CORE_TOKEN."
                ) from error
            if error.code == 401:
                raise CoreError(
                    "GitHub GraphQL rejected authentication. Verify GITHUB_TOKEN "
                    "or configure/renew the GH_CORE_TOKEN repository secret."
                ) from error
            raise CoreError(
                f"GitHub GraphQL request failed with HTTP {error.code}."
            ) from error
        except (TimeoutError, OSError, URLError) as error:
            if attempt < MAX_API_ATTEMPTS:
                time_module.sleep(_retry_delay_seconds(attempt))
                continue
            raise CoreError(
                f"GitHub GraphQL network request failed ({type(error).__name__})."
            ) from error
        except json.JSONDecodeError as error:
            raise CoreError("GitHub GraphQL returned invalid JSON.") from error

    if not isinstance(result, dict):
        raise CoreError("GitHub GraphQL returned an invalid response.")
    errors = result.get("errors")
    if errors:
        messages = [
            item.get("message", "Unknown GraphQL error")
            for item in errors
            if isinstance(item, dict)
        ]
        raise CoreError(
            "GitHub GraphQL query failed: "
            + "; ".join(str(message) for message in messages)[:420]
            + " If the built-in token lacks access, configure GH_CORE_TOKEN."
        )
    data = result.get("data")
    if not isinstance(data, dict):
        raise CoreError("GitHub GraphQL response is missing its data object.")
    return data


def parse_api_date(value: object, field: str) -> date:
    if not isinstance(value, str):
        raise CoreError(f"GitHub GraphQL omitted a valid {field}.")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError as error:
        raise CoreError(f"GitHub GraphQL returned an invalid {field}.") from error


def account_created_date() -> date:
    data = graphql_request(USER_CREATED_QUERY, {"login": OWNER})
    user = data.get("user")
    if not isinstance(user, dict):
        raise CoreError(f"GitHub user {OWNER} was not found.")
    return parse_api_date(user.get("createdAt"), "account creation date")


def utc_datetime(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def fetch_contribution_calendar(now: datetime | None = None) -> tuple[date, date, dict[date, int]]:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise CoreError("Contribution calendar time must have a timezone.")
    current_time = current_time.astimezone(timezone.utc)
    today = current_time.date()
    created = account_created_date()
    if created > today:
        raise CoreError("GitHub account creation date is in the future.")

    daily_counts = {
        created + timedelta(days=offset): 0
        for offset in range((today - created).days + 1)
    }
    chunk_start = created
    while chunk_start <= today:
        chunk_end = min(chunk_start + timedelta(days=364), today)
        from_value = datetime.combine(chunk_start, time.min, timezone.utc)
        to_value = (
            current_time
            if chunk_end == today
            else datetime.combine(chunk_end, time.max, timezone.utc)
        )
        data = graphql_request(
            CONTRIBUTIONS_QUERY,
            {
                "login": OWNER,
                "from": utc_datetime(from_value),
                "to": utc_datetime(to_value),
            },
        )
        user = data.get("user")
        if not isinstance(user, dict):
            raise CoreError(f"GitHub user {OWNER} was not found.")
        collection = user.get("contributionsCollection")
        calendar = (
            collection.get("contributionCalendar")
            if isinstance(collection, dict)
            else None
        )
        has_restricted = (
            collection.get("hasAnyRestrictedContributions")
            if isinstance(collection, dict)
            else None
        )
        if not isinstance(has_restricted, bool):
            raise CoreError("GitHub GraphQL omitted restricted-contribution status.")
        if (
            has_restricted
            and not os.environ.get("GH_CORE_TOKEN", "").strip()
        ):
            raise CoreError(
                "GitHub reports restricted contribution activity, but the "
                "built-in token cannot read private contribution counts. Set "
                "the GH_CORE_TOKEN repository secret to a token with read:user."
            )
        weeks = calendar.get("weeks") if isinstance(calendar, dict) else None
        if not isinstance(weeks, list):
            raise CoreError("GitHub GraphQL returned an invalid contribution calendar.")

        observed: set[date] = set()
        for week in weeks:
            days = week.get("contributionDays") if isinstance(week, dict) else None
            if not isinstance(days, list):
                raise CoreError("GitHub GraphQL returned an invalid contribution week.")
            for item in days:
                if not isinstance(item, dict):
                    raise CoreError("GitHub GraphQL returned an invalid contribution day.")
                day = parse_api_date(item.get("date"), "contribution day")
                count = item.get("contributionCount")
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    raise CoreError("GitHub GraphQL returned an invalid contribution count.")
                if chunk_start <= day <= chunk_end:
                    if day in observed:
                        raise CoreError("GitHub GraphQL repeated a contribution day.")
                    observed.add(day)
                    daily_counts[day] = count

        expected = {
            chunk_start + timedelta(days=offset)
            for offset in range((chunk_end - chunk_start).days + 1)
        }
        if observed != expected:
            raise CoreError(
                "GitHub GraphQL contribution calendar did not cover the requested date range."
            )
        chunk_start = chunk_end + timedelta(days=1)

    return created, today, daily_counts


def calculate_statistics(
    daily_counts: dict[date, int], account_created: date, today: date
) -> dict:
    expected = {
        account_created + timedelta(days=offset)
        for offset in range((today - account_created).days + 1)
    }
    if account_created > today or set(daily_counts) != expected:
        raise CoreError("Contribution days do not cover the complete account date range.")
    if any(
        not isinstance(count, int) or isinstance(count, bool) or count < 0
        for count in daily_counts.values()
    ):
        raise CoreError("Contribution calendar contains an invalid count.")

    longest_count = 0
    longest_start: date | None = None
    longest_end: date | None = None
    active_start: date | None = None
    active_count = 0
    current_end = today if daily_counts[today] > 0 else today - timedelta(days=1)
    current_start: date | None = None
    current_count = 0

    day = account_created
    while day <= today:
        if daily_counts[day] > 0:
            if active_start is None:
                active_start = day
                active_count = 0
            active_count += 1
            if active_count > longest_count:
                longest_count = active_count
                longest_start = active_start
                longest_end = day
        else:
            active_start = None
            active_count = 0
        day += timedelta(days=1)

    if current_end >= account_created and daily_counts[current_end] > 0:
        current_start = current_end
        current_count = 1
        while (
            current_start > account_created
            and daily_counts[current_start - timedelta(days=1)] > 0
        ):
            current_start -= timedelta(days=1)
            current_count += 1

    return {
        "total_contributions": sum(daily_counts.values()),
        "current_streak": current_count,
        "current_start": current_start,
        "current_end": current_end if current_count else None,
        "longest_streak": longest_count,
        "longest_start": longest_start,
        "longest_end": longest_end,
        "account_created": account_created,
        "today": today,
    }


def calculate_language_distribution(
    totals: dict[str, int], colors: dict[str, str]
) -> list[dict]:
    nonzero = {name: size for name, size in totals.items() if size > 0}
    total_bytes = sum(nonzero.values())
    if total_bytes == 0:
        return []

    ordered = sorted(nonzero, key=lambda name: (-nonzero[name], name.casefold()))
    floors = {
        name: (nonzero[name] * 100) // total_bytes
        for name in ordered
    }
    remaining = 100 - sum(floors.values())
    remainders = sorted(
        ordered,
        key=lambda name: (-(nonzero[name] * 100 % total_bytes), ordered.index(name)),
    )
    for name in remainders[:remaining]:
        floors[name] += 1

    return [
        {
            "name": name,
            "bytes": nonzero[name],
            "total_bytes": total_bytes,
            "color": colors.get(name, "#737373"),
            "percentage": floors[name],
        }
        for name in ordered[:5]
    ]


def fetch_language_distribution() -> list[dict]:
    totals: dict[str, int] = {}
    colors: dict[str, str] = {}
    cursor: str | None = None
    seen_cursors: set[str] = set()

    while True:
        data = graphql_request(LANGUAGES_QUERY, {"login": OWNER, "after": cursor})
        user = data.get("user")
        if not isinstance(user, dict):
            raise CoreError(f"GitHub user {OWNER} was not found.")
        repositories = user.get("repositories")
        if not isinstance(repositories, dict):
            raise CoreError("GitHub GraphQL returned an invalid repository connection.")
        nodes = repositories.get("nodes")
        page_info = repositories.get("pageInfo")
        if not isinstance(nodes, list) or not isinstance(page_info, dict):
            raise CoreError("GitHub GraphQL returned an invalid repository page.")

        for repository in nodes:
            if not isinstance(repository, dict):
                raise CoreError("GitHub GraphQL returned an invalid repository.")
            full_name = repository.get("nameWithOwner")
            if (
                not isinstance(full_name, str)
                or full_name.partition("/")[0].casefold() != OWNER.casefold()
            ):
                raise CoreError("GitHub GraphQL returned a repository outside the account.")
            if (
                repository.get("isPrivate") is True
                or repository.get("isFork") is True
                or full_name.casefold() == f"{OWNER}/{OWNER}".casefold()
            ):
                continue
            if not isinstance(repository.get("isPrivate"), bool) or not isinstance(
                repository.get("isFork"), bool
            ):
                raise CoreError("GitHub GraphQL returned invalid repository visibility.")
            languages = repository.get("languages")
            edges = languages.get("edges") if isinstance(languages, dict) else None
            if not isinstance(edges, list):
                raise CoreError("GitHub GraphQL returned invalid repository languages.")
            for edge in edges:
                node = edge.get("node") if isinstance(edge, dict) else None
                name = node.get("name") if isinstance(node, dict) else None
                color = node.get("color") if isinstance(node, dict) else None
                size = edge.get("size") if isinstance(edge, dict) else None
                if not isinstance(name, str) or not name.strip():
                    raise CoreError("GitHub GraphQL returned a language without a name.")
                if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                    raise CoreError(f"GitHub GraphQL returned invalid byte data for {name}.")
                if color is not None and (
                    not isinstance(color, str)
                    or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color)
                ):
                    raise CoreError(f"GitHub GraphQL returned an invalid color for {name}.")
                totals[name] = totals.get(name, 0) + size
                if color:
                    previous = colors.get(name)
                    if previous is not None and previous.casefold() != color.casefold():
                        raise CoreError(
                            f"GitHub GraphQL returned inconsistent colors for {name}."
                        )
                    colors[name] = color

        has_next = page_info.get("hasNextPage")
        next_cursor = page_info.get("endCursor")
        if not isinstance(has_next, bool):
            raise CoreError("GitHub GraphQL returned invalid pagination metadata.")
        if not has_next:
            break
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            raise CoreError("GitHub GraphQL returned an invalid pagination cursor.")
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return calculate_language_distribution(totals, colors)


def format_date(value: date) -> str:
    return value.strftime("%b %d, %Y").replace(" 0", " ")


def format_range(start: date, end: date, *, present: bool = False) -> str:
    end_text = "Present" if present else format_date(end)
    return f"{format_date(start)} – {end_text}"


def display_day_count(value: int) -> str:
    return f"{value} Day" if value == 1 else f"{value} Days"


def set_text(element: ET.Element, value: str) -> None:
    for child in list(element):
        element.remove(child)
    element.text = value


def set_statistics(root: ET.Element, statistics: dict | None) -> None:
    text_nodes = list(root.iter(f"{{{SVG_NS}}}text"))
    if statistics is None:
        unavailable = ("N/A", "Live data unavailable")
        replacements = {
            "TOTAL CONTRIBUTIONS": unavailable,
            "LONGEST STREAK": unavailable,
            "CURRENT STREAK": unavailable,
        }
    else:
        replacements = {
            "TOTAL CONTRIBUTIONS": (
                f'{statistics["total_contributions"]:,}',
                format_range(statistics["account_created"], statistics["today"]),
            ),
            "LONGEST STREAK": (
                display_day_count(statistics["longest_streak"]),
                (
                    format_range(statistics["longest_start"], statistics["longest_end"])
                    if statistics["longest_start"]
                    else "No contributions"
                ),
            ),
            "CURRENT STREAK": (
                display_day_count(statistics["current_streak"]),
                (
                    format_range(
                        statistics["current_start"],
                        statistics["current_end"],
                        present=statistics["current_end"] == statistics["today"],
                    )
                    if statistics["current_start"]
                    else "No active streak"
                ),
            ),
        }
    for label, (value, date_label) in replacements.items():
        index = next(
            (
                position
                for position, node in enumerate(text_nodes)
                if "".join(node.itertext()).strip() == label
            ),
            None,
        )
        if index is None or index + 2 >= len(text_nodes):
            raise CoreError(f"Approved reference is missing the {label} panel.")
        set_text(text_nodes[index + 1], value)
        set_text(text_nodes[index + 2], date_label)


def fit_language_name(value: str, max_chars: int = 16) -> str:
    normalized = " ".join(value.split())
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 1].rstrip() + "…"


def set_languages(root: ET.Element, languages: list[dict] | None) -> None:
    bar = next(
        (
            element
            for element in root.iter(f"{{{SVG_NS}}}g")
            if element.get("clip-path") == "url(#lang-bar-clip)"
        ),
        None,
    )
    if bar is None:
        raise CoreError("Approved reference is missing the language distribution bar.")
    for child in list(bar):
        bar.remove(child)
    ET.SubElement(
        bar,
        f"{{{SVG_NS}}}rect",
        {
            "x": f"{LANGUAGE_BAR_X:g}",
            "y": "376",
            "width": f"{LANGUAGE_BAR_WIDTH:g}",
            "height": "7",
            "fill": "#111111",
        },
    )

    data_available = languages is not None
    languages = languages or []
    total_bytes = languages[0]["total_bytes"] if languages else 0
    position = LANGUAGE_BAR_X
    for language in languages:
        width = LANGUAGE_BAR_WIDTH * language["bytes"] / total_bytes
        if width <= 0:
            continue
        ET.SubElement(
            bar,
            f"{{{SVG_NS}}}rect",
            {
                "x": f"{position:.4f}",
                "y": "376",
                "width": f"{width:.4f}",
                "height": "7",
                "fill": language["color"],
            },
        )
        position += width

    for child in list(root):
        if (
            child.tag == f"{{{SVG_NS}}}circle"
            and child.get("cy") == "400"
        ) or (
            child.tag == f"{{{SVG_NS}}}text"
            and child.get("y") == "403"
        ):
            root.remove(child)

    if not languages:
        empty_label = ET.SubElement(
            root,
            f"{{{SVG_NS}}}text",
            {
                "x": "430",
                "y": "403",
                "text-anchor": "middle",
                "font-family": (
                    "'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, "
                    "'Liberation Mono', Menlo, monospace"
                ),
                "font-size": "10.5",
                "fill": "#737373",
            },
        )
        empty_label.text = (
            "No language data available"
            if data_available
            else "Live language data unavailable"
        )
        return

    slot_width = LANGUAGE_BAR_WIDTH / 5
    for index, language in enumerate(languages):
        offset = index * slot_width
        ET.SubElement(
            root,
            f"{{{SVG_NS}}}circle",
            {
                "cx": f"{LANGUAGE_BAR_X + offset + 3.5:.2f}",
                "cy": "400",
                "r": "3.5",
                "fill": language["color"],
            },
        )
        label = ET.SubElement(
            root,
            f"{{{SVG_NS}}}text",
            {
                "x": f"{LANGUAGE_BAR_X + offset + 13:.2f}",
                "y": "403",
                "font-family": (
                    "'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, "
                    "'Liberation Mono', Menlo, monospace"
                ),
                "font-size": "10.5",
            },
        )
        name_span = ET.SubElement(
            label, f"{{{SVG_NS}}}tspan", {"fill": "#D4D4D4"}
        )
        name_span.text = fit_language_name(language["name"])
        percent_span = ET.SubElement(
            label, f"{{{SVG_NS}}}tspan", {"fill": "#737373", "dx": "6"}
        )
        percent_span.text = f'{language["percentage"]}%'


def add_animations(root: ET.Element) -> None:
    style = ET.Element(f"{{{SVG_NS}}}style")
    style.text = """
      @keyframes signal-travel {
        0% { stroke-dashoffset: 0; opacity: 0; }
        8% { opacity: 0.72; }
        72% { opacity: 0.5; }
        100% { stroke-dashoffset: -122; opacity: 0; }
      }
      @keyframes core-illumination {
        0%, 100% { stroke: #333333; }
        50% { stroke: #4a4a4a; }
      }
      .signal-pulse {
        stroke: #F5F5F5;
        stroke-width: 1.5;
        stroke-dasharray: 2 120;
        stroke-linecap: round;
        opacity: 0;
        animation: signal-travel 3.2s linear infinite;
      }
      .processor-border {
        animation: core-illumination 4.8s ease-in-out infinite;
      }
      @media (prefers-reduced-motion: reduce) {
        .signal-pulse, .processor-border { animation: none; }
        .signal-pulse { opacity: 0; }
      }
    """
    root.insert(1, style)

    traces = {
        "M361 138 H248": 0.0,
        "M361 114 H322 L308 124 H248": 0.45,
        "M361 162 H322 L308 152 H248": 0.9,
        "M499 138 H612": 1.35,
        "M499 114 H538 L552 124 H612": 1.8,
        "M499 162 H538 L552 152 H612": 2.25,
        "M430 207 V238": 2.7,
        "M406 207 V218 L414 226 V238": 3.15,
        "M454 207 V218 L446 226 V238": 3.6,
    }
    for element in list(root):
        if element.tag == f"{{{SVG_NS}}}path" and element.get("d") in traces:
            pulse = ET.Element(
                f"{{{SVG_NS}}}path",
                {
                    "d": element.get("d", ""),
                    "fill": "none",
                    "class": "signal-pulse",
                    "style": f"animation-delay:{traces[element.get('d', '')]}s",
                },
            )
            root.insert(list(root).index(element) + 1, pulse)

    processor = next(
        (
            element
            for element in root.findall(f"./{{{SVG_NS}}}rect")
            if element.get("x") == "368"
            and element.get("y") == "76"
            and element.get("width") == "124"
        ),
        None,
    )
    if processor is None:
        raise CoreError("Approved reference is missing the central processor.")
    processor.set("class", "processor-border")


def serialize_svg(root: ET.Element) -> bytes:
    from io import BytesIO

    stream = BytesIO()
    ET.ElementTree(root).write(
        stream,
        encoding="utf-8",
        xml_declaration=True,
        short_empty_elements=True,
    )
    return stream.getvalue()


def approximate_text_box(element: ET.Element) -> tuple[float, float, float, float]:
    try:
        x = float(element.get("x", "0"))
        y = float(element.get("y", "0"))
        font_size = float(element.get("font-size", "16"))
        letter_spacing = float(element.get("letter-spacing", "0"))
        extra_spacing = sum(
            float(child.get("dx", "0"))
            for child in element.iter()
            if child is not element
        )
    except ValueError as error:
        raise CoreError("Generated SVG contains invalid text geometry.") from error
    content = "".join(element.itertext())
    width = max(
        0.0,
        len(content) * font_size * 0.62
        + max(0, len(content) - 1) * letter_spacing
        + extra_spacing,
    )
    anchor = element.get("text-anchor", "start")
    left = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
    return left, y - font_size * 0.9, left + width, y + font_size * 0.25


def validate_svg(svg_bytes: bytes) -> ET.Element:
    try:
        root = ET.fromstring(svg_bytes)
    except ET.ParseError as error:
        raise CoreError(f"Generated GitHub Core SVG is invalid XML: {error}") from error
    if root.tag != f"{{{SVG_NS}}}svg":
        raise CoreError("Generated GitHub Core file is not SVG.")
    if (root.get("width"), root.get("height"), root.get("viewBox")) != (
        "860",
        str(SVG_HEIGHT),
        f"0 {SVG_TOP_CROP} 860 {SVG_HEIGHT}",
    ):
        raise CoreError("Generated GitHub Core SVG has unexpected dimensions.")
    background = root.find(f"./{{{SVG_NS}}}rect")
    if (
        background is None
        or background.get("width") != "860"
        or background.get("height") != "432"
        or background.get("x", "0") != "0"
        or background.get("y", "0") != "0"
        or background.get("fill") != "#000000"
    ):
        raise CoreError("Generated GitHub Core SVG must retain its black canvas.")
    if any(
        element.tag.rsplit("}", 1)[-1] in {"script", "foreignObject", "image"}
        for element in root.iter()
    ):
        raise CoreError("Generated GitHub Core SVG contains unsupported elements.")
    text_boxes = []
    for element in root.iter(f"{{{SVG_NS}}}text"):
        left, top, right, bottom = approximate_text_box(element)
        if (
            left < 0
            or top < SVG_TOP_CROP
            or right > 860
            or bottom > SVG_TOP_CROP + SVG_HEIGHT
        ):
            raise CoreError("Generated SVG text is clipped by the canvas.")
        if element.get("y") is None:
            raise CoreError("Generated SVG text is missing its vertical position.")
        text_boxes.append((element, left, top, right, bottom))
    for index, (_, left, top, right, bottom) in enumerate(text_boxes):
        for _, other_left, other_top, other_right, other_bottom in text_boxes[index + 1 :]:
            if (
                left < other_right
                and right > other_left
                and top < other_bottom
                and bottom > other_top
            ):
                raise CoreError("Generated SVG text elements overlap.")
    if sum(
        1
        for element in root.iter(f"{{{SVG_NS}}}text")
        if "".join(element.itertext()).strip() == "MOST USED LANGUAGES"
    ) != 1:
        raise CoreError("Generated SVG is missing its language section.")
    return root


def generate_svg(
    statistics: dict | None, languages: list[dict] | None
) -> bytes:
    try:
        root = ET.parse(REFERENCE).getroot()
    except (ET.ParseError, OSError) as error:
        raise CoreError(f"Could not read the approved GitHub Core reference: {error}") from error
    if (root.get("width"), root.get("height")) != ("860", "432"):
        raise CoreError("Approved GitHub Core reference must be 860 by 432 pixels.")
    root.set("height", str(SVG_HEIGHT))
    root.set("viewBox", f"0 {SVG_TOP_CROP} 860 {SVG_HEIGHT}")
    set_statistics(root, statistics)
    set_languages(root, languages)
    status = "live" if statistics is not None and languages is not None else "preview-unavailable"
    root.set(
        "aria-label",
        (
            "rokith-dev GitHub statistics circuit board"
            if status == "live"
            else "GitHub Core preview; live data unavailable"
        ),
    )
    metadata = ET.Element(
        f"{{{SVG_NS}}}metadata",
        {"id": "github-core-data-status"},
    )
    metadata.text = status
    root.insert(1, metadata)
    add_animations(root)
    result = serialize_svg(root)
    validate_svg(result)
    return result


def readme_image_tag() -> str:
    return (
        '<img src="assets/github-core.svg" width="100%" '
        'alt="Dynamic GitHub core statistics and language distribution" align="top"/>'
    )


def update_readme(readme: str) -> str:
    if readme.count(PROJECTS_END) != 1:
        raise CoreError("README must contain exactly one Dynamic Projects end marker.")
    image_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/github-core\.svg["\'])[^>]*/?>'
    )
    matches = list(image_pattern.finditer(readme))
    if len(matches) > 1:
        raise CoreError("README contains duplicate GitHub Core images.")
    if matches:
        match = matches[0]
        marker_end = readme.index(PROJECTS_END) + len(PROJECTS_END)
        if match.start() < marker_end:
            raise CoreError("GitHub Core image must follow the Dynamic Projects section.")
        if readme[marker_end : match.start()].strip():
            raise CoreError(
                "Only whitespace may separate the Projects marker and GitHub Core image."
            )
        return readme[:marker_end] + readme_image_tag() + readme[match.end() :]

    marker_end = readme.index(PROJECTS_END) + len(PROJECTS_END)
    return readme[:marker_end] + readme_image_tag() + readme[marker_end:]


def validate_readme(readme: str) -> None:
    image_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/github-core\.svg["\'])[^>]*/?>'
    )
    matches = list(image_pattern.finditer(readme))
    if len(matches) != 1:
        raise CoreError("README must integrate exactly one GitHub Core image.")
    marker_end = readme.index(PROJECTS_END) + len(PROJECTS_END)
    if matches[0].start() != marker_end:
        raise CoreError(
            "GitHub Core image must immediately follow the Dynamic Projects marker."
        )
    if "</div>" not in readme[readme.index(PROJECTS_END) :]:
        raise CoreError("GitHub Core image is not inside the centered profile section.")


def install_transactionally(outputs: dict[Path, bytes]) -> None:
    staged: dict[Path, Path] = {}
    original = {
        destination: destination.read_bytes() if destination.exists() else None
        for destination in outputs
    }
    replaced: list[Path] = []
    try:
        for destination, content in outputs.items():
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=f".{destination.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary.write(content)
                staged[destination] = Path(temporary.name)
        for destination, temporary in staged.items():
            os.replace(temporary, destination)
            replaced.append(destination)
    except OSError as error:
        rollback_errors: list[str] = []
        for destination in reversed(replaced):
            previous = original[destination]
            try:
                if previous is None:
                    destination.unlink(missing_ok=True)
                else:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        dir=destination.parent,
                        prefix=f".{destination.name}.rollback.",
                        suffix=".tmp",
                        delete=False,
                    ) as backup:
                        backup.write(previous)
                    os.replace(backup.name, destination)
            except OSError as rollback_error:
                rollback_errors.append(
                    f"{destination}: {rollback_error}"
                )
        message = f"Could not safely install generated files: {error}"
        if rollback_errors:
            message += "; rollback failed for " + "; ".join(rollback_errors)
        raise CoreError(message) from error
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)


def fetch_live_data() -> tuple[dict, list[dict]]:
    created, today, daily = fetch_contribution_calendar()
    statistics = calculate_statistics(daily, created, today)
    languages = fetch_language_distribution()
    return statistics, languages


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Generate dynamic GitHub Core statistics.")
    parser.add_argument(
        "--require-live",
        action="store_true",
        help="Fail without changing files if live GitHub data cannot be retrieved.",
    )
    args = parser.parse_args(argv)
    statistics: dict | None
    languages: list[dict] | None
    unavailable_reason: str | None = None
    try:
        try:
            statistics, languages = fetch_live_data()
        except (CoreError, OSError) as error:
            if args.require_live:
                raise CoreError(f"Live GitHub data retrieval failed: {error}") from error
            if OUTPUT.exists():
                raise CoreError(
                    f"Live GitHub data retrieval failed; existing SVG preserved: {error}"
                ) from error
            statistics = None
            languages = None
            unavailable_reason = str(error)

        svg = generate_svg(statistics, languages)
        readme = README.read_text(encoding="utf-8")
        updated_readme = update_readme(readme)
        validate_readme(updated_readme)
        install_transactionally(
            {
                OUTPUT: svg,
                README: updated_readme.encode("utf-8"),
            }
        )
    except (CoreError, OSError) as error:
        print(f"GitHub Core update failed: {error}", file=sys.stderr)
        return 1

    if statistics is None or languages is None:
        print(
            "Generated clearly labeled unavailable-data preview; "
            f"live retrieval reason: {unavailable_reason or 'unknown'}"
        )
    else:
        print(
            "Generated live GitHub Core: "
            f'{statistics["total_contributions"]:,} contributions, '
            f'{statistics["current_streak"]}-day current streak, '
            f'{statistics["longest_streak"]}-day longest streak, '
            f"{len(languages)} displayed languages."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
