"""
Movie Seat Finder — Nationwide Read-only CLI, Web UI backend & MCP engine.

Works for ANY US ZIP code across all major chains:
  - AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Landmark, Angelika,
    Cinépolis, CMX, Classic Cinemas, Harkins, Marcus, Showcase, etc. (via Fandango NAPI)
  - Emagine Entertainment (automatic direct API fallback for all 28 locations
    when Fandango returns 410 Gone)
  - Multi-day scanning (1-7 days), radius & chain filters, format filters,
    max-price filters, theater calendars
  - Geometry-based seat scoring: viewing angle (deg), screen distance, front-row &
    flat ADA cross-aisle walkway penalties, VIP / elevated stadium boosts,
    strict wheelchair & companion exclusion by default
  - Live ticket price & booking fee extraction
  - Cancellation sniper (`--watch`) with native Windows toast notifications &
    Discord/Slack webhook alerts
  - Unicode & ASCII auditorium seat-map renderer
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

FANDANGO_HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.fandango.com/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "User-Agent": USER_AGENT,
    "X-Requested-With": "XMLHttpRequest",
}

EMAGINE_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.emagine-entertainment.com/",
    "User-Agent": USER_AGENT,
}

DEFAULT_ZIP = "10001"
DEFAULT_RADIUS_MILES = 20.0
DEFAULT_MAX_THEATERS = 10

CHAIN_ALIASES: dict[str, set[str]] = {
    "amc": {"amc"},
    "regal": {"regl", "regal"},
    "cinemark": {"cnmk", "cinemark"},
    "alamo": {"alam", "alamo"},
    "mjr": {"mjrt", "mjr"},
    "emagine": {"emag", "emagine"},
    "landmark": {"l", "landmark"},
    "angelika": {"afc", "angelika"},
    "cinepolis": {"cpls", "cinepolis", "cinépolis"},
    "cmx": {"cobb", "cmx"},
    "marcus": {"marc", "marcus"},
    "harkins": {"hark", "harkins"},
}


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_text(url: str, headers: dict[str, str], timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _http_post_json(url: str, payload: dict[str, Any], timeout: int = 10) -> None:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout):
        pass


@dataclass
class Seat:
    seat_id: str
    row_label: str
    row_rank: int
    total_rows: int
    col_order: int
    x_norm: float
    available: bool
    seat_type: str = "standard"
    area_name: str = ""
    price: float | None = None
    fee: float | None = None
    left_neighbor: str = ""
    right_neighbor: str = ""


@dataclass
class SeatGroupCandidate:
    seat_ids: list[str]
    row_label: str
    row_rank: int
    total_rows: int
    avg_x_norm: float
    viewing_angle_deg: float
    is_aisle: bool
    seat_types: list[str]
    area_name: str
    price_per_seat: float | None
    fee_per_seat: float | None
    total_price: float | None
    score: float
    rating: str
    position_desc: str


@dataclass
class ShowtimeResult:
    theater: str
    theater_id: str
    source: str
    date_str: str
    showtime_id: str
    start_time_str: str
    start_minutes: int
    formats: list[str]
    chain: str = ""
    distance_miles: float | None = None
    auditorium: str = ""
    total_seats: int = 0
    available_seats: int = 0
    best_pairs: list[SeatGroupCandidate] = field(default_factory=list)
    seats: list[Seat] = field(default_factory=list)
    error: str | None = None


def _parse_time_to_minutes(t_str: str) -> int:
    """Parse '2:20p', '10:15 PM', '2026-12-19 14:30', etc. -> minutes since midnight."""
    s = t_str.strip()
    m = re.search(r"(\d{1,2}):(\d{2})$", s)
    if m and "-" in s:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"(\d{1,2}):(\d{2})\s*([ap])m?", s, re.I)
    if m:
        hh, mm, ap = int(m.group(1)), int(m.group(2)), m.group(3).lower()
        if ap == "p" and hh != 12:
            hh += 12
        elif ap == "a" and hh == 12:
            hh = 0
        return hh * 60 + mm
    return 0


def _format_minutes(mins: int) -> str:
    hh, mm = divmod(mins, 60)
    ap = "PM" if hh >= 12 else "AM"
    hh12 = hh % 12 or 12
    return f"{hh12}:{mm:02d} {ap}"


def _row_letter_rank(row_label: str) -> int:
    """Convert row label 'A'..'Z', 'AA'.. to 0-based rank (A=0 closest to screen)."""
    s = re.sub(r"[^A-Za-z]", "", row_label).upper()
    if not s:
        return 0
    val = 0
    for ch in s:
        val = val * 26 + (ord(ch) - ord("A") + 1)
    return val - 1


def _detect_ada_row_ranks(seats: list[Seat]) -> set[int]:
    """Return row_ranks that contain wheelchair spaces (typically the flat cross-aisle row)."""
    return {s.row_rank for s in seats if s.seat_type == "wheelchair"}


def _estimate_viewing_angle_deg(avg_x_norm: float, row_depth: float) -> float:
    """
    Estimate horizontal viewing angle (degrees off-center) to screen center.
    Assumes typical auditorium geometry: screen distance scales from ~0.45 room-widths
    in the front row to ~1.55 room-widths in the back row.
    """
    lateral_offset = abs(avg_x_norm - 0.5)
    screen_dist = 0.45 + 1.10 * row_depth
    return round(math.degrees(math.atan2(lateral_offset, screen_dist)), 1)


def _score_seat_group(
    seats: list[Seat],
    ada_row_ranks: set[int] | None = None,
    prefer_aisle: bool = False,
) -> SeatGroupCandidate:
    """
    Score a contiguous group of seats from 0 to 100 using auditorium geometry:
      - Heavily penalizes front 1-2 rows
      - Penalizes the flat ADA cross-aisle walkway row in large stadium auditoriums
      - Boosts elevated stadium / VIP rows behind the ADA walkway
      - Scores horizontal viewing angle (degrees off screen center)
      - Optional aisle-seat boost (`prefer_aisle=True`)
    """
    first = seats[0]
    total_rows = max(first.total_rows, 1)
    row_rank = first.row_rank
    row_depth = row_rank / max(total_rows - 1, 1)
    ada_ranks = ada_row_ranks or set()

    avg_x = sum(s.x_norm for s in seats) / len(seats)
    center_dist = abs(avg_x - 0.5)
    angle_deg = _estimate_viewing_angle_deg(avg_x, row_depth)

    is_aisle = False
    if seats[0].left_neighbor == "" or seats[-1].right_neighbor == "":
        if any(s.left_neighbor or s.right_neighbor for s in seats):
            is_aisle = (seats[0].left_neighbor == "") or (seats[-1].right_neighbor == "")

    if row_rank == 0:
        row_score = 5.0
    elif row_rank == 1 and total_rows >= 6:
        row_score = 20.0
    else:
        if row_depth < 0.70:
            row_score = 60.0 - 55.0 * ((0.70 - row_depth) / 0.70) ** 1.35
        else:
            row_score = 60.0 - 10.0 * ((row_depth - 0.70) / 0.30)

    center_score = max(0.0, 40.0 * (1.0 - (center_dist / 0.5) ** 1.5))

    area_low = (first.area_name or "").lower()
    elevation_adj = 0.0
    is_ada_walkway = False
    if ada_ranks and total_rows >= 7:
        max_ada = max(ada_ranks)
        if row_rank in ada_ranks:
            elevation_adj -= 14.0
            is_ada_walkway = True
        elif row_rank < max_ada:
            elevation_adj -= 8.0
        elif row_rank > max_ada:
            elevation_adj += 5.0

    if "vip" in area_low:
        elevation_adj += 6.0

    if prefer_aisle and is_aisle:
        elevation_adj += 4.0

    types = [s.seat_type for s in seats]
    type_penalty = 0.0
    if any(t == "wheelchair" for t in types):
        type_penalty += 40.0
    elif any(t == "companion" for t in types):
        type_penalty += 25.0

    score = max(0.0, min(100.0, round(row_score + center_score + elevation_adj - type_penalty, 1)))

    prices = [s.price for s in seats if s.price is not None]
    fees = [s.fee for s in seats if s.fee is not None]
    price_per = round(sum(prices) / len(prices), 2) if prices else None
    fee_per = round(sum(fees) / len(fees), 2) if fees else None
    total_price = (
        round(sum(prices) + sum(fees), 2)
        if len(prices) == len(seats)
        else None
    )

    if row_rank == 0:
        depth_desc = "front row"
    elif row_rank == 1 and total_rows >= 6:
        depth_desc = "2nd row (very close)"
    elif is_ada_walkway:
        depth_desc = "ADA cross-aisle row"
    elif "vip" in area_low:
        depth_desc = "VIP elevated"
    elif row_depth < 0.45:
        depth_desc = "front-middle"
    elif row_depth <= 0.78:
        depth_desc = "middle"
    elif row_rank == total_rows - 1:
        depth_desc = "back row"
    else:
        depth_desc = "upper-middle"

    if center_dist <= 0.14:
        horiz_desc = "center"
    elif center_dist <= 0.28:
        horiz_desc = "left-center" if avg_x < 0.5 else "right-center"
    else:
        horiz_desc = "far left" if avg_x < 0.5 else "far right"

    if score >= 82:
        rating = "GREAT"
    elif score >= 68:
        rating = "GOOD"
    elif score >= 52:
        rating = "DECENT"
    else:
        rating = "POOR"

    return SeatGroupCandidate(
        seat_ids=[s.seat_id for s in seats],
        row_label=first.row_label,
        row_rank=row_rank,
        total_rows=total_rows,
        avg_x_norm=round(avg_x, 2),
        viewing_angle_deg=angle_deg,
        is_aisle=is_aisle,
        seat_types=types,
        area_name=first.area_name,
        price_per_seat=price_per,
        fee_per_seat=fee_per,
        total_price=total_price,
        score=score,
        rating=rating,
        position_desc=f"Row {first.row_label} ({depth_desc}, {horiz_desc}, {angle_deg}°)",
    )


def find_contiguous_groups(
    seats: list[Seat],
    num_seats: int = 2,
    allow_accessible: bool = False,
    prefer_aisle: bool = False,
    max_price: float | None = None,
) -> list[SeatGroupCandidate]:
    """Find all contiguous available seat groups of size `num_seats`, scored & sorted best-first."""
    ada_ranks = _detect_ada_row_ranks(seats)
    by_row: dict[str, list[Seat]] = {}
    for s in seats:
        by_row.setdefault(s.row_label, []).append(s)

    candidates: list[SeatGroupCandidate] = []
    for _row_label, row_seats in by_row.items():
        row_seats.sort(key=lambda s: s.col_order)
        for i in range(len(row_seats) - num_seats + 1):
            window = row_seats[i : i + num_seats]
            if not all(s.available for s in window):
                continue
            if not allow_accessible and any(s.seat_type in ("wheelchair", "companion") for s in window):
                continue
            adjacent = True
            for a, b in zip(window, window[1:]):
                if a.right_neighbor or a.left_neighbor or b.right_neighbor or b.left_neighbor:
                    if (
                        b.seat_id not in (a.right_neighbor, a.left_neighbor)
                        and a.seat_id not in (b.right_neighbor, b.left_neighbor)
                    ):
                        adjacent = False
                        break
                else:
                    if abs(b.x_norm - a.x_norm) > 0.14:
                        adjacent = False
                        break
            if adjacent:
                cand = _score_seat_group(window, ada_ranks, prefer_aisle=prefer_aisle)
                if max_price is not None and cand.price_per_seat is not None:
                    if cand.price_per_seat > max_price:
                        continue
                candidates.append(cand)

    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


def _matches_format_filters(
    formats: list[str],
    only_format: str | None = None,
    exclude_formats: list[str] | None = None,
) -> bool:
    joined = " ".join(formats).lower()
    if only_format and only_format.lower() not in joined:
        return False
    if exclude_formats:
        for ex in exclude_formats:
            if ex.strip() and ex.strip().lower() in joined:
                return False
    return True


def search_fandango_movie_id(movie_title: str) -> int | None:
    """Resolve a movie title (or numeric ID string) to its Fandango numeric movie ID."""
    if movie_title.strip().isdigit():
        return int(movie_title.strip())
    if "doomsday" in movie_title.lower() and "avengers" in movie_title.lower():
        return 237176
    q = urllib.parse.quote_plus(movie_title)
    html = _http_get_text(
        f"https://www.fandango.com/search?q={q}&mode=all",
        {"User-Agent": USER_AGENT},
    )
    slug_words = [w for w in re.findall(r"[a-z0-9]+", movie_title.lower()) if len(w) > 2]
    matches = re.findall(r"([a-z0-9-]+)-(\d{5,7})/movie-overview", html, re.I)
    for slug, mid in matches:
        if all(w in slug.lower() for w in slug_words[:2]):
            return int(mid)
    if matches:
        return int(matches[0][1])
    return None


def get_fandango_theater_calendar(theater_id: str, start_date: str | None = None) -> dict[str, Any]:
    """Fetch available showtime dates for a Fandango theater ID."""
    q = f"?startDate={urllib.parse.quote(start_date)}" if start_date else ""
    url = f"https://www.fandango.com/napi/theaterCalendar/{urllib.parse.quote(theater_id)}{q}"
    raw = _http_get_json(url, FANDANGO_HEADERS)
    body = raw.get("viewModel") or raw
    dates: list[str] = []
    for item in body.get("calendar", []):
        if item.get("hasShowtime") or item.get("hasShowtimes"):
            d = (item.get("full") or item.get("date") or item.get("fullDate") or "").strip()
            if d:
                dates.append(d)
    for d in body.get("showtimeDates", []):
        if d and d not in dates:
            dates.append(d)
    return {
        "theater_id": theater_id,
        "selected_date": body.get("selectedDate"),
        "available_dates": dates,
    }


def _extract_fandango_area_pricing(raw: dict[str, Any]) -> tuple[dict[str, str], dict[str, tuple[float | None, float | None]]]:
    area_names: dict[str, str] = {}
    area_prices: dict[str, tuple[float | None, float | None]] = {}
    for a in raw.get("areas", []):
        code = str(a.get("code", ""))
        area_names[code] = str(a.get("name", ""))
        tickets = a.get("ticketInfo") or []
        chosen = None
        for t in tickets:
            desc = str(t.get("desc", "")).lower()
            if "general" in desc or "adult" in desc:
                chosen = t
                break
        if not chosen and tickets:
            chosen = tickets[0]
        if chosen:
            try:
                p = float(chosen.get("price")) if chosen.get("price") is not None else None
            except (TypeError, ValueError):
                p = None
            try:
                f = float(chosen.get("fee")) if chosen.get("fee") is not None else None
            except (TypeError, ValueError):
                f = None
            area_prices[code] = (p, f)
    return area_names, area_prices


def _parse_fandango_seatmap(raw: dict[str, Any]) -> list[Seat]:
    raw_seats = raw.get("seats", [])
    if not raw_seats:
        return []

    area_names, area_prices = _extract_fandango_area_pricing(raw)

    row_y: dict[str, float] = {}
    xs = [float(s.get("x", 0)) for s in raw_seats]
    min_x, max_x = (min(xs), max(xs)) if xs else (0.0, 1.0)
    span_x = max(max_x - min_x, 1.0)

    for s in raw_seats:
        sid = str(s.get("id", ""))
        m = re.match(r"^([A-Za-z]+)", sid)
        row_label = m.group(1) if m else str(s.get("row", ""))
        y = float(s.get("y", 0))
        if row_label not in row_y:
            row_y[row_label] = y

    ordered_rows = [r for r, _ in sorted(row_y.items(), key=lambda kv: kv[1])]
    row_rank_map = {r: idx for idx, r in enumerate(ordered_rows)}
    total_rows = len(ordered_rows)

    seats: list[Seat] = []
    for s in raw_seats:
        sid = str(s.get("id", ""))
        m = re.match(r"^([A-Za-z]+)", sid)
        row_label = m.group(1) if m else str(s.get("row", ""))
        x = float(s.get("x", 0))
        x_norm = (x - min_x) / span_x
        status = str(s.get("status", "")).upper()
        stype = str(s.get("type", "standard")).lower()
        acode = str(s.get("areaCode") or "")
        price, fee = area_prices.get(acode, (None, None))
        seats.append(
            Seat(
                seat_id=sid,
                row_label=row_label,
                row_rank=row_rank_map.get(row_label, 0),
                total_rows=total_rows,
                col_order=int(round(x * 10)),
                x_norm=x_norm,
                available=(status == "A"),
                seat_type=stype,
                area_name=area_names.get(acode, ""),
                price=price,
                fee=fee,
                left_neighbor=str(s.get("leftNeighbor") or ""),
                right_neighbor=str(s.get("rightNeighbor") or ""),
            )
        )
    return seats


def _matches_chain_filter(chain_code: str, theater_name: str, chains: list[str] | None) -> bool:
    if not chains:
        return True
    c_low = (chain_code or "").strip().lower()
    t_low = (theater_name or "").strip().lower()
    for raw in chains:
        key = raw.strip().lower()
        if not key:
            continue
        aliases = CHAIN_ALIASES.get(key, {key})
        if c_low in aliases or any(a in t_low for a in aliases):
            return True
    return False


def list_nearby_theaters(
    zip_code: str,
    movie_title: str = "Avengers: Doomsday",
    date_str: str | None = None,
    radius_miles: float = DEFAULT_RADIUS_MILES,
    chains: list[str] | None = None,
) -> list[dict[str, Any]]:
    """List all nearby theaters showing a movie for any US ZIP code, sorted by distance."""
    movie_id = search_fandango_movie_id(movie_title)
    if not movie_id:
        return []
    d_str = date_str or datetime.now().strftime("%Y-%m-%d")
    url = (
        f"https://www.fandango.com/napi/theaterShowtimeGroupings/{movie_id}/{d_str}"
        f"?zip={urllib.parse.quote(zip_code)}&isdesktop=true&isDesktopMOP=true"
    )
    data = _http_get_json(url, FANDANGO_HEADERS)
    theaters = (
        data.get("theaterShowtimes", {}).get("theaters")
        or data.get("viewModel", {}).get("theaterShowtimes", {}).get("theaters")
        or []
    )
    out: list[dict[str, Any]] = []
    for t in theaters:
        tid = str(t.get("id") or t.get("theaterId") or "").lower()
        name = str(t.get("name") or t.get("displayName") or tid)
        chain = str(t.get("chainCode") or "")
        try:
            dist = round(float(t.get("distance")), 1) if t.get("distance") is not None else None
        except (TypeError, ValueError):
            dist = None
        if dist is not None and radius_miles > 0 and dist > radius_miles:
            continue
        if not _matches_chain_filter(chain, name, chains):
            continue
        out.append({
            "theater_id": tid,
            "name": name,
            "chain": chain,
            "distance_miles": dist,
            "city": t.get("city") or "",
            "state": t.get("state") or "",
            "zip": t.get("zip") or "",
        })
    out.sort(key=lambda x: (x["distance_miles"] if x["distance_miles"] is not None else 9999.0, x["name"]))
    return out


def fetch_fandango_showtimes(
    movie_title: str,
    date_str: str,
    zip_code: str = DEFAULT_ZIP,
    after_minutes: int = 0,
    num_seats: int = 2,
    radius_miles: float = DEFAULT_RADIUS_MILES,
    max_theaters: int = DEFAULT_MAX_THEATERS,
    target_theater_ids: dict[str, str] | None = None,
    theater_filter: list[str] | None = None,
    chains: list[str] | None = None,
    only_format: str | None = None,
    exclude_formats: list[str] | None = None,
    allow_accessible: bool = False,
    prefer_aisle: bool = False,
    max_price: float | None = None,
    fetch_seatmaps: bool = True,
    max_seat_map_fetches: int = 120,
) -> tuple[list[ShowtimeResult], list[tuple[str, float | None]]]:
    """
    Fetch showtimes + live seat maps via Fandango for ANY US ZIP code & date.
    Returns (showtime_results, emagine_seen) where emagine_seen is [(name, distance_miles)]
    so Emagine theaters are automatically routed to Emagine's direct API instead of
    failing with Fandango's 410 Gone.
    """
    movie_id = search_fandango_movie_id(movie_title)
    if not movie_id:
        return [], []

    url = (
        f"https://www.fandango.com/napi/theaterShowtimeGroupings/{movie_id}/{date_str}"
        f"?zip={urllib.parse.quote(zip_code)}&isdesktop=true&isDesktopMOP=true"
    )
    data = _http_get_json(url, FANDANGO_HEADERS)
    theaters = (
        data.get("theaterShowtimes", {}).get("theaters")
        or data.get("viewModel", {}).get("theaterShowtimes", {}).get("theaters")
        or []
    )

    def _dist_of(t_obj: dict[str, Any]) -> float | None:
        try:
            return round(float(t_obj.get("distance")), 1) if t_obj.get("distance") is not None else None
        except (TypeError, ValueError):
            return None

    theaters = sorted(
        theaters,
        key=lambda t_obj: _dist_of(t_obj) if _dist_of(t_obj) is not None else 9999.0,
    )

    jobs: list[ShowtimeResult] = []
    emagine_seen: list[tuple[str, float | None]] = []
    matched_theaters = 0

    for t in theaters:
        tid = str(t.get("id") or t.get("theaterId") or "").lower()
        tname = str(t.get("name") or t.get("displayName") or tid)
        chain = str(t.get("chainCode") or "").upper()
        dist = _dist_of(t)

        if target_theater_ids is not None:
            if tid not in target_theater_ids:
                continue
        else:
            if theater_filter:
                if not any(f.lower() in tname.lower() or f.lower() == tid for f in theater_filter):
                    continue
            else:
                if dist is not None and radius_miles > 0 and dist > radius_miles:
                    continue
            if not _matches_chain_filter(chain, tname, chains):
                continue

        if max_theaters > 0 and matched_theaters >= max_theaters and not theater_filter:
            break
        matched_theaters += 1

        if chain == "EMAG" or "emagine" in tname.lower():
            emagine_seen.append((tname, dist))
            continue

        for variant in t.get("variants", []):
            fmt_header = variant.get("filmFormatHeader") or ""
            for ag in variant.get("amenityGroups", []):
                for st in ag.get("showtimes", []):
                    if st.get("expired"):
                        continue
                    disp = st.get("date", "")
                    mins = _parse_time_to_minutes(disp)
                    if mins < after_minutes:
                        continue
                    fmts = [f for f in [fmt_header] if f]
                    for ff in st.get("filmFormat", []):
                        lbl = ff.get("filterName") or ff.get("name") or ""
                        if lbl and lbl not in fmts:
                            fmts.append(lbl)
                    if not fmts:
                        fmts = ["Standard"]
                    if not _matches_format_filters(fmts, only_format, exclude_formats):
                        continue

                    shash = st.get("showtimeHashCode")
                    status_type = str(st.get("type", "")).lower()
                    sr = ShowtimeResult(
                        theater=tname,
                        theater_id=tid,
                        source="fandango",
                        date_str=date_str,
                        showtime_id=shash or str(st.get("id", "")),
                        start_time_str=_format_minutes(mins),
                        start_minutes=mins,
                        formats=fmts,
                        chain=chain,
                        distance_miles=dist,
                    )
                    if status_type == "soldout" or not shash:
                        sr.available_seats = 0
                        sr.error = "Sold out" if status_type == "soldout" else "No seat map hash"
                    jobs.append(sr)

    if not fetch_seatmaps:
        jobs.sort(key=lambda r: (r.distance_miles or 9999.0, r.theater, r.start_minutes))
        return jobs, emagine_seen

    fetch_count = 0
    to_fetch: list[ShowtimeResult] = []
    skipped: list[ShowtimeResult] = []
    for j in jobs:
        if j.error:
            skipped.append(j)
        elif fetch_count < max_seat_map_fetches:
            fetch_count += 1
            to_fetch.append(j)
        else:
            j.error = "Seat map fetch cap reached"
            skipped.append(j)

    def _fill_seatmap(sr: ShowtimeResult) -> ShowtimeResult:
        try:
            sm = _http_get_json(
                f"https://www.fandango.com/napi/seatMap/{urllib.parse.quote(sr.showtime_id)}",
                FANDANGO_HEADERS,
            )
            sr.auditorium = str(sm.get("auditoriumId") or "")
            sr.total_seats = int(sm.get("totalSeatCount") or 0)
            sr.available_seats = int(sm.get("totalAvailableSeatCount") or 0)
            sr.seats = _parse_fandango_seatmap(sm)
            sr.best_pairs = find_contiguous_groups(
                sr.seats,
                num_seats=num_seats,
                allow_accessible=allow_accessible,
                prefer_aisle=prefer_aisle,
                max_price=max_price,
            )
        except Exception as e:
            sr.error = str(e)
        return sr

    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = [pool.submit(_fill_seatmap, j) for j in to_fetch]
        results = [f.result() for f in as_completed(futs)] + skipped

    results.sort(key=lambda r: (r.distance_miles or 9999.0, r.theater, r.start_minutes))
    return results, emagine_seen


_EMAGINE_THEATRES_CACHE: dict[int, str] | None = None


def list_emagine_theatres() -> dict[int, str]:
    """Fetch all Emagine theatre IDs and titles from Emagine's public API."""
    global _EMAGINE_THEATRES_CACHE
    if _EMAGINE_THEATRES_CACHE is not None:
        return _EMAGINE_THEATRES_CACHE
    try:
        data = _http_get_json(
            "https://www.emagine-entertainment.com/wp-json/emagine/v1/theatres",
            EMAGINE_HEADERS,
        ).get("data", {})
        theatres = data.get("theatres", data) if isinstance(data, dict) else data
        if isinstance(theatres, dict):
            theatres = list(theatres.values())
        mapping = {int(t["id"]): str(t.get("title", "")) for t in theatres if "id" in t}
        if mapping:
            _EMAGINE_THEATRES_CACHE = mapping
            return mapping
    except Exception:
        pass
    return {}


def resolve_emagine_theatre_ids(names: list[str]) -> dict[int, str]:
    """Match Emagine theater names (e.g. 'Emagine Royal Oak') to numeric Emagine theatre IDs."""
    all_t = list_emagine_theatres()
    matched: dict[int, str] = {}
    for name in names:
        low = name.lower()
        for tid, title in all_t.items():
            if low in title.lower() or title.lower() in low:
                matched[tid] = title
    return matched


def search_emagine_movie_id(movie_title: str, theatre_id: int) -> int | None:
    """Resolve a movie title to Emagine's numeric movie_id."""
    if "doomsday" in movie_title.lower() and "avengers" in movie_title.lower():
        return 123200
    url = (
        f"https://www.emagine-entertainment.com/wp-json/emagine/v1/theatres/{theatre_id}/movies/"
        f"?only_with_ticketing=1&only_now_showing=1"
    )
    data = _http_get_json(url, EMAGINE_HEADERS).get("data", {})
    movies = data.get("movies", data) if isinstance(data, dict) else data
    if isinstance(movies, dict):
        movies = list(movies.values())
    q = movie_title.lower()
    for m in movies:
        title = str(m.get("title", "")).lower()
        if q in title or all(w in title for w in q.split() if len(w) > 2):
            return int(m["id"])
    return None


def _extract_emagine_area_price(area_obj: dict[str, Any]) -> float | None:
    tickets = area_obj.get("tickets_in_this_area") or []
    chosen = None
    for t in tickets:
        desc = str(t.get("description", "")).lower()
        if "adult" in desc or "general" in desc or "matinee" in desc:
            chosen = t
            break
    if not chosen and tickets:
        chosen = tickets[0]
    if not chosen:
        return None
    cents = chosen.get("price_in_cents")
    if cents is None:
        return None
    price = round(float(cents) / 100.0, 2)
    # Cuddle chair tickets are often priced as "-2 Tickets" per pair
    desc = str(chosen.get("description", "")).lower()
    if "2 ticket" in desc or "-2 ticket" in desc:
        price = round(price / 2.0, 2)
    return price


def _parse_emagine_seatmap(sm_data: dict[str, Any]) -> list[Seat]:
    areas = sm_data.get("areas", {})
    groups = sm_data.get("seat_groups", [])
    if not groups:
        return []

    area_prices = {code: _extract_emagine_area_price(aobj) for code, aobj in areas.items()}

    row_labels = sorted(
        {str(s.get("row_label", "")) for g in groups for s in g.get("seats", []) if s.get("row_label")},
        key=_row_letter_rank,
    )
    row_rank_map = {r: idx for idx, r in enumerate(row_labels)}
    total_rows = len(row_labels)

    raw_positions: list[tuple[dict[str, Any], dict[str, Any], float]] = []
    for g in groups:
        gx = float(g.get("x", 0))
        gw = float(g.get("width", 5))
        gseats = g.get("seats", [])
        n = max(len(gseats), 1)
        for idx, s in enumerate(gseats):
            sx = gx + gw * ((idx + 0.5) / n)
            raw_positions.append((g, s, sx))

    xs = [p[2] for p in raw_positions]
    min_x, max_x = (min(xs), max(xs)) if xs else (0.0, 100.0)
    span_x = max(max_x - min_x, 1.0)

    seats: list[Seat] = []
    for g, s, sx in raw_positions:
        row_label = str(s.get("row_label", ""))
        num_label = str(s.get("number_label", ""))
        seat_id = f"{row_label}{num_label}"
        area_code = g.get("area_category_code", "")
        area_desc = str(areas.get(area_code, {}).get("seat_type_description", "Recliner"))
        area_low = area_desc.lower()
        if "wheel" in area_low or "ada" in area_low:
            stype = "wheelchair"
        elif "companion" in area_low:
            stype = "companion"
        elif "cuddle" in area_low:
            stype = "cuddle"
        else:
            stype = "recliner"

        x_norm = (sx - min_x) / span_x
        seats.append(
            Seat(
                seat_id=seat_id,
                row_label=row_label,
                row_rank=row_rank_map.get(row_label, 0),
                total_rows=total_rows,
                col_order=int(round(sx * 100)),
                x_norm=x_norm,
                available=(s.get("status") == 0),
                seat_type=stype,
                area_name=area_desc,
                price=area_prices.get(area_code),
                fee=1.60,  # Emagine standard online convenience fee
            )
        )
    return seats


def fetch_emagine_showtimes(
    movie_title: str,
    date_str: str,
    after_minutes: int = 0,
    num_seats: int = 2,
    theatre_id: int = 3676,
    theatre_name: str = "Emagine",
    distance_miles: float | None = None,
    only_format: str | None = None,
    exclude_formats: list[str] | None = None,
    allow_accessible: bool = False,
    prefer_aisle: bool = False,
    max_price: float | None = None,
    fetch_seatmaps: bool = True,
    max_seat_map_fetches: int = 100,
) -> list[ShowtimeResult]:
    """Fetch all showtimes + live seat maps for an Emagine theatre via Emagine's REST API."""
    movie_id = search_emagine_movie_id(movie_title, theatre_id)
    if not movie_id:
        return []

    url = (
        f"https://www.emagine-entertainment.com/wp-json/emagine/v1/theatres/{theatre_id}/sessions/"
        f"?date={date_str}&movie_id={movie_id}"
    )
    payload = _http_get_json(url, EMAGINE_HEADERS).get("data", {})
    attrs_map = payload.get("screen_attributes", {})
    by_theatre = payload.get("sessions_by_theatre", {}).get(str(theatre_id), {})
    by_date = by_theatre.get("business_dates", {}).get(date_str, {})
    movie_block = by_date.get(str(movie_id), {})
    groups = movie_block.get("groups", [])

    jobs: list[ShowtimeResult] = []
    for grp in groups:
        for sess in grp.get("sessions", []):
            showtime_raw = sess.get("showtime", "")
            mins = _parse_time_to_minutes(showtime_raw)
            if mins < after_minutes:
                continue
            sid = str(sess.get("vista_session_id", ""))
            avail_reported = int(sess.get("seats_available", 0))
            screen_num = str(sess.get("screen_number", ""))

            fmts: list[str] = []
            for aid in sess.get("concept_attributes", []) + sess.get("session_attributes", []):
                info = attrs_map.get(str(aid), {})
                name = info.get("shortname") or info.get("name") or ""
                if name and any(
                    k in name.lower()
                    for k in ["emx", "imax", "3d", "atmos", "infinity", "d-box", "dbox", "laser", "2d"]
                ):
                    if name not in fmts:
                        fmts.append(name)
            if not fmts:
                fmts = ["Standard"]
            if not _matches_format_filters(fmts, only_format, exclude_formats):
                continue

            sr = ShowtimeResult(
                theater=theatre_name,
                theater_id=str(theatre_id),
                source="emagine",
                date_str=date_str,
                showtime_id=sid,
                start_time_str=_format_minutes(mins),
                start_minutes=mins,
                formats=fmts,
                chain="EMAG",
                distance_miles=distance_miles,
                auditorium=f"Screen {screen_num}" if screen_num else "",
                available_seats=avail_reported,
            )
            if avail_reported < num_seats:
                sr.error = "Sold out" if avail_reported == 0 else f"Only {avail_reported} seat(s) left"
            jobs.append(sr)

    if not fetch_seatmaps:
        jobs.sort(key=lambda r: r.start_minutes)
        return jobs

    fetch_count = 0
    to_fetch: list[ShowtimeResult] = []
    skipped: list[ShowtimeResult] = []
    for j in jobs:
        if j.error:
            skipped.append(j)
        elif fetch_count < max_seat_map_fetches:
            fetch_count += 1
            to_fetch.append(j)
        else:
            j.error = "Seat map fetch cap reached"
            skipped.append(j)

    def _fill_seatmap(sr: ShowtimeResult) -> ShowtimeResult:
        try:
            uid = uuid.uuid4().hex
            sm_url = (
                f"https://www.emagine-entertainment.com/wp-json/emagine/v1/"
                f"theatres/{theatre_id}/sessions/{sr.showtime_id}/seats?user_session_id={uid}"
            )
            sm = _http_get_json(sm_url, EMAGINE_HEADERS).get("data", {})
            sr.seats = _parse_emagine_seatmap(sm)
            sr.total_seats = len(sr.seats)
            sr.available_seats = sum(1 for s in sr.seats if s.available)
            sr.best_pairs = find_contiguous_groups(
                sr.seats,
                num_seats=num_seats,
                allow_accessible=allow_accessible,
                prefer_aisle=prefer_aisle,
                max_price=max_price,
            )
        except Exception as e:
            sr.error = str(e)
        return sr

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_fill_seatmap, j) for j in to_fetch]
        results = [f.result() for f in as_completed(futs)] + skipped

    results.sort(key=lambda r: r.start_minutes)
    return results


def render_seat_map(
    seats: list[Seat],
    highlight_ids: set[str] | None = None,
    unicode_symbols: bool = True,
) -> str:
    """Render an auditorium seat map (screen at top, rows A -> back)."""
    if not seats:
        return "(no seat map data)"
    highlight = highlight_ids or set()
    by_row: dict[str, list[Seat]] = {}
    for s in seats:
        by_row.setdefault(s.row_label, []).append(s)

    ordered_rows = sorted(by_row.keys(), key=lambda r: by_row[r][0].row_rank)
    sym = (
        {"pick": "★", "open": "□", "taken": "☒", "wc": "▣", "comp": "▢"}
        if unicode_symbols
        else {"pick": "*", "open": "O", "taken": "x", "wc": "W", "comp": "c"}
    )

    lines = ["        [========== SCREEN ==========]"]
    for r in ordered_rows:
        row_seats = sorted(by_row[r], key=lambda s: s.col_order)
        grid = [" "] * 34
        for s in row_seats:
            pos = max(0, min(33, int(round(s.x_norm * 30)) + 1))
            if s.seat_id in highlight:
                ch = sym["pick"]
            elif s.available:
                if s.seat_type == "wheelchair":
                    ch = sym["wc"]
                elif s.seat_type == "companion":
                    ch = sym["comp"]
                else:
                    ch = sym["open"]
            else:
                ch = sym["taken"]
            if grid[pos] != sym["pick"]:
                grid[pos] = ch
        area_parts = []
        if row_seats[0].area_name:
            area_parts.append(row_seats[0].area_name)
        if row_seats[0].price is not None:
            area_parts.append(f"${row_seats[0].price:.2f}")
        area_tag = f"  [{' | '.join(area_parts)}]" if area_parts else ""
        lines.append(f"Row {r:>2}: {''.join(grid)}{area_tag}")

    lines.append(
        f"Legend: {sym['pick']}=pick  {sym['open']}=open  {sym['taken']}=taken  "
        f"{sym['wc']}=wheelchair  {sym['comp']}=companion"
    )
    return "\n".join(lines)


def send_desktop_notification(title: str, message: str) -> None:
    """Send a native desktop toast notification (Windows PowerShell WinRT, best-effort)."""
    if platform.system() != "Windows":
        return
    safe_title = title.replace("'", "''")
    safe_msg = message.replace("'", "''")
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime] > $null;"
        "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$n = $t.GetElementsByTagName('text');"
        f"$n.Item(0).AppendChild($t.CreateTextNode('{safe_title}')) > $null;"
        f"$n.Item(1).AppendChild($t.CreateTextNode('{safe_msg}')) > $null;"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($t);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Movie Seat Finder').Show($toast)"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def send_webhook_alert(webhook_url: str, title: str, lines: list[str]) -> None:
    """Post a formatted alert to a Discord or Slack webhook."""
    content = f"**{title}**\n" + "\n".join(lines)
    payload = {"content": content, "text": content}
    try:
        _http_post_json(webhook_url, payload)
    except Exception as e:
        print(f"[webhook error] {e}", file=sys.stderr)


def diff_watch_hits(
    previous_keys: set[tuple[str, str, str]],
    good_options: list[tuple[ShowtimeResult, SeatGroupCandidate]],
) -> tuple[list[tuple[ShowtimeResult, SeatGroupCandidate]], set[tuple[str, str, str]]]:
    """Return newly opened (showtime, best_pair) hits compared to previous poll snapshot."""
    current_keys: set[tuple[str, str, str]] = set()
    new_hits: list[tuple[ShowtimeResult, SeatGroupCandidate]] = []
    for st, best in good_options:
        key = (st.theater, f"{st.date_str} {st.start_time_str}", ",".join(best.seat_ids))
        current_keys.add(key)
        if key not in previous_keys:
            new_hits.append((st, best))
    return new_hits, current_keys


def scan_movie_availability(
    movie_title: str = "Avengers: Doomsday",
    start_date: str | None = None,
    days: int = 1,
    zip_code: str = DEFAULT_ZIP,
    radius_miles: float = DEFAULT_RADIUS_MILES,
    max_theaters: int = DEFAULT_MAX_THEATERS,
    chains: list[str] | None = None,
    theaters: list[str] | None = None,
    after_time: str | None = None,
    num_seats: int = 2,
    min_score: float = 55.0,
    only_format: str | None = None,
    exclude_formats: list[str] | None = None,
    allow_accessible: bool = False,
    prefer_aisle: bool = False,
    max_price: float | None = None,
    max_seat_map_fetches: int = 140,
) -> dict[str, Any]:
    """
    Nationwide multi-day scanner for ANY US ZIP code across all major chains:
      - AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Landmark, Angelika,
        Cinépolis, CMX, Classic Cinemas, Marcus, Harkins, etc. (via Fandango)
      - Emagine Entertainment (automatic direct API fallback for all 28 US locations)
    """
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    base_date = datetime.strptime(start_date or today_str, "%Y-%m-%d")
    days = max(1, min(days, 7))
    dates = [(base_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]

    all_showtimes: list[ShowtimeResult] = []
    remaining_budget = max_seat_map_fetches

    for d_str in dates:
        if after_time:
            after_mins = _parse_time_to_minutes(after_time)
        elif d_str == today_str:
            after_mins = now.hour * 60 + now.minute
        else:
            after_mins = 0

        f_results, emagine_seen = fetch_fandango_showtimes(
            movie_title=movie_title,
            date_str=d_str,
            zip_code=zip_code,
            after_minutes=after_mins,
            num_seats=num_seats,
            radius_miles=radius_miles,
            max_theaters=max_theaters,
            theater_filter=theaters,
            chains=chains,
            only_format=only_format,
            exclude_formats=exclude_formats,
            allow_accessible=allow_accessible,
            prefer_aisle=prefer_aisle,
            max_price=max_price,
            max_seat_map_fetches=remaining_budget,
        )
        all_showtimes.extend(f_results)
        remaining_budget = max(0, remaining_budget - sum(1 for s in f_results if s.seats))

        if emagine_seen:
            dist_by_name = {name.lower(): dist for name, dist in emagine_seen}
            emagine_map = resolve_emagine_theatre_ids([name for name, _ in emagine_seen])
            for etid, ename in emagine_map.items():
                edist = dist_by_name.get(ename.lower())
                e_results = fetch_emagine_showtimes(
                    movie_title=movie_title,
                    date_str=d_str,
                    after_minutes=after_mins,
                    num_seats=num_seats,
                    theatre_id=etid,
                    theatre_name=ename,
                    distance_miles=edist,
                    only_format=only_format,
                    exclude_formats=exclude_formats,
                    allow_accessible=allow_accessible,
                    prefer_aisle=prefer_aisle,
                    max_price=max_price,
                    max_seat_map_fetches=remaining_budget,
                )
                all_showtimes.extend(e_results)
                remaining_budget = max(0, remaining_budget - sum(1 for s in e_results if s.seats))

    good_options: list[tuple[ShowtimeResult, SeatGroupCandidate]] = []
    for st in all_showtimes:
        if st.best_pairs and st.best_pairs[0].score >= min_score:
            good_options.append((st, st.best_pairs[0]))

    good_options.sort(
        key=lambda item: (
            -item[1].score,
            item[0].distance_miles if item[0].distance_miles is not None else 9999.0,
            item[0].date_str,
            item[0].start_minutes,
        )
    )

    return {
        "movie": movie_title,
        "dates": dates,
        "zip_code": zip_code,
        "radius_miles": radius_miles,
        "num_seats": num_seats,
        "total_showtimes_checked": len(all_showtimes),
        "seat_maps_fetched": sum(1 for s in all_showtimes if s.seats),
        "good_options": good_options,
        "all_showtimes": all_showtimes,
    }


def _format_price_tag(cand: SeatGroupCandidate) -> str:
    if cand.price_per_seat is None:
        return ""
    if cand.total_price is not None:
        return f" | ${cand.price_per_seat:.2f}/ea (~${cand.total_price:.2f} w/ fees)"
    return f" | ${cand.price_per_seat:.2f}/ea"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Find non-shit adjacent movie seats across Fandango (nationwide) & Emagine."
    )
    parser.add_argument("movie", nargs="?", default="Avengers: Doomsday", help="Movie title or Fandango ID")
    parser.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"), help="Start date (YYYY-MM-DD)")
    parser.add_argument("--days", type=int, default=1, help="Number of days to scan (1-7)")
    parser.add_argument("--seats", type=int, default=2, help="Number of adjacent open seats needed")
    parser.add_argument("--zip", dest="zip_code", default=DEFAULT_ZIP, help="US ZIP code (e.g. 10001, 90028, 60601)")
    parser.add_argument("--radius", type=float, default=DEFAULT_RADIUS_MILES, help="Max theater distance in miles (default 20)")
    parser.add_argument("--max-theaters", type=int, default=DEFAULT_MAX_THEATERS, help="Max closest theaters to scan (default 10)")
    parser.add_argument("--chains", nargs="*", help="Filter by chains (e.g. AMC Regal Cinemark Alamo MJR Emagine)")
    parser.add_argument("--theaters", nargs="*", help="Filter theaters by name substring or Fandango ID")
    parser.add_argument("--list-theaters", action="store_true", help="List nearby theaters for the ZIP code and exit")
    parser.add_argument("--after", dest="after_time", default=None, help="Earliest showtime (e.g. '5:00 PM')")
    parser.add_argument("--only-format", default=None, help="Require format substring (e.g. IMAX, EMX, 3D)")
    parser.add_argument("--no-3d", action="store_true", help="Exclude 3D showings")
    parser.add_argument("--max-price", type=float, default=None, help="Max base ticket price per seat (USD)")
    parser.add_argument("--prefer-aisle", action="store_true", help="Boost aisle seat pairs")
    parser.add_argument("--min-score", type=float, default=55.0, help="Minimum seat quality score (0-100)")
    parser.add_argument("--allow-accessible", action="store_true", help="Include wheelchair/companion seats")
    parser.add_argument("--maps", type=int, default=3, help="Number of top seat maps to render")
    parser.add_argument("--ascii", action="store_true", help="Use plain ASCII symbols instead of Unicode")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--watch", action="store_true", help="Poll repeatedly and alert when new good seats open")
    parser.add_argument("--interval", type=int, default=120, help="Watch polling interval in seconds (default 120)")
    parser.add_argument("--webhook", default=None, help="Optional Discord/Slack webhook URL for --watch alerts")
    parser.add_argument("--ui", action="store_true", help="Launch the local interactive Web UI")
    parser.add_argument("--port", type=int, default=8765, help="Port for --ui Web UI (default 8765)")
    args = parser.parse_args()

    if args.ui:
        from web_ui import run_server
        run_server(port=args.port)
        return

    if args.list_theaters:
        nearby = list_nearby_theaters(
            zip_code=args.zip_code,
            movie_title=args.movie,
            date_str=args.date,
            radius_miles=args.radius,
            chains=args.chains,
        )
        print(f"=== Nearby theaters for '{args.movie}' near ZIP {args.zip_code} (within {args.radius:.0f} mi) ===")
        for t in nearby:
            dist = f"{t['distance_miles']:.1f} mi" if t["distance_miles"] is not None else "?"
            print(f"  {t['theater_id']:6s} | {t['chain']:6s} | {dist:>7s} | {t['name']} ({t['city']}, {t['state']})")
        return

    exclude_fmts = ["3D"] if args.no_3d else None

    def _run_once() -> dict[str, Any]:
        return scan_movie_availability(
            movie_title=args.movie,
            start_date=args.date,
            days=args.days,
            zip_code=args.zip_code,
            radius_miles=args.radius,
            max_theaters=args.max_theaters,
            chains=args.chains,
            theaters=args.theaters,
            after_time=args.after_time,
            num_seats=args.seats,
            min_score=args.min_score,
            only_format=args.only_format,
            exclude_formats=exclude_fmts,
            allow_accessible=args.allow_accessible,
            prefer_aisle=args.prefer_aisle,
            max_price=args.max_price,
        )

    if args.watch:
        print(
            f"[WATCH] Monitoring '{args.movie}' ({args.date}, {args.days}d, min_score={args.min_score}) "
            f"every {args.interval}s... Press Ctrl+C to stop."
        )
        seen_keys: set[tuple[str, str, str]] = set()
        first_poll = True
        try:
            while True:
                res = _run_once()
                new_hits, seen_keys = diff_watch_hits(seen_keys, res["good_options"])
                ts = datetime.now().strftime("%H:%M:%S")
                if new_hits:
                    label = "INITIAL GOOD SEATS" if first_poll else "NEW SEATS OPENED!"
                    print(f"\n[{ts}] *** {label} ({len(new_hits)} match(es)) ***\a")
                    alert_lines = []
                    for st, best in new_hits[:6]:
                        line = (
                            f"{st.date_str} {st.theater} @ {st.start_time_str} ({', '.join(st.formats)}) -> "
                            f"{', '.join(best.seat_ids)} [{best.rating} {best.score}/100, {best.position_desc}]"
                            f"{_format_price_tag(best)}"
                        )
                        print("  +", line)
                        alert_lines.append(line)
                    if not first_poll:
                        send_desktop_notification(f"Seats Opened: {args.movie}", alert_lines[0])
                        if args.webhook:
                            send_webhook_alert(args.webhook, f"Seats Opened: {args.movie}", alert_lines)
                else:
                    print(f"[{ts}] Checked {res['total_showtimes_checked']} showtimes — no new matches.")
                first_poll = False
                time.sleep(max(15, args.interval))
        except KeyboardInterrupt:
            print("\n[WATCH] Stopped.")
            return

    res = _run_once()

    if args.as_json:
        out = {
            "movie": res["movie"],
            "dates": res["dates"],
            "zip_code": res["zip_code"],
            "num_seats": res["num_seats"],
            "total_showtimes_checked": res["total_showtimes_checked"],
            "seat_maps_fetched": res["seat_maps_fetched"],
            "recommended": [
                {
                    "date": st.date_str,
                    "theater": st.theater,
                    "showtime": st.start_time_str,
                    "formats": st.formats,
                    "available_seats": st.available_seats,
                    "total_seats": st.total_seats,
                    "best": asdict(best),
                }
                for st, best in res["good_options"]
            ],
        }
        print(json.dumps(out, indent=2))
        return

    date_span = f"{res['dates'][0]}" if len(res["dates"]) == 1 else f"{res['dates'][0]} .. {res['dates'][-1]}"
    print(f"=== {res['movie']} | {date_span} | ZIP {res['zip_code']} | {res['num_seats']} adjacent seats ===")
    print(f"Checked {res['total_showtimes_checked']} showtimes ({res['seat_maps_fetched']} live seat maps fetched).\n")

    print("--- TOP RECOMMENDED SHOWINGS ---")
    if not res["good_options"]:
        print("No showings met the seat quality threshold.")
    for idx, (st, best) in enumerate(res["good_options"][:12], 1):
        fmts = ", ".join(st.formats)
        dist_tag = f" ({st.distance_miles:.1f} mi)" if st.distance_miles is not None else ""
        print(
            f"{idx:2d}. [{best.rating} {best.score}/100] {st.date_str} {st.theater}{dist_tag} @ {st.start_time_str} ({fmts})"
            f" -> {', '.join(best.seat_ids)} | {best.position_desc}"
            f"{_format_price_tag(best)} ({st.available_seats}/{st.total_seats} open)"
        )

    if res["good_options"] and args.maps > 0:
        print(f"\n--- SEAT MAPS FOR TOP {min(args.maps, len(res['good_options']))} PICKS ---")
        use_unicode = not args.ascii
        for idx, (st, best) in enumerate(res["good_options"][: args.maps], 1):
            print(
                f"\n#{idx}: {st.date_str} {st.theater} @ {st.start_time_str} "
                f"({', '.join(st.formats)}) — Pick: {', '.join(best.seat_ids)}{_format_price_tag(best)}"
            )
            print(render_seat_map(st.seats, set(best.seat_ids), unicode_symbols=use_unicode))


if __name__ == "__main__":
    main()
