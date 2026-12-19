import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from seat_finder import (
    Seat,
    ShowtimeResult,
    _estimate_viewing_angle_deg,
    _extract_emagine_area_price,
    _matches_chain_filter,
    _matches_format_filters,
    _parse_time_to_minutes,
    diff_watch_hits,
    find_contiguous_groups,
    render_seat_map,
)


class TestSeatFinder(unittest.TestCase):
    def test_excludes_wheelchair_and_companion_by_default(self):
        seats = [
            Seat("D4", "D", 3, 8, 1, 0.45, True, "companion", "", 15.0, 2.69, "D3", "D5"),
            Seat("D5", "D", 3, 8, 2, 0.50, True, "companion", "", 15.0, 2.69, "D4", "D6"),
            Seat("D6", "D", 3, 8, 3, 0.55, True, "wheelchair", "", 15.0, 2.69, "D5", "D7"),
            Seat("E4", "E", 4, 8, 1, 0.45, True, "standard", "VIP Seats", 18.25, 2.69, "E3", "E5"),
            Seat("E5", "E", 4, 8, 2, 0.50, True, "standard", "VIP Seats", 18.25, 2.69, "E4", "E6"),
        ]
        groups = find_contiguous_groups(seats, num_seats=2, allow_accessible=False)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].seat_ids, ["E4", "E5"])
        self.assertEqual(groups[0].price_per_seat, 18.25)
        self.assertEqual(groups[0].total_price, 41.88)

    def test_penalizes_ada_cross_aisle_row_below_elevated_stadium_row(self):
        seats = [
            Seat("D3", "D", 3, 9, 1, 0.30, True, "wheelchair", "Front Rows A-E", 15.0, 2.69, "D2", "D4"),
            Seat("D6", "D", 3, 9, 4, 0.48, True, "standard", "Front Rows A-E", 15.0, 2.69, "D5", "D7"),
            Seat("D7", "D", 3, 9, 5, 0.52, True, "standard", "Front Rows A-E", 15.0, 2.69, "D6", "D8"),
            Seat("E12", "E", 4, 9, 3, 0.32, True, "standard", "Front Rows A-E", 15.0, 2.69, "E11", "E13"),
            Seat("E13", "E", 4, 9, 4, 0.37, True, "standard", "Front Rows A-E", 15.0, 2.69, "E12", "E14"),
        ]
        groups = find_contiguous_groups(seats, num_seats=2)
        self.assertEqual(groups[0].row_label, "E")
        self.assertGreater(groups[0].score, groups[1].score)

    def test_respects_aisle_gaps(self):
        seats = [
            Seat("F4", "F", 5, 8, 1, 0.35, True, "standard", "", 15.0, 2.69, "F3", ""),
            Seat("F5", "F", 5, 8, 2, 0.55, True, "standard", "", 15.0, 2.69, "", "F6"),
        ]
        groups = find_contiguous_groups(seats, num_seats=2)
        self.assertEqual(groups, [])

    def test_viewing_angle_and_max_price_filter(self):
        self.assertEqual(_estimate_viewing_angle_deg(0.5, 0.7), 0.0)
        self.assertGreater(_estimate_viewing_angle_deg(0.1, 0.1), _estimate_viewing_angle_deg(0.1, 0.9))

        seats = [
            Seat("F4", "F", 5, 8, 1, 0.45, True, "standard", "VIP Seats", 22.0, 2.69, "F3", "F5"),
            Seat("F5", "F", 5, 8, 2, 0.50, True, "standard", "VIP Seats", 22.0, 2.69, "F4", "F6"),
            Seat("G4", "G", 6, 8, 1, 0.45, True, "standard", "Back Rows", 14.0, 2.69, "G3", "G5"),
            Seat("G5", "G", 6, 8, 2, 0.50, True, "standard", "Back Rows", 14.0, 2.69, "G4", "G6"),
        ]
        filtered = find_contiguous_groups(seats, num_seats=2, max_price=16.0)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0].row_label, "G")

    def test_emagine_area_price_extraction(self):
        cuddle = {"tickets_in_this_area": [{"description": "Matinee Cuddle -2 Tickets", "price_in_cents": 1500}]}
        recliner = {"tickets_in_this_area": [{"description": "Adult Recliner", "price_in_cents": 1250}]}
        self.assertEqual(_extract_emagine_area_price(cuddle), 7.5)
        self.assertEqual(_extract_emagine_area_price(recliner), 12.5)

    def test_watch_diffing(self):
        seats = [
            Seat("E4", "E", 4, 8, 1, 0.48, True, "standard", "VIP Seats", 18.0, 2.5, "E3", "E5"),
            Seat("E5", "E", 4, 8, 2, 0.52, True, "standard", "VIP Seats", 18.0, 2.5, "E4", "E6"),
        ]
        cand = find_contiguous_groups(seats, num_seats=2)[0]
        st = ShowtimeResult("AMC 34th Street 14", "aaqcr", "fandango", "2026-12-20", "h1", "7:00 PM", 19 * 60, ["Standard"])
        new1, keys1 = diff_watch_hits(set(), [(st, cand)])
        self.assertEqual(len(new1), 1)
        new2, _ = diff_watch_hits(keys1, [(st, cand)])
        self.assertEqual(len(new2), 0)

    def test_time_parsing_and_format_filters(self):
        self.assertEqual(_parse_time_to_minutes("2:20p"), 14 * 60 + 20)
        self.assertEqual(_parse_time_to_minutes("11:15 PM"), 23 * 60 + 15)
        self.assertEqual(_parse_time_to_minutes("2026-12-19 14:30"), 14 * 60 + 30)
        self.assertFalse(_matches_format_filters(["RealD 3D"], exclude_formats=["3D"]))
        self.assertTrue(_matches_format_filters(["Standard", "Infinity Vision"], only_format="infinity"))

    def test_seat_map_rendering(self):
        seats = [
            Seat("A1", "A", 0, 2, 1, 0.4, False, "standard", "Front", 12.0),
            Seat("B1", "B", 1, 2, 1, 0.4, True, "standard", "VIP Seats", 18.25),
            Seat("B2", "B", 1, 2, 2, 0.5, True, "standard", "VIP Seats", 18.25),
        ]
        rendered = render_seat_map(seats, {"B1", "B2"}, unicode_symbols=False)
        self.assertIn("SCREEN", rendered)
        self.assertIn("*", rendered)
        self.assertIn("[VIP Seats | $18.25]", rendered)

    def test_chain_filtering(self):
        self.assertTrue(_matches_chain_filter("REGL", "Regal Times Square", ["Regal"]))
        self.assertTrue(_matches_chain_filter("ALAM", "Alamo Drafthouse", ["Alamo"]))
        self.assertTrue(_matches_chain_filter("EMAG", "Emagine Royal Oak", ["Emagine"]))
        self.assertFalse(_matches_chain_filter("AMC", "AMC 34th Street 14", ["Regal", "Cinemark"]))

    def test_mcp_and_web_ui_import_cleanly(self):
        import mcp_server
        import web_ui
        self.assertEqual(mcp_server.mcp.name, "movie-seat-finder")
        self.assertTrue(callable(web_ui.run_server))


if __name__ == "__main__":
    unittest.main()
