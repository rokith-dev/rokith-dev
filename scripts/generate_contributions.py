from __future__ import annotations

import argparse
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
ASSETS = ROOT / "assets"
REFERENCE = ASSETS / "contribution-reference.svg"
OUTPUT = ASSETS / "contributions.svg"
README = ROOT / "README.md"
OWNER = "rokith-dev"
SVG_NS = "http://www.w3.org/2000/svg"
CORE_IMAGE_SOURCE = 'src="assets/github-core.svg"'
CONTRIBUTIONS_IMAGE_TAG = (
    '<img src="assets/contributions.svg" width="100%" '
    'alt="Animated monochrome contribution grid and snake" align="top"/>'
)
GRID_COLUMNS = 53
GRID_ROWS = 7
GRID_ORIGIN_X = 34.75
GRID_ORIGIN_Y = 44.0
GRID_STEP_X = 15.0
GRID_STEP_Y = 14.0
CELL_SIZE = 10.5
CELL_CENTER_OFFSET = CELL_SIZE / 2.0
SNAKE_PATH_LENGTH = 1000.0
SNAKE_ENTRY_X = 26.0
SNAKE_EXIT_X = 838.0
SNAKE_BODY_LENGTH = 84.0
CORNER_RADIUS = 5.0
PALETTE = ("#151515", "#262626", "#454545", "#737373", "#A3A3A3")
LEVEL_INDEX = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}
ET.register_namespace("", SVG_NS)
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import generate_github_core as github_core


CONTRIBUTIONS_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(
      from: $from
      to: $to
    ) {
      hasAnyRestrictedContributions
      contributionCalendar {
        weeks {
          contributionDays { date contributionCount contributionLevel }
        }
      }
    }
  }
}
"""


class ContributionsError(github_core.CoreError):
    pass


@dataclass(frozen=True)
class ContributionDay:
    count: int
    level: str


@dataclass(frozen=True)
class GridCell:
    column: int
    row: int
    day: date
    count: int
    level: str


def grid_start_date(today: date) -> date:
    days_since_sunday = (today.weekday() + 1) % 7
    current_week = today - timedelta(days=days_since_sunday)
    return current_week - timedelta(weeks=GRID_COLUMNS - 1)


def _contribution_level(value: object, count: int) -> str:
    if not isinstance(value, str) or value not in LEVEL_INDEX:
        raise ContributionsError("GitHub returned an unknown contribution level.")
    if (count == 0) != (value == "NONE"):
        raise ContributionsError("GitHub returned inconsistent contribution data.")
    return value


def fetch_contributions(
    now: datetime | None = None,
) -> tuple[date, date, dict[date, ContributionDay]]:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ContributionsError("Contribution calendar time must have a timezone.")
    current_time = current_time.astimezone(timezone.utc)
    today = current_time.date()
    grid_start = grid_start_date(today)
    created = github_core.account_created_date()
    if created > today:
        raise ContributionsError("GitHub account creation date is in the future.")

    query_start = max(grid_start, created)
    daily: dict[date, ContributionDay] = {}
    chunk_start = query_start
    while chunk_start <= today:
        chunk_end = min(chunk_start + timedelta(days=364), today)
        from_value = datetime.combine(chunk_start, time.min, timezone.utc)
        to_value = (
            current_time
            if chunk_end == today
            else datetime.combine(chunk_end, time.max, timezone.utc)
        )
        data = github_core.graphql_request(
            CONTRIBUTIONS_QUERY,
            {
                "login": OWNER,
                "from": github_core.utc_datetime(from_value),
                "to": github_core.utc_datetime(to_value),
            },
        )
        user = data.get("user")
        if not isinstance(user, dict):
            raise ContributionsError(f"GitHub user {OWNER} was not found.")
        collection = user.get("contributionsCollection")
        if not isinstance(collection, dict):
            raise ContributionsError("GitHub omitted the contribution collection.")
        has_restricted = collection.get("hasAnyRestrictedContributions")
        if not isinstance(has_restricted, bool):
            raise ContributionsError("GitHub omitted restricted-contribution status.")
        if has_restricted and not os.environ.get("GH_CORE_TOKEN", "").strip():
            raise ContributionsError(
                "GitHub reports restricted contribution activity. Configure "
                "GH_CORE_TOKEN with read:user access to include it."
            )
        calendar = collection.get("contributionCalendar")
        weeks = calendar.get("weeks") if isinstance(calendar, dict) else None
        if not isinstance(weeks, list):
            raise ContributionsError("GitHub returned an invalid contribution calendar.")

        observed: set[date] = set()
        for week in weeks:
            days = week.get("contributionDays") if isinstance(week, dict) else None
            if not isinstance(days, list):
                raise ContributionsError("GitHub returned an invalid contribution week.")
            for item in days:
                if not isinstance(item, dict):
                    raise ContributionsError("GitHub returned an invalid contribution day.")
                day = github_core.parse_api_date(item.get("date"), "contribution day")
                count = item.get("contributionCount")
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    raise ContributionsError("GitHub returned an invalid contribution count.")
                level = _contribution_level(item.get("contributionLevel"), count)
                if chunk_start <= day <= chunk_end:
                    if day in observed:
                        raise ContributionsError("GitHub repeated a contribution day.")
                    observed.add(day)
                    daily[day] = ContributionDay(count, level)

        expected = {
            chunk_start + timedelta(days=offset)
            for offset in range((chunk_end - chunk_start).days + 1)
        }
        if observed != expected:
            raise ContributionsError(
                "GitHub contribution calendar did not cover the requested date range."
            )
        chunk_start = chunk_end + timedelta(days=1)

    return grid_start, today, daily


def build_grid(
    daily: dict[date, ContributionDay],
    grid_start: date,
    today: date,
) -> list[GridCell]:
    if grid_start.weekday() != 6:
        raise ContributionsError("Contribution grid must start on a Sunday.")
    cells = []
    for row in range(GRID_ROWS):
        for column in range(GRID_COLUMNS):
            day = grid_start + timedelta(days=column * GRID_ROWS + row)
            contribution = daily.get(day, ContributionDay(0, "NONE"))
            if day > today:
                contribution = ContributionDay(0, "NONE")
            if (
                not isinstance(contribution.count, int)
                or isinstance(contribution.count, bool)
                or contribution.count < 0
            ):
                raise ContributionsError("Contribution grid contains an invalid count.")
            if contribution.level not in LEVEL_INDEX:
                raise ContributionsError("Contribution grid contains an invalid level.")
            if (contribution.count == 0) != (contribution.level == "NONE"):
                raise ContributionsError("Contribution grid contains inconsistent data.")
            cells.append(
                GridCell(
                    column=column,
                    row=row,
                    day=day,
                    count=contribution.count,
                    level=contribution.level,
                )
            )
    return cells


def _grid_groups(root: ET.Element) -> tuple[ET.Element, ET.Element, ET.Element]:
    groups = [
        child
        for child in list(root)
        if child.tag == f"{{{SVG_NS}}}g"
    ]
    base_grid = next(
        (
            group
            for group in groups
            if len(list(group)) == GRID_COLUMNS * GRID_ROWS
            and all(child.tag == f"{{{SVG_NS}}}rect" for child in list(group))
        ),
        None,
    )
    snake = next(
        (
            group
            for group in groups
            if group.find(f".//{{{SVG_NS}}}animateMotion") is not None
        ),
        None,
    )
    remaining = [group for group in groups if group is not base_grid and group is not snake]
    if base_grid is None or snake is None or len(remaining) != 1:
        raise ContributionsError("Approved reference is missing its grid or snake.")
    activity_grid = remaining[0]
    return base_grid, activity_grid, snake


def _cell_center(column: int, row: int) -> tuple[float, float]:
    return (
        GRID_ORIGIN_X + column * GRID_STEP_X + CELL_CENTER_OFFSET,
        GRID_ORIGIN_Y + row * GRID_STEP_Y + CELL_CENTER_OFFSET,
    )


def _bfs_shortest_path(
    start: tuple[int, int],
    targets: set[tuple[int, int]],
) -> list[tuple[int, int]]:
    if start in targets:
        return [start]
    queue: deque[tuple[int, int]] = deque([start])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    directions = ((1, 0), (-1, 0), (0, 1), (0, -1))
    best_target: tuple[int, int] | None = None
    best_distance: int | None = None
    distances: dict[tuple[int, int], int] = {start: 0}

    while queue:
        col, row = queue.popleft()
        dist = distances[(col, row)]
        if best_distance is not None and dist > best_distance:
            break
        if (col, row) in targets:
            if (
                best_target is None
                or dist < best_distance  # type: ignore[operator]
                or (dist == best_distance and (row, col) < (best_target[1], best_target[0]))
            ):
                best_target = (col, row)
                best_distance = dist
            continue
        for dc, dr in directions:
            nc, nr = col + dc, row + dr
            if not (0 <= nc < GRID_COLUMNS and 0 <= nr < GRID_ROWS):
                continue
            nxt = (nc, nr)
            if nxt in parent:
                continue
            parent[nxt] = (col, row)
            distances[nxt] = dist + 1
            queue.append(nxt)

    if best_target is None:
        raise ContributionsError("Could not find a valid path to an occupied cell.")
    path: list[tuple[int, int]] = []
    node: tuple[int, int] | None = best_target
    while node is not None:
        path.append(node)
        node = parent[node]
    path.reverse()
    return path


def plan_snake_waypoints(
    occupied: set[tuple[int, int]],
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    """Return orthogonal 4-neighbor grid waypoints visiting every occupied cell."""
    for col, row in occupied:
        if not (0 <= col < GRID_COLUMNS and 0 <= row < GRID_ROWS):
            raise ContributionsError("Occupied contribution cell is outside the grid.")

    if not occupied:
        waypoints = [(col, 0) for col in range(GRID_COLUMNS)]
        return waypoints, {}

    current = (0, 0)
    remaining = set(occupied)
    waypoints: list[tuple[int, int]] = [current]
    first_visit_index: dict[tuple[int, int], int] = {}

    if current in remaining:
        remaining.remove(current)
        first_visit_index[current] = 0

    while remaining:
        segment = _bfs_shortest_path(current, remaining)
        for step in segment[1:]:
            waypoints.append(step)
            if step in remaining:
                remaining.remove(step)
                first_visit_index[step] = len(waypoints) - 1
        current = segment[-1]

    # Exit cleanly to the right edge without a 180-degree reversal.
    exit_col = GRID_COLUMNS - 1
    if len(waypoints) >= 2 and current[0] < exit_col:
        prev_col = waypoints[-2][0]
        if prev_col > current[0]:
            next_row = current[1] + 1 if current[1] < GRID_ROWS - 1 else current[1] - 1
            current = (current[0], next_row)
            waypoints.append(current)
    while current[0] < exit_col:
        current = (current[0] + 1, current[1])
        waypoints.append(current)

    return waypoints, first_visit_index


def _quad_bezier_length(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    steps: int = 16,
) -> float:
    length = 0.0
    prev = p0
    for index in range(1, steps + 1):
        t = index / steps
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2.0 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2.0 * mt * t * p1[1] + t * t * p2[1]
        length += math.hypot(x - prev[0], y - prev[1])
        prev = (x, y)
    return length


def build_snake_animation(
    occupied: set[tuple[int, int]],
) -> tuple[str, float, str, dict[tuple[int, int], float]]:
    """Build the snake path and exact occupied-cell arrival fractions."""
    waypoints, first_visit = plan_snake_waypoints(occupied)

    first_y = _cell_center(*waypoints[0])[1]
    last_y = _cell_center(*waypoints[-1])[1]
    raw_points: list[tuple[float, float]] = [(SNAKE_ENTRY_X, first_y)]
    raw_points.extend(_cell_center(col, row) for col, row in waypoints)
    raw_points.append((SNAKE_EXIT_X, last_y))
    occupied_waypoints = {
        waypoint_index + 1: cell
        for cell, waypoint_index in first_visit.items()
    }

    commands: list[str] = [f"M {raw_points[0][0]:.2f} {raw_points[0][1]:.2f}"]
    pos = raw_points[0]
    rounded_length = 0.0
    hit_distances: dict[tuple[int, int], float] = {}
    for index in range(1, len(raw_points) - 1):
        prev_pt, cur_pt, next_pt = raw_points[index - 1 : index + 2]
        dx_in, dy_in = cur_pt[0] - prev_pt[0], cur_pt[1] - prev_pt[1]
        dx_out, dy_out = next_pt[0] - cur_pt[0], next_pt[1] - cur_pt[1]
        is_corner = not (
            (dx_in == 0.0 and dx_out == 0.0)
            or (dy_in == 0.0 and dy_out == 0.0)
        )

        if is_corner and index not in occupied_waypoints:
            len_in = math.hypot(dx_in, dy_in)
            len_out = math.hypot(dx_out, dy_out)
            radius = min(CORNER_RADIUS, len_in / 2.0, len_out / 2.0)
            if radius > 0.01:
                p_start = (
                    cur_pt[0] - dx_in / len_in * radius,
                    cur_pt[1] - dy_in / len_in * radius,
                )
                p_end = (
                    cur_pt[0] + dx_out / len_out * radius,
                    cur_pt[1] + dy_out / len_out * radius,
                )
                commands.append(f"L {p_start[0]:.2f} {p_start[1]:.2f}")
                rounded_length += math.hypot(
                    p_start[0] - pos[0],
                    p_start[1] - pos[1],
                )
                commands.append(
                    f"Q {cur_pt[0]:.2f} {cur_pt[1]:.2f} "
                    f"{p_end[0]:.2f} {p_end[1]:.2f}"
                )
                rounded_length += _quad_bezier_length(p_start, cur_pt, p_end)
                pos = p_end
                continue

        commands.append(f"L {cur_pt[0]:.2f} {cur_pt[1]:.2f}")
        rounded_length += math.hypot(cur_pt[0] - pos[0], cur_pt[1] - pos[1])
        pos = cur_pt
        cell = occupied_waypoints.get(index)
        if cell is not None:
            hit_distances[cell] = rounded_length

    last_pt = raw_points[-1]
    commands.append(f"L {last_pt[0]:.2f} {last_pt[1]:.2f}")
    rounded_length += math.hypot(last_pt[0] - pos[0], last_pt[1] - pos[1])
    path_d = " ".join(commands)

    if rounded_length <= 0 or set(hit_distances) != occupied:
        raise ContributionsError("Snake path did not measure every occupied cell.")
    hit_fractions = {
        cell: distance / rounded_length
        for cell, distance in hit_distances.items()
    }

    duration_s = round(max(12.0, min(32.0, rounded_length / 85.0)), 1)
    duration = f"{duration_s:.1f}s"
    return path_d, rounded_length, duration, hit_fractions


def _overlay_key_times(hit_fraction: float) -> str:
    hit = round(hit_fraction, 6)
    fade_end = round(min(0.999999, hit + 0.003), 6)
    if hit <= 0.0 or fade_end <= hit or hit >= 1.0:
        raise ContributionsError("Contribution cell hit time is outside the animation cycle.")
    return f"0;{hit:.6f};{fade_end:.6f};1"


def _metadata(root: ET.Element, status: str) -> None:
    for node in list(root):
        if node.tag == f"{{{SVG_NS}}}metadata" and node.get("id") == "contribution-data-status":
            root.remove(node)
    element = ET.Element(
        f"{{{SVG_NS}}}metadata",
        {"id": "contribution-data-status"},
    )
    element.text = status
    root.insert(1, element)


def generate_svg(
    daily: dict[date, ContributionDay] | None,
    today: date,
    grid_start: date | None = None,
) -> bytes:
    try:
        root = ET.parse(REFERENCE).getroot()
    except (ET.ParseError, OSError) as error:
        raise ContributionsError(f"Could not read the approved reference SVG: {error}") from error
    if (
        root.get("width"),
        root.get("height"),
        root.get("viewBox"),
    ) != ("860", "150", "0 0 860 150"):
        raise ContributionsError("Approved contribution reference must be 860 by 150 pixels.")

    base_grid, activity_grid, snake = _grid_groups(root)
    start = grid_start or grid_start_date(today)
    cells = build_grid(daily or {}, start, today)
    cell_by_position = {(cell.row, cell.column): cell for cell in cells}
    occupied = {(cell.column, cell.row) for cell in cells if cell.count > 0}
    path_d, total_length, duration, hit_fractions = build_snake_animation(occupied)
    template_cells = list(base_grid)
    if len(template_cells) != GRID_COLUMNS * GRID_ROWS:
        raise ContributionsError("Approved reference must contain exactly 371 grid cells.")

    for template in template_cells:
        try:
            column = round((float(template.get("x", "")) - GRID_ORIGIN_X) / GRID_STEP_X)
            row = round((float(template.get("y", "")) - GRID_ORIGIN_Y) / GRID_STEP_Y)
        except ValueError as error:
            raise ContributionsError("Approved grid contains invalid cell coordinates.") from error
        cell = cell_by_position.get((row, column))
        if cell is None:
            raise ContributionsError("Approved grid contains a missing or duplicate cell.")
        # Base grid is always the empty-cell color so consumed overlays reveal empty cells.
        template.set("fill", PALETTE[0])

    for child in list(activity_grid):
        activity_grid.remove(child)
    for template in template_cells:
        column = round((float(template.get("x", "")) - GRID_ORIGIN_X) / GRID_STEP_X)
        row = round((float(template.get("y", "")) - GRID_ORIGIN_Y) / GRID_STEP_Y)
        cell = cell_by_position[(row, column)]
        if cell.count == 0:
            continue
        overlay = ET.SubElement(
            activity_grid,
            f"{{{SVG_NS}}}rect",
            {**template.attrib, "fill": PALETTE[LEVEL_INDEX[cell.level]]},
        )
        ET.SubElement(
            overlay,
            f"{{{SVG_NS}}}animate",
            {
                "attributeName": "opacity",
                "values": "1;1;0;0",
                "keyTimes": _overlay_key_times(hit_fractions[(column, row)]),
                "dur": duration,
                "repeatCount": "indefinite",
            },
        )

    # Update snake path using normalized pathLength so stroke-dashoffset and
    # animateMotion share the browser's exact arc-length parameterization.
    snake_path = next(
        (
            node
            for node in snake.iter(f"{{{SVG_NS}}}path")
            if node.find(f"{{{SVG_NS}}}animate") is not None
        ),
        None,
    )
    head_motion = snake.find(f".//{{{SVG_NS}}}animateMotion")
    if snake_path is None or head_motion is None:
        raise ContributionsError("Approved reference is missing snake animation elements.")
    norm_body = SNAKE_BODY_LENGTH / total_length * SNAKE_PATH_LENGTH
    dash_gap = SNAKE_PATH_LENGTH + 200.0
    snake_path.set("d", path_d)
    snake_path.set("pathLength", f"{SNAKE_PATH_LENGTH:g}")
    snake_path.set("stroke-dasharray", f"{norm_body:.4f} {dash_gap:.1f}")
    snake_path.set("stroke-dashoffset", f"{norm_body:.4f}")
    snake_animation = snake_path.find(f"{{{SVG_NS}}}animate")
    assert snake_animation is not None
    snake_animation.set("from", f"{norm_body:.4f}")
    snake_animation.set("to", f"{norm_body - SNAKE_PATH_LENGTH:.4f}")
    snake_animation.set("dur", duration)
    snake_animation.set("repeatCount", "indefinite")
    head_motion.set("path", path_d)
    head_motion.set("dur", duration)
    head_motion.set("rotate", "auto")
    head_motion.set("repeatCount", "indefinite")

    preview = daily is None
    if preview:
        root.set(
            "aria-label",
            "Contribution snake design preview; live data unavailable",
        )
        status = "preview-live-data-unavailable"
        preview_label = ET.SubElement(
            root,
            f"{{{SVG_NS}}}text",
            {
                "x": "828",
                "y": "147",
                "text-anchor": "end",
                "font-family": (
                    "'JetBrains Mono', 'Fira Code', 'SFMono-Regular', Consolas, "
                    "'Liberation Mono', Menlo, monospace"
                ),
                "font-size": "7",
                "fill": "#737373",
            },
        )
        preview_label.text = "PREVIEW / LIVE DATA UNAVAILABLE"
    else:
        root.set("aria-label", "rokith-dev live contributions and animated snake")
        status = "live"
    _metadata(root, status)
    result = serialize_svg(root)
    validate_svg(result)
    return result


def serialize_svg(root: ET.Element) -> bytes:
    return ET.tostring(
        root,
        encoding="utf-8",
        xml_declaration=True,
        short_empty_elements=True,
    )


def validate_svg(svg_bytes: bytes) -> ET.Element:
    try:
        root = ET.fromstring(svg_bytes)
    except ET.ParseError as error:
        raise ContributionsError(f"Generated contribution SVG is invalid XML: {error}") from error
    if root.tag != f"{{{SVG_NS}}}svg" or (
        root.get("width"),
        root.get("height"),
        root.get("viewBox"),
    ) != ("860", "150", "0 0 860 150"):
        raise ContributionsError("Contribution SVG has unexpected dimensions.")
    background = next(
        (
            node
            for node in list(root)
            if node.tag == f"{{{SVG_NS}}}rect"
            and node.get("width") == "860"
            and node.get("height") == "150"
        ),
        None,
    )
    if background is None or background.get("fill") != "#000000":
        raise ContributionsError("Contribution SVG must have a full black background.")

    base_grid, activity_grid, snake = _grid_groups(root)
    base_cells = list(base_grid)
    if len(base_cells) != GRID_COLUMNS * GRID_ROWS:
        raise ContributionsError("Contribution SVG must contain a 53 by 7 grid.")
    if any(list(cell) for cell in base_cells):
        raise ContributionsError("Contribution grid cells must remain stationary.")
    positions: set[tuple[int, int]] = set()
    for cell in base_cells:
        try:
            column = round((float(cell.get("x", "")) - GRID_ORIGIN_X) / GRID_STEP_X)
            row = round((float(cell.get("y", "")) - GRID_ORIGIN_Y) / GRID_STEP_Y)
        except ValueError as error:
            raise ContributionsError("Contribution grid has invalid cell coordinates.") from error
        if not (0 <= column < GRID_COLUMNS and 0 <= row < GRID_ROWS):
            raise ContributionsError("Contribution grid cell is outside the 53 by 7 layout.")
        if (row, column) in positions or cell.get("fill") != PALETTE[0]:
            raise ContributionsError("Contribution grid base cells must use the empty-cell color.")
        positions.add((row, column))
    if len(positions) != GRID_COLUMNS * GRID_ROWS:
        raise ContributionsError("Contribution grid is incomplete.")

    snake_path = next(
        (
            node
            for node in snake.iter(f"{{{SVG_NS}}}path")
            if node.find(f"{{{SVG_NS}}}animate") is not None
        ),
        None,
    )
    snake_animation = (
        snake_path.find(f"{{{SVG_NS}}}animate")
        if snake_path is not None
        else None
    )
    head_motion = snake.find(f".//{{{SVG_NS}}}animateMotion")
    expected_dur = snake_animation.get("dur") if snake_animation is not None else None

    overlays = list(activity_grid)
    for node in overlays:
        animation = node.find(f"{{{SVG_NS}}}animate")
        if (
            node.tag != f"{{{SVG_NS}}}rect"
            or node.get("fill") not in PALETTE[1:]
            or animation is None
            or animation.get("attributeName") != "opacity"
            or animation.get("values") != "1;1;0;0"
            or animation.get("dur") != expected_dur
            or animation.get("repeatCount") != "indefinite"
        ):
            raise ContributionsError("Contribution activity overlays are invalid.")
        key_times_raw = (animation.get("keyTimes") or "").split(";")
        if len(key_times_raw) != 4:
            raise ContributionsError("Contribution overlay keyTimes must contain 4 stops.")
        try:
            key_times = [float(value) for value in key_times_raw]
        except ValueError as error:
            raise ContributionsError("Contribution overlay keyTimes must be numeric.") from error
        if (
            key_times[0] != 0.0
            or key_times[-1] != 1.0
            or key_times[1] <= 0.0
            or key_times[2] <= key_times[1]
            or any(key_times[i] >= key_times[i + 1] for i in range(len(key_times) - 1))
        ):
            raise ContributionsError("Contribution overlay keyTimes must strictly increase from 0 to 1.")
    if len(overlays) > GRID_COLUMNS * GRID_ROWS:
        raise ContributionsError("Contribution activity overlays exceed the grid.")

    head = next(
        (
            node
            for node in snake.iter(f"{{{SVG_NS}}}g")
            if node.find(f"{{{SVG_NS}}}animateMotion") is not None
        ),
        None,
    )
    head_rect = (
        next(
            (node for node in list(head) if node.tag == f"{{{SVG_NS}}}rect"),
            None,
        )
        if head is not None
        else None
    )
    eye = (
        next(
            (node for node in list(head) if node.tag == f"{{{SVG_NS}}}circle"),
            None,
        )
        if head is not None
        else None
    )
    snake_path_length = snake_path.get("pathLength") if snake_path is not None else None
    norm_from = float(snake_animation.get("from", "0")) if snake_animation is not None else 0.0
    norm_to = float(snake_animation.get("to", "0")) if snake_animation is not None else 0.0
    norm_dash = (
        float(snake_path.get("stroke-dasharray", "0").split()[0])
        if snake_path is not None
        else 0.0
    )
    if (
        snake_path is None
        or snake_path.get("stroke") != "#F5F5F5"
        or snake_path.get("stroke-width") != "5.5"
        or snake_path_length != f"{SNAKE_PATH_LENGTH:g}"
        or norm_dash <= 0.0
        or abs(norm_from - norm_dash) > 0.001
        or abs((norm_from - norm_to) - SNAKE_PATH_LENGTH) > 0.01
        or snake_animation is None
        or snake_animation.get("attributeName") != "stroke-dashoffset"
        or not expected_dur
        or snake_animation.get("repeatCount") != "indefinite"
        or head_motion is None
        or head_motion.get("dur") != expected_dur
        or head_motion.get("repeatCount") != "indefinite"
        or head_motion.get("rotate") != "auto"
        or head_motion.get("path") != snake_path.get("d")
        or head_rect is None
        or head_rect.get("width") != "9"
        or head_rect.get("height") != "7.6"
        or head_rect.get("fill") != "#FFFFFF"
        or eye is None
        or eye.get("fill") != "#000000"
        or eye.get("r") != "1.05"
    ):
        raise ContributionsError("Contribution snake animation differs from the reference.")
    text_content = [
        "".join(node.itertext()).strip()
        for node in root.iter(f"{{{SVG_NS}}}text")
    ]
    if not any("$" in text and "contributions" in text for text in text_content):
        raise ContributionsError("Contribution SVG is missing its approved heading.")
    if "AUTO SYNC" not in text_content:
        raise ContributionsError("Contribution SVG is missing its sync status heading.")
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] in {"script", "foreignObject", "image", "style"}:
            raise ContributionsError("Contribution SVG contains unsupported external content.")

    metadata = root.find(
        f"./{{{SVG_NS}}}metadata[@id='contribution-data-status']"
    )
    if metadata is None or metadata.text not in {"live", "preview-live-data-unavailable"}:
        raise ContributionsError("Contribution SVG is missing its data status.")
    if metadata.text.startswith("preview"):
        labels = [
            "".join(node.itertext())
            for node in root.iter(f"{{{SVG_NS}}}text")
        ]
        if not any("PREVIEW / LIVE DATA UNAVAILABLE" in label for label in labels):
            raise ContributionsError("Preview SVG must identify unavailable live data.")
    return root


def update_readme(readme: str) -> str:
    if readme.count(CORE_IMAGE_SOURCE) != 1:
        raise ContributionsError("README must contain exactly one GitHub Core image.")
    core_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/github-core\.svg["\'])[^>]*/?>'
    )
    contribution_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/contributions\.svg["\'])[^>]*/?>'
    )
    core_matches = list(core_pattern.finditer(readme))
    contribution_matches = list(contribution_pattern.finditer(readme))
    if len(core_matches) != 1 or len(contribution_matches) > 1:
        raise ContributionsError("README has duplicate or invalid contribution images.")
    core_end = core_matches[0].end()
    if contribution_matches:
        match = contribution_matches[0]
        if match.start() < core_end or readme[core_end : match.start()].strip():
            raise ContributionsError(
                "Contribution SVG must immediately follow the GitHub Core image."
            )
        return readme[:core_end] + CONTRIBUTIONS_IMAGE_TAG + readme[match.end() :]
    return readme[:core_end] + CONTRIBUTIONS_IMAGE_TAG + readme[core_end:]


def validate_readme(readme: str) -> None:
    core_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/github-core\.svg["\'])[^>]*/?>'
    )
    contribution_pattern = re.compile(
        r'<img\b(?=[^>]*\bsrc=["\']assets/contributions\.svg["\'])[^>]*/?>'
    )
    core_matches = list(core_pattern.finditer(readme))
    contribution_matches = list(contribution_pattern.finditer(readme))
    if len(core_matches) != 1 or len(contribution_matches) != 1:
        raise ContributionsError("README must contain one Core image and one Contributions image.")
    if core_matches[0].end() != contribution_matches[0].start():
        raise ContributionsError("Contributions image must immediately follow GitHub Core.")
    if "</div>" not in readme[contribution_matches[0].end() :]:
        raise ContributionsError("Contribution image must remain inside the centered profile.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the monochrome GitHub contribution snake."
    )
    parser.add_argument(
        "--require-live",
        action="store_true",
        help="Fail without changing files if live contribution data is unavailable.",
    )
    args = parser.parse_args(argv)
    current_time = datetime.now(timezone.utc)
    try:
        try:
            grid_start, today, daily = fetch_contributions(current_time)
            print_status = "Generated live GitHub contribution snake."
        except (github_core.CoreError, OSError, ValueError, TypeError) as error:
            if args.require_live or OUTPUT.exists():
                raise ContributionsError(
                    f"Live contribution retrieval failed; existing output preserved: {error}"
                ) from error
            today = current_time.date()
            grid_start = grid_start_date(today)
            print_status = (
                "Generated labelled preview; live contribution data unavailable: "
                f"{error}"
            )
            daily = None
        svg = generate_svg(daily, today, grid_start)
        validate_svg(svg)
        readme = README.read_text(encoding="utf-8")
        updated_readme = update_readme(readme)
        validate_readme(updated_readme)
        github_core.install_transactionally(
            {
                OUTPUT: svg,
                README: updated_readme.encode("utf-8"),
            }
        )
    except (github_core.CoreError, OSError, ValueError, TypeError) as error:
        print(f"Contribution snake update failed: {error}", file=sys.stderr)
        return 1
    print(print_status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
