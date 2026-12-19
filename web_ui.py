"""
Interactive local Web UI for Movie Seat Finder.

Zero external web dependencies — uses Python's built-in http.server.
Run with:
  python web_ui.py
  # or:
  python seat_finder.py --ui --port 8765
"""

from __future__ import annotations

import json
import urllib.parse
import webbrowser
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from seat_finder import DEFAULT_ZIP, scan_movie_availability

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Movie Seat Finder</title>
<style>
  :root {
    --bg: #0b0e14;
    --panel: #131823;
    --panel2: #192030;
    --border: #252f45;
    --text: #e6edf7;
    --muted: #8b9bb8;
    --accent: #6366f1;
    --gold: #f59e0b;
    --green: #10b981;
    --blue: #3b82f6;
    --red: #ef4444;
    --purple: #a855f7;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--text); min-height: 100vh;
  }
  header {
    padding: 18px 24px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
    background: linear-gradient(90deg, #101624, #141b2d);
  }
  header h1 { margin: 0; font-size: 19px; letter-spacing: 0.2px; }
  header span { color: var(--muted); font-size: 13px; }
  .controls {
    display: flex; flex-wrap: wrap; gap: 10px; padding: 16px 24px;
    background: var(--panel); border-bottom: 1px solid var(--border); align-items: end;
  }
  .field { display: flex; flex-direction: column; gap: 4px; }
  .field label { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; }
  input, select {
    background: var(--panel2); border: 1px solid var(--border); color: var(--text);
    padding: 8px 10px; border-radius: 8px; font-size: 13px; outline: none;
  }
  input:focus, select:focus { border-color: var(--accent); }
  .checks { display: flex; gap: 14px; align-items: center; padding: 6px 4px; }
  .checks label { display: flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; }
  button.primary {
    background: var(--accent); color: #fff; border: none; padding: 9px 18px;
    border-radius: 8px; font-weight: 600; cursor: pointer; font-size: 13px;
  }
  button.primary:hover { filter: brightness(1.1); }
  button.primary:disabled { opacity: 0.5; cursor: wait; }
  .layout {
    display: grid; grid-template-columns: 440px 1fr; gap: 0;
    height: calc(100vh - 134px);
  }
  @media (max-width: 960px) { .layout { grid-template-columns: 1fr; height: auto; } }
  .list {
    border-right: 1px solid var(--border); overflow-y: auto; padding: 14px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px 14px; cursor: pointer; transition: border-color 0.15s, background 0.15s;
  }
  .card:hover, .card.active { border-color: var(--accent); background: var(--panel2); }
  .card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .theater { font-weight: 600; font-size: 14px; }
  .score {
    font-size: 12px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
  }
  .score.GREAT { background: rgba(16,185,129,0.18); color: #34d399; }
  .score.GOOD { background: rgba(99,102,241,0.2); color: #a5b4fc; }
  .score.DECENT { background: rgba(245,158,11,0.18); color: #fbbf24; }
  .score.POOR { background: rgba(239,68,68,0.18); color: #f87171; }
  .meta { font-size: 12px; color: var(--muted); margin-top: 5px; display: flex; flex-wrap: wrap; gap: 8px; }
  .seats-line { margin-top: 7px; font-size: 13px; color: var(--text); }
  .seats-line strong { color: var(--gold); }
  .viewer {
    padding: 20px 28px; overflow-y: auto; display: flex; flex-direction: column; align-items: center;
  }
  .screen-arc {
    width: 72%; max-width: 560px; height: 14px; margin: 6px 0 26px;
    border-top: 4px solid #93c5fd; border-radius: 50% / 100% 100% 0 0;
    box-shadow: 0 -8px 24px rgba(147,197,253,0.35); text-align: center;
    font-size: 11px; color: #93c5fd; letter-spacing: 3px; padding-top: 6px;
  }
  .seat-grid { display: flex; flex-direction: column; gap: 7px; width: 100%; max-width: 720px; }
  .row-wrap { display: flex; align-items: center; gap: 10px; }
  .row-lbl { width: 28px; text-align: right; font-size: 12px; color: var(--muted); font-weight: 600; }
  .row-track { position: relative; flex: 1; height: 24px; }
  .seat-dot {
    position: absolute; top: 1px; width: 20px; height: 20px; border-radius: 5px;
    transform: translateX(-50%); display: flex; align-items: center; justify-content: center;
    font-size: 9px; font-weight: 700; transition: transform 0.1s;
  }
  .seat-dot:hover { transform: translateX(-50%) scale(1.25); z-index: 10; }
  .seat-dot.open { background: #164e3f; border: 1px solid var(--green); color: #a7f3d0; }
  .seat-dot.taken { background: #1e2536; border: 1px solid #2b354b; color: #475569; }
  .seat-dot.pick { background: var(--gold); border: 1px solid #fde68a; color: #111; box-shadow: 0 0 10px rgba(245,158,11,0.6); }
  .seat-dot.wc { background: #1e3a5f; border: 1px solid var(--blue); color: #93c5fd; }
  .seat-dot.comp { background: #1e2d4a; border: 1px dashed var(--blue); color: #93c5fd; }
  .seat-dot.vip { box-shadow: inset 0 0 0 1.5px var(--purple); }
  .row-area { width: 130px; font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 22px; font-size: 12px; color: var(--muted); }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 13px; height: 13px; border-radius: 3px; display: inline-block; }
  .status { font-size: 13px; color: var(--muted); padding: 10px 4px; }
  .detail-head { width: 100%; max-width: 720px; margin-bottom: 14px; }
  .detail-head h2 { margin: 0 0 4px; font-size: 18px; }
  .detail-head p { margin: 0; font-size: 13px; color: var(--muted); }
</style>
</head>
<body>
<header>
  <h1>Movie Seat Finder</h1>
  <span>Fandango (Nationwide) + Emagine Direct API &bull; Smart Viewing-Angle &amp; VIP Scoring</span>
</header>
<div class="controls">
  <div class="field">
    <label>Movie</label>
    <input id="movie" value="Avengers: Doomsday" style="width:200px" />
  </div>
  <div class="field">
    <label>Date</label>
    <input id="date" type="date" />
  </div>
  <div class="field">
    <label>Days</label>
    <select id="days"><option value="1">1 day</option><option value="2">2 days</option><option value="3">3 days</option></select>
  </div>
  <div class="field">
    <label>Seats</label>
    <input id="seats" type="number" min="1" max="8" value="2" style="width:65px" />
  </div>
  <div class="field">
    <label>ZIP</label>
    <input id="zip" value="10001" style="width:80px" />
  </div>
  <div class="field">
    <label>Radius (mi)</label>
    <input id="radius" type="number" min="1" max="100" value="20" style="width:72px" />
  </div>
  <div class="field">
    <label>Chain</label>
    <select id="chain">
      <option value="">All Chains</option>
      <option value="AMC">AMC</option>
      <option value="Regal">Regal</option>
      <option value="Cinemark">Cinemark</option>
      <option value="Alamo">Alamo Drafthouse</option>
      <option value="MJR">MJR</option>
      <option value="Emagine">Emagine</option>
      <option value="Landmark">Landmark</option>
      <option value="Marcus">Marcus</option>
    </select>
  </div>
  <div class="field">
    <label>Theater Filter</label>
    <input id="theaterFilter" placeholder="Optional name" style="width:125px" />
  </div>
  <div class="field">
    <label>Max $/Seat</label>
    <input id="maxPrice" type="number" step="0.5" placeholder="Any" style="width:78px" />
  </div>
  <div class="field">
    <label>Only Format</label>
    <input id="onlyFormat" placeholder="IMAX, Dolby, EMX" style="width:120px" />
  </div>
  <div class="checks">
    <label><input id="no3d" type="checkbox" /> No 3D</label>
    <label><input id="preferAisle" type="checkbox" /> Prefer Aisle</label>
  </div>
  <button id="scanBtn" class="primary" onclick="runScan()">Scan Live Seats</button>
</div>
<div class="layout">
  <div class="list" id="resultsList">
    <div class="status">Click <b>Scan Live Seats</b> to check showtimes and live auditorium maps.</div>
  </div>
  <div class="viewer" id="mapViewer">
    <div class="status">Select a showing on the left to inspect its interactive seat map.</div>
  </div>
</div>
<script>
  document.getElementById("date").value = new Date().toISOString().slice(0, 10);
  let lastData = null;

  async function runScan() {
    const btn = document.getElementById("scanBtn");
    const list = document.getElementById("resultsList");
    btn.disabled = true;
    btn.textContent = "Scanning...";
    list.innerHTML = '<div class="status">Fetching live showtimes &amp; seat maps...</div>';
    const params = new URLSearchParams({
      movie: document.getElementById("movie").value,
      date: document.getElementById("date").value,
      days: document.getElementById("days").value,
      seats: document.getElementById("seats").value,
      zip: document.getElementById("zip").value,
      radius: document.getElementById("radius").value,
      chain: document.getElementById("chain").value,
      theater: document.getElementById("theaterFilter").value,
      no_3d: document.getElementById("no3d").checked ? "1" : "0",
      prefer_aisle: document.getElementById("preferAisle").checked ? "1" : "0",
      only_format: document.getElementById("onlyFormat").value,
      max_price: document.getElementById("maxPrice").value,
    });
    try {
      const r = await fetch("/api/scan?" + params.toString());
      const data = await r.json();
      lastData = data;
      renderList(data);
    } catch (e) {
      list.innerHTML = `<div class="status">Error: ${e}</div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = "Scan Live Seats";
    }
  }

  function renderList(data) {
    const list = document.getElementById("resultsList");
    if (!data.recommended || !data.recommended.length) {
      list.innerHTML = `<div class="status">Checked ${data.total_showtimes_checked} showtimes — no non-shit seat pairs found for these filters.</div>`;
      return;
    }
    list.innerHTML = `<div class="status">Found <b>${data.recommended.length}</b> good showings (${data.seat_maps_fetched} live seat maps).</div>`;
    data.recommended.forEach((item, idx) => {
      const b = item.best;
      const price = b.price_per_seat != null ? `$${b.price_per_seat.toFixed(2)}/ea` : "";
      const dist = item.distance_miles != null ? `<span>${item.distance_miles.toFixed(1)} mi</span>` : "";
      const card = document.createElement("div");
      card.className = "card" + (idx === 0 ? " active" : "");
      card.innerHTML = `
        <div class="card-top">
          <div class="theater">${item.theater} &bull; ${item.showtime}</div>
          <span class="score ${b.rating}">${b.rating} ${b.score}</span>
        </div>
        <div class="meta">
          <span>${item.date}</span>
          ${dist}
          <span>${item.formats.join(", ")}</span>
          ${price ? `<span>${price}</span>` : ""}
          <span>${item.available_seats}/${item.total_seats} open</span>
        </div>
        <div class="seats-line">Best: <strong>${b.seat_ids.join(", ")}</strong> &mdash; ${b.position_desc}</div>
      `;
      card.onclick = () => {
        document.querySelectorAll(".card").forEach(c => c.classList.remove("active"));
        card.classList.add("active");
        renderSeatMap(item);
      };
      list.appendChild(card);
    });
    renderSeatMap(data.recommended[0]);
  }

  function renderSeatMap(item) {
    const viewer = document.getElementById("mapViewer");
    const b = item.best;
    const picks = new Set(b.seat_ids);
    const byRow = {};
    item.seats.forEach(s => {
      (byRow[s.row_label] = byRow[s.row_label] || []).push(s);
    });
    const rows = Object.keys(byRow).sort((a, c) => byRow[a][0].row_rank - byRow[c][0].row_rank);
    const priceText = b.total_price != null
      ? ` &bull; $${b.price_per_seat.toFixed(2)}/ea (~$${b.total_price.toFixed(2)} w/ fees)`
      : "";
    let html = `
      <div class="detail-head">
        <h2>${item.theater} &mdash; ${item.date} @ ${item.showtime} (${item.formats.join(", ")})</h2>
        <p>Recommended: <b style="color:var(--gold)">${b.seat_ids.join(", ")}</b> &bull; ${b.position_desc}${priceText}</p>
      </div>
      <div class="screen-arc">SCREEN</div>
      <div class="seat-grid">
    `;
    rows.forEach(r => {
      const rSeats = byRow[r].sort((a, c) => a.col_order - c.col_order);
      const area = rSeats[0].area_name || "";
      const pTag = rSeats[0].price != null ? ` $${rSeats[0].price.toFixed(0)}` : "";
      html += `<div class="row-wrap"><div class="row-lbl">${r}</div><div class="row-track">`;
      rSeats.forEach(s => {
        const leftPct = (4 + s.x_norm * 92).toFixed(2);
        let cls = "seat-dot ";
        if (picks.has(s.seat_id)) cls += "pick";
        else if (!s.available) cls += "taken";
        else if (s.seat_type === "wheelchair") cls += "wc";
        else if (s.seat_type === "companion") cls += "comp";
        else cls += "open";
        if ((s.area_name || "").toLowerCase().includes("vip")) cls += " vip";
        const tip = `${s.seat_id} | ${s.available ? "Open" : "Taken"} | ${s.seat_type}${s.area_name ? " | " + s.area_name : ""}${s.price != null ? " | $" + s.price.toFixed(2) : ""}`;
        const num = s.seat_id.replace(/^[A-Za-z]+/, "");
        html += `<div class="${cls}" style="left:${leftPct}%" title="${tip}">${num}</div>`;
      });
      html += `</div><div class="row-area" title="${area}${pTag}">${area}${pTag}</div></div>`;
    });
    html += `
      </div>
      <div class="legend">
        <span><i class="swatch" style="background:var(--gold)"></i>Recommended</span>
        <span><i class="swatch" style="background:#164e3f;border:1px solid var(--green)"></i>Open</span>
        <span><i class="swatch" style="background:#1e2536;border:1px solid #2b354b"></i>Taken</span>
        <span><i class="swatch" style="background:#1e3a5f;border:1px solid var(--blue)"></i>Wheelchair</span>
        <span><i class="swatch" style="background:#1e2d4a;border:1px dashed var(--blue)"></i>Companion</span>
        <span><i class="swatch" style="background:transparent;border:2px solid var(--purple)"></i>VIP Row</span>
      </div>
    `;
    viewer.innerHTML = html;
  }
</script>
</body>
</html>
"""


class SeatFinderHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: Any, status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/scan":
            qs = urllib.parse.parse_qs(parsed.query)
            movie = qs.get("movie", ["Avengers: Doomsday"])[0]
            date_str = qs.get("date", [datetime.now().strftime("%Y-%m-%d")])[0]
            days = int(qs.get("days", ["1"])[0] or 1)
            seats = int(qs.get("seats", ["2"])[0] or 2)
            zip_code = qs.get("zip", [DEFAULT_ZIP])[0] or DEFAULT_ZIP
            radius_miles = float(qs.get("radius", ["20"])[0] or 20)
            chain_val = qs.get("chain", [""])[0].strip()
            theater_val = qs.get("theater", [""])[0].strip()
            no_3d = qs.get("no_3d", ["0"])[0] == "1"
            prefer_aisle = qs.get("prefer_aisle", ["0"])[0] == "1"
            only_format = qs.get("only_format", [""])[0].strip() or None
            max_price_raw = qs.get("max_price", [""])[0].strip()
            max_price = float(max_price_raw) if max_price_raw else None

            res = scan_movie_availability(
                movie_title=movie,
                start_date=date_str,
                days=days,
                zip_code=zip_code,
                radius_miles=radius_miles,
                chains=[chain_val] if chain_val else None,
                theaters=[theater_val] if theater_val else None,
                num_seats=seats,
                only_format=only_format,
                exclude_formats=["3D"] if no_3d else None,
                prefer_aisle=prefer_aisle,
                max_price=max_price,
            )
            payload = {
                "movie": res["movie"],
                "dates": res["dates"],
                "zip_code": res["zip_code"],
                "total_showtimes_checked": res["total_showtimes_checked"],
                "seat_maps_fetched": res["seat_maps_fetched"],
                "recommended": [
                    {
                        "date": st.date_str,
                        "theater": st.theater,
                        "chain": st.chain,
                        "distance_miles": st.distance_miles,
                        "showtime": st.start_time_str,
                        "formats": st.formats,
                        "available_seats": st.available_seats,
                        "total_seats": st.total_seats,
                        "best": asdict(best),
                        "seats": [asdict(s) for s in st.seats],
                    }
                    for st, best in res["good_options"]
                ],
            }
            self._send_json(payload)
            return

        self._send_json({"error": "Not found"}, status=404)


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer((host, port), SeatFinderHandler)
    url = f"http://{host}:{port}"
    print(f"Movie Seat Finder Web UI running at {url} (Ctrl+C to stop)")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWeb UI stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
