# Movie Seat Finder MCP Server, CLI, and Web UI

[![CI](https://github.com/Elieissi/movie-seat-finder-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Elieissi/movie-seat-finder-mcp/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![MCP Compatible](https://img.shields.io/badge/MCP-server-purple.svg)](https://modelcontextprotocol.io/)

Find the best open adjacent seats for any US movie showing. Movie Seat Finder is a read-only Fandango and Emagine MCP server, Python CLI, local web UI, and seat cancellation watcher covering AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Emagine Entertainment, Landmark, Angelika, Cinepolis, CMX, Marcus, and Harkins.

## Example output

```text
=== Avengers: Doomsday | 2026-12-20 | ZIP 10001 | 2 adjacent seats ===
Checked 148 showtimes (139 live seat maps fetched).

 1. [GREAT 100.0/100] 2026-12-20 AMC 34th Street 14 (0.2 mi) @ 8:05 AM (Standard) -> E7, E6 | Row E (middle, center, 3.6 deg) | $19.59/ea (~$44.48 w/ fees) (69/77 open)
 2. [GREAT 100.0/100] 2026-12-20 AMC Empire 25 (0.6 mi) @ 12:10 AM (Standard) -> G7, G6 | Row G (middle, center, 0.0 deg) | $24.19/ea (~$53.68 w/ fees) (103/105 open)

        [========== SCREEN ==========]
Row  A:      O O  O O O O O O O  O O O O    [Front Rows A-E | $12.00]
Row  B:  O O O O  O O O O O O O  O O O O    [Front Rows A-E | $12.00]
Row  C:  O O O O  O O O O O O O  O O O O    [Front Rows A-E | $12.00]
Row  D:       O c  W W c c  W W  c O        [Front Rows A-E | $12.00]
Row  E:      O O  O O O O O O O  O O O      [Front Rows A-E | $12.00]
Row  F:        O O   * *    O O   O O       [VIP Seats | $15.25]
Row  G:      O O  x x x x x x O  O O O      [Back Rows G-H | $12.00]
Row  H:    O O O  O x x x x x x  O O x x    [Back Rows G-H | $12.00]
Legend: *=pick  O=open  x=taken  W=wheelchair  c=companion
```

## Comparison with other movie MCP servers

| Capability | movie-seat-finder-mcp | Fandango-only MCPs | Single-chain MCPs |
| --- | --- | --- | --- |
| US chains (AMC, Regal, Cinemark, Alamo, MJR, Landmark) | Yes | Yes | One chain only |
| Emagine Entertainment seat maps (all 28 US locations) | Yes (direct API) | Fails (HTTP 410) | No |
| Movie title lookup without manual numeric IDs | Yes | No | Varies |
| Viewing-angle, ADA walkway, and VIP seat scoring | Yes | No | Basic |
| Excludes wheelchair and companion seats by default | Yes | No | Varies |
| Live ticket prices and convenience fees | Yes | No | Varies |
| Cancellation watcher (`--watch`) and local web UI (`--ui`) | Yes | No | No |

## Supported theater sources

You can query any US ZIP code. Movie Seat Finder pulls showtimes and live seat maps from two sources:

- Fandango endpoints cover AMC, Regal, Cinemark, Alamo Drafthouse, MJR, Landmark, Angelika, Cinepolis, CMX, Classic Cinemas, Marcus, and Harkins.
- Emagine Entertainment endpoints at `/wp-json/emagine/v1` cover all 28 Emagine US locations. Nearby Emagine theaters route to this API automatically because Fandango returns HTTP 410 for Emagine seat maps.

## Install

Install Python 3.11 or newer, then install the package or its dependency:

```powershell
pip install -r requirements.txt
# Or install CLI entry points:
pip install .
```

## Find seats from the CLI

Run `seat_finder.py` with a movie title and a US ZIP code. The script resolves the movie title automatically and scores every open contiguous seat group from 0 to 100.

List nearby theaters for a ZIP code:

```powershell
python seat_finder.py "Avengers: Doomsday" --zip 10001 --list-theaters
```

Scan theaters within 15 miles across 2 days, exclude 3D formats, and cap ticket price at $18 per seat:

```powershell
python seat_finder.py "Avengers: Doomsday" --zip 90028 --radius 15 --days 2 --seats 2 --no-3d --max-price 18
```

Filter results to one chain and one format:

```powershell
python seat_finder.py "Avengers: Doomsday" --zip 60601 --chains AMC --only-format IMAX
```

Filter results to specific theater names:

```powershell
python seat_finder.py "Avengers: Doomsday" --zip 10001 --theaters "AMC 34th Street 14" "Regal Times Square"
```

## Watch for seat cancellations

Pass `--watch` to poll sold-out showings on a timer. When a new seat group meets `--min-score`, the script rings the terminal bell, displays a Windows toast notification on Windows, and posts the alert to a Discord or Slack webhook if you pass `--webhook`.

```powershell
python seat_finder.py "Avengers: Doomsday" --zip 10001 --only-format IMAX --min-score 75 --watch --interval 120 --webhook "https://discord.com/api/webhooks/..."
```

## Run the local web UI

Start the built-in dark-mode web UI on `http://127.0.0.1:8765`:

```powershell
python seat_finder.py --ui
```

The server uses Python's `http.server` module and requires no extra web packages. Enter a movie title, ZIP code, radius, and optional chain or format filters, then click **Scan Live Seats**. Click any showing in the left column to inspect its interactive seat map.

## Configure the MCP server

Add `mcp_server.py` to your `mcp_config.json` file (Antigravity, Claude Desktop, Cursor, or any MCP client):

```json
{
	"mcpServers": {
		"movie-seat-finder": {
			"command": "python",
			"args": [
				"C:/path/to/movie-seat-finder/mcp_server.py"
			]
		}
	}
}
```

## Run the tests

Run the 10 unit tests in `tests/test_seat_finder.py`:

```powershell
python -m unittest discover -s tests -v
```

## Reference

### Seat scoring rules

Each contiguous open seat group receives a score from 0 to 100 based on auditorium geometry:

- Front row seats and second-row seats in large auditoriums receive heavy penalties.
- Wheelchair seats and companion seats are excluded unless you pass `--allow-accessible`.
- In auditoriums with 7 or more rows, the flat ADA cross-aisle row receives a penalty, while elevated stadium rows behind it receive a boost.
- Rows labeled VIP receive an additional boost.
- Horizontal viewing angle in degrees is calculated from each seat's distance to screen center. Smaller angles score higher.
- Pass `--prefer-aisle` to boost seat groups that touch an aisle.

### CLI flags

| Flag | Default | Description |
| --- | --- | --- |
| `--zip` | `10001` | US ZIP code to search around. |
| `--date` | Today | Start date in `YYYY-MM-DD` format. |
| `--days` | `1` | Number of consecutive days to scan, from 1 to 7. |
| `--seats` | `2` | Number of adjacent open seats required. |
| `--radius` | `20` | Maximum theater distance in miles. |
| `--max-theaters` | `10` | Maximum number of closest theaters to scan. |
| `--chains` | None | One or more chain names such as `AMC`, `Regal`, `Cinemark`, `Alamo`, `MJR`, or `Emagine`. |
| `--theaters` | None | One or more theater name substrings or Fandango theater IDs. |
| `--after` | Current time | Earliest start time, such as `"5:00 PM"`. |
| `--only-format` | None | Require a format substring such as `IMAX`, `Dolby`, or `EMX`. |
| `--no-3d` | Off | Exclude 3D showings. |
| `--max-price` | None | Maximum base ticket price per seat in USD. |
| `--prefer-aisle` | Off | Boost seat groups adjacent to an aisle. |
| `--min-score` | `55.0` | Minimum seat score from 0 to 100. |
| `--allow-accessible` | Off | Include wheelchair and companion seats in results. |
| `--maps` | `3` | Number of top seat maps to print. |
| `--ascii` | Off | Render plain ASCII symbols instead of Unicode. |
| `--json` | Off | Print machine-readable JSON output. |
| `--list-theaters` | Off | Print nearby theaters for the ZIP code and exit. |
| `--watch` | Off | Poll repeatedly and alert when new qualifying seats open. |
| `--interval` | `120` | Polling interval in seconds for `--watch`. |
| `--webhook` | None | Discord or Slack webhook URL for `--watch` alerts. |
| `--ui` | Off | Launch the local web UI. |
| `--port` | `8765` | Port for `--ui`. |

### MCP tools

`mcp_server.py` exposes 6 read-only tools:

| Tool | Description |
| --- | --- |
| `list_nearby_theaters` | Lists nearby theaters for a US ZIP code sorted by distance with chain codes and theater IDs. |
| `find_good_seats` | Scans 1 to 7 days of showtimes and live seat maps with distance, chain, theater, format, and price filters. |
| `compare_showtimes` | Returns the highest-scoring showing per theater per day with prices, viewing angles, and distances. |
| `get_theater_showtimes` | Lists all showtimes for one movie at one Fandango or Emagine theater on one date. |
| `get_theater_calendar` | Returns available showtime dates for a Fandango theater ID. |
| `render_seat_map` | Renders a Unicode or ASCII seat map with section names and per-seat prices. |
