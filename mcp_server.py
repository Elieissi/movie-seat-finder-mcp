"""
Movie Seat Finder MCP Server — Nationwide (All Major US Chains + Emagine)

Read-only Model Context Protocol server for movie showtimes, live ticket
pricing, viewing-angle geometry scoring, and auditorium seat maps across
AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Emagine, Landmark, Angelika,
Cinépolis, CMX, Marcus, Harkins, and more.

Run with:
  python mcp_server.py
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer

from seat_finder import (
    DEFAULT_MAX_THEATERS,
    DEFAULT_RADIUS_MILES,
    DEFAULT_ZIP,
    fetch_emagine_showtimes,
    fetch_fandango_showtimes,
    get_fandango_theater_calendar,
    list_nearby_theaters as _list_nearby,
    render_seat_map as _render_map,
    resolve_emagine_theatre_ids,
    scan_movie_availability,
)

mcp = _MCPServer("movie-seat-finder")


@mcp.tool()
def list_nearby_theaters(
    zip_code: str,
    movie_title: str = "Avengers: Doomsday",
    date: str = "",
    radius_miles: float = DEFAULT_RADIUS_MILES,
    chains: list[str] | None = None,
) -> dict[str, Any]:
    """
    List all nearby theaters showing a movie for any US ZIP code, sorted by distance,
    with chain codes (AMC, REGL, CNMK, ALAM, MJRT, EMAG, etc.) and theater IDs.
    """
    date_str = date.strip() or datetime.now().strftime("%Y-%m-%d")
    theaters = _list_nearby(
        zip_code=zip_code.strip(),
        movie_title=movie_title,
        date_str=date_str,
        radius_miles=radius_miles,
        chains=chains,
    )
    return {
        "zip_code": zip_code.strip(),
        "movie": movie_title,
        "date": date_str,
        "radius_miles": radius_miles,
        "count": len(theaters),
        "theaters": theaters,
    }


@mcp.tool()
def find_good_seats(
    zip_code: str = DEFAULT_ZIP,
    movie_title: str = "Avengers: Doomsday",
    start_date: str = "",
    days: int = 1,
    radius_miles: float = DEFAULT_RADIUS_MILES,
    max_theaters: int = DEFAULT_MAX_THEATERS,
    chains: list[str] | None = None,
    theaters: list[str] | None = None,
    num_seats: int = 2,
    after_time: str = "",
    only_format: str = "",
    exclude_formats: list[str] | None = None,
    max_price: float | None = None,
    prefer_aisle: bool = False,
    min_score: float = 55.0,
    allow_accessible: bool = False,
    max_seat_map_fetches: int = 140,
) -> dict[str, Any]:
    """
    Scan 1 to 7 days of movie showtimes and live seat maps for ANY US ZIP code
    across all major chains (AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Emagine,
    Landmark, etc.), ranking the best contiguous open seats by viewing angle,
    screen distance, VIP/stadium elevation, and live ticket pricing.
    """
    res = scan_movie_availability(
        movie_title=movie_title,
        start_date=start_date.strip() or datetime.now().strftime("%Y-%m-%d"),
        days=days,
        zip_code=zip_code.strip() or DEFAULT_ZIP,
        radius_miles=radius_miles,
        max_theaters=max_theaters,
        chains=chains,
        theaters=theaters,
        after_time=after_time.strip() or None,
        num_seats=num_seats,
        min_score=min_score,
        only_format=only_format.strip() or None,
        exclude_formats=exclude_formats,
        allow_accessible=allow_accessible,
        prefer_aisle=prefer_aisle,
        max_price=max_price,
        max_seat_map_fetches=max_seat_map_fetches,
    )

    return {
        "movie": res["movie"],
        "dates": res["dates"],
        "zip_code": res["zip_code"],
        "radius_miles": res["radius_miles"],
        "num_seats": res["num_seats"],
        "total_showtimes_checked": res["total_showtimes_checked"],
        "seat_maps_fetched": res["seat_maps_fetched"],
        "recommended": [
            {
                "date": st.date_str,
                "theater": st.theater,
                "theater_id": st.theater_id,
                "chain": st.chain,
                "distance_miles": st.distance_miles,
                "showtime": st.start_time_str,
                "formats": st.formats,
                "auditorium": st.auditorium,
                "showtime_id": st.showtime_id,
                "best_seats": best.seat_ids,
                "rating": best.rating,
                "score": best.score,
                "viewing_angle_deg": best.viewing_angle_deg,
                "is_aisle": best.is_aisle,
                "position": best.position_desc,
                "area": best.area_name,
                "price_per_seat": best.price_per_seat,
                "fee_per_seat": best.fee_per_seat,
                "total_price": best.total_price,
                "seat_types": best.seat_types,
                "available_seats": st.available_seats,
                "total_seats": st.total_seats,
                "other_good_pairs": [
                    {
                        "seats": p.seat_ids,
                        "score": p.score,
                        "viewing_angle_deg": p.viewing_angle_deg,
                        "position": p.position_desc,
                        "area": p.area_name,
                        "price_per_seat": p.price_per_seat,
                    }
                    for p in st.best_pairs[1:4]
                    if p.score >= min_score
                ],
            }
            for st, best in res["good_options"]
        ],
        "all_showtimes": [
            {
                "date": st.date_str,
                "theater": st.theater,
                "chain": st.chain,
                "distance_miles": st.distance_miles,
                "showtime": st.start_time_str,
                "formats": st.formats,
                "showtime_id": st.showtime_id,
                "available_seats": st.available_seats,
                "total_seats": st.total_seats,
                "best_seats": st.best_pairs[0].seat_ids if st.best_pairs else [],
                "best_score": st.best_pairs[0].score if st.best_pairs else 0,
                "best_price": st.best_pairs[0].price_per_seat if st.best_pairs else None,
                "best_position": st.best_pairs[0].position_desc if st.best_pairs else "",
                "error": st.error,
            }
            for st in res["all_showtimes"]
        ],
    }


@mcp.tool()
def compare_showtimes(
    zip_code: str = DEFAULT_ZIP,
    movie_title: str = "Avengers: Doomsday",
    start_date: str = "",
    days: int = 2,
    radius_miles: float = DEFAULT_RADIUS_MILES,
    chains: list[str] | None = None,
    theaters: list[str] | None = None,
    num_seats: int = 2,
    no_3d: bool = True,
) -> dict[str, Any]:
    """
    Compare the single best non-shit showing per theater per day across a multi-day
    window for any US ZIP code, including live ticket prices, distance, and score.
    """
    res = scan_movie_availability(
        movie_title=movie_title,
        start_date=start_date.strip() or datetime.now().strftime("%Y-%m-%d"),
        days=days,
        zip_code=zip_code.strip() or DEFAULT_ZIP,
        radius_miles=radius_miles,
        chains=chains,
        theaters=theaters,
        num_seats=num_seats,
        exclude_formats=["3D"] if no_3d else None,
        min_score=0.0,
    )
    by_day_theater: dict[str, dict[str, Any]] = {}
    for st, best in res["good_options"]:
        key = f"{st.date_str} | {st.theater}"
        if key not in by_day_theater:
            by_day_theater[key] = {
                "date": st.date_str,
                "theater": st.theater,
                "chain": st.chain,
                "distance_miles": st.distance_miles,
                "best_showtime": st.start_time_str,
                "formats": st.formats,
                "seats": best.seat_ids,
                "score": best.score,
                "rating": best.rating,
                "viewing_angle_deg": best.viewing_angle_deg,
                "position": best.position_desc,
                "price_per_seat": best.price_per_seat,
                "total_price": best.total_price,
            }
    return {
        "movie": res["movie"],
        "zip_code": res["zip_code"],
        "dates": res["dates"],
        "num_seats": num_seats,
        "best_per_theater_per_day": list(by_day_theater.values()),
    }


@mcp.tool()
def get_theater_showtimes(
    theater: str,
    zip_code: str = DEFAULT_ZIP,
    movie_title: str = "Avengers: Doomsday",
    date: str = "",
    include_seat_counts: bool = False,
) -> dict[str, Any]:
    """
    List all showtimes for a specific movie at one theater on a given date.
    Supports both Fandango theaters (by name substring or theater ID) and
    Emagine theaters (automatically routed to Emagine's direct API).
    """
    date_str = date.strip() or datetime.now().strftime("%Y-%m-%d")
    if "emagine" in theater.lower():
        emap = resolve_emagine_theatre_ids([theater])
        results = []
        for tid, tname in emap.items():
            results.extend(
                fetch_emagine_showtimes(
                    movie_title=movie_title,
                    date_str=date_str,
                    theatre_id=tid,
                    theatre_name=tname,
                    fetch_seatmaps=include_seat_counts,
                )
            )
    else:
        results, _ = fetch_fandango_showtimes(
            movie_title=movie_title,
            date_str=date_str,
            zip_code=zip_code,
            theater_filter=[theater],
            fetch_seatmaps=include_seat_counts,
        )

    return {
        "movie": movie_title,
        "date": date_str,
        "theater_query": theater,
        "count": len(results),
        "showtimes": [
            {
                "theater": st.theater,
                "theater_id": st.theater_id,
                "chain": st.chain,
                "distance_miles": st.distance_miles,
                "showtime": st.start_time_str,
                "formats": st.formats,
                "showtime_id": st.showtime_id,
                "available_seats": st.available_seats,
                "total_seats": st.total_seats,
                "error": st.error,
            }
            for st in results
        ],
    }


@mcp.tool()
def get_theater_calendar(theater_id: str, start_date: str = "") -> dict[str, Any]:
    """
    Return the available showtime dates for a Fandango theater ID (e.g. 'aaqcr', 'aaodh').
    """
    return get_fandango_theater_calendar(
        theater_id=theater_id.strip(),
        start_date=start_date.strip() or None,
    )


@mcp.tool()
def render_seat_map(
    theater: str,
    zip_code: str = DEFAULT_ZIP,
    movie_title: str = "Avengers: Doomsday",
    showtime: str = "",
    date: str = "",
    num_seats: int = 2,
    unicode_symbols: bool = True,
) -> str:
    """
    Render a visual auditorium seat map for a specific theater & showtime,
    highlighting the top recommended non-handicap seat pair with section & pricing.
    """
    date_str = date.strip() or datetime.now().strftime("%Y-%m-%d")
    if "emagine" in theater.lower():
        emap = resolve_emagine_theatre_ids([theater])
        sts = []
        for tid, tname in emap.items():
            sts.extend(
                fetch_emagine_showtimes(
                    movie_title=movie_title,
                    date_str=date_str,
                    num_seats=num_seats,
                    theatre_id=tid,
                    theatre_name=tname,
                )
            )
    else:
        sts, _ = fetch_fandango_showtimes(
            movie_title=movie_title,
            date_str=date_str,
            zip_code=zip_code,
            num_seats=num_seats,
            theater_filter=[theater],
        )

    if showtime:
        q = showtime.lower().replace(" ", "")
        matches = [s for s in sts if q in s.start_time_str.lower().replace(" ", "")]
    else:
        matches = sts

    if not matches:
        return f"No matching showtime found for theater='{theater}', showtime='{showtime}', date='{date_str}'."

    st = matches[0]
    highlight = set(st.best_pairs[0].seat_ids) if st.best_pairs else set()
    header = (
        f"{st.theater} @ {st.date_str} {st.start_time_str} "
        f"({', '.join(st.formats)}) — {st.available_seats}/{st.total_seats} open"
    )
    if st.best_pairs:
        b = st.best_pairs[0]
        price_part = f" | ${b.price_per_seat:.2f}/ea" if b.price_per_seat is not None else ""
        header += f"\nBest pair: {', '.join(b.seat_ids)} [{b.rating} {b.score}/100, {b.position_desc}{price_part}]"
    return header + "\n\n" + _render_map(st.seats, highlight, unicode_symbols=unicode_symbols)


if __name__ == "__main__":
    mcp.run()
