import unittest
from unittest.mock import patch

from common.board import FULL_WIDTH, normalize_panels
from common.message import normalize_message, render_frame
from common.settings import get_developer_settings
from nba.focus_renderer import (
    MINI_PIP_GAP,
    MINI_PIP_W,
    MINI_TIMEOUT_Y,
    _mini_timeout_width,
    render_nba_focus,
)
from nba.models import BasketballGame
from nfl.focus_renderer import render_nfl_focus
from nfl.models import FootballGame


def _nba():
    return BasketballGame(
        away="HOU",
        home="SA",
        status="Live",
        start_time="",
        date="",
        away_score=96,
        home_score=88,
        away_wins=2,
        away_losses=1,
        home_wins=1,
        home_losses=2,
        quarter=4,
        clock="8:17",
        possession="HOU",
        away_timeouts=4,
        home_timeouts=3,
        bonus="SA",
    )


def _nfl():
    return FootballGame(
        away="KC",
        home="BUF",
        status="STATUS_IN_PROGRESS",
        start_time="",
        away_score=14,
        home_score=10,
        away_wins=8,
        away_losses=3,
        home_wins=7,
        home_losses=4,
        quarter=2,
        clock="6:12",
        possession="KC",
        down=2,
        distance=7,
        yardline_side="BUF",
        yardline_number=32,
    )


class BoardLengthTests(unittest.TestCase):
    def test_panels_are_six_or_three(self):
        self.assertEqual(normalize_panels(None), 6)
        self.assertEqual(normalize_panels("3"), 3)
        self.assertEqual(normalize_panels(9), 6)
        settings = get_developer_settings({"developer": {"panels": 3}})
        self.assertEqual(settings["panels"], 3)
        self.assertFalse(settings["test_games"])

    def test_short_board_keeps_full_screen_layouts(self):
        with patch("common.board.board_width", return_value=192):
            nba = render_nba_focus(_nba(), {})
            nfl = render_nfl_focus(_nfl(), {})
            message = render_frame(normalize_message({
                "scroll": False,
                "items": [{
                    "id": "abcd1234",
                    "kind": "text",
                    "text": "HI",
                    "x": 4,
                    "y": 4,
                    "color": "#ffffff",
                    "font": "5x7",
                }],
            }))
        self.assertEqual(nba.size, (192, 32))
        self.assertEqual(nfl.size, (192, 32))
        self.assertEqual(message.size, (192, 32))
        self.assertGreater(sum(sum(pixel) for pixel in nba.getdata()), 0)
        self.assertGreater(sum(sum(pixel) for pixel in nfl.getdata()), 0)
        self.assertTrue(any(pixel != (0, 0, 0) for pixel in message.getdata()))

    def test_mini_pregame_shows_the_date_and_records_without_the_week(self):
        game = _nfl()
        game.status = "STATUS_SCHEDULED"
        game.week = 14
        game.date = "DEC 6"
        game.start_time = "7:15 PM"
        game.away_score = 0
        game.home_score = 0
        with patch("common.board.board_width", return_value=192), \
             patch("common.football_focus.print_4x5") as small, \
             patch("common.football_focus.print_4x5_centered") as centered:
            image = render_nfl_focus(game, {})
        self.assertEqual(image.size, (192, 32))
        centered_text = [call.args[1] for call in centered.call_args_list]
        small_text = [call.args[1] for call in small.call_args_list]
        self.assertIn("DEC 6", centered_text)
        self.assertFalse(any("WEEK" in str(text) for text in centered_text))
        self.assertIn("8-3", small_text)
        self.assertIn("7-4", small_text)
        with patch("common.football_focus.print_4x5_centered") as centered:
            render_nfl_focus(game, {})
        full_text = [call.args[1] for call in centered.call_args_list]
        self.assertIn("WEEK 14  DEC 6", full_text)

    def test_short_nfl_preview_fits_starting_soon(self):
        game = _nfl()
        game.status = "STATUS_SCHEDULED"
        game.date = "DEC 6"
        game.week = 14
        game.start_at = "2020-01-01T00:00:00+00:00"
        with patch("common.board.board_width", return_value=192), \
             patch("common.football_focus.print_4x5_centered") as small, \
             patch("common.football_focus.print_gfx_5x7_centered") as large:
            render_nfl_focus(game, {})
        small_text = [call.args[1] for call in small.call_args_list]
        large_text = [call.args[1] for call in large.call_args_list]
        self.assertIn("STARTING SOON", small_text)
        self.assertNotIn("STARTING SOON", large_text)
        with patch("common.football_focus.print_gfx_5x7_centered") as large, \
             patch("common.football_focus.print_4x5_centered") as small:
            render_nfl_focus(game, {})
        self.assertIn("STARTING SOON", [call.args[1] for call in large.call_args_list])
        self.assertNotIn("STARTING SOON", [call.args[1] for call in small.call_args_list])

    def test_mini_nfl_hides_the_play_by_play(self):
        game = _nfl()
        game.last_play_text = "Mahomes rush for 4 yards"
        game.last_play_type = "Rush"
        game.last_play_yardage = 4
        game.last_play_athlete_names = ("Patrick Mahomes",)
        with patch("common.board.board_width", return_value=192), \
             patch("common.football_focus.print_4x5_centered") as small:
            render_nfl_focus(game, {})
        small_text = [call.args[1] for call in small.call_args_list]
        self.assertFalse(any("RUSH" in str(text) for text in small_text))
        with patch("common.football_focus.print_4x5_centered") as small:
            render_nfl_focus(game, {})
        full_text = [call.args[1] for call in small.call_args_list]
        self.assertIn("RUSH 4 YDS MAHOMES", full_text)

    def test_focus_touchdown_does_not_blink_the_td_label(self):
        game = _nfl()
        game.scoring_play = True
        game.last_play_text = "Mahomes pass to Kelce for 12 yards, touchdown"
        game.last_play_type = "Pass"
        with patch("common.football_focus.time.monotonic", return_value=0.1), \
             patch("common.football_focus.print_gfx_5x7_centered") as large:
            render_nfl_focus(game, {})
        shown = [call.args[1] for call in large.call_args_list]
        self.assertNotIn("PASS TD", shown)

        field_goal = _nfl()
        field_goal.scoring_play = True
        field_goal.last_play_text = "Butker 42 yard field goal is good"
        field_goal.last_play_type = "Field Goal"
        with patch("common.football_focus.time.monotonic", return_value=0.1), \
             patch("common.football_focus.print_gfx_5x7_centered") as large:
            render_nfl_focus(field_goal, {})
        self.assertIn("FG GOOD", [call.args[1] for call in large.call_args_list])

    def test_mini_nfl_situation_uses_the_small_font(self):
        game = _nfl()
        with patch("common.board.board_width", return_value=192), \
             patch("common.football_focus.print_4x5") as small, \
             patch("common.football_focus.print_gfx_5x7") as large:
            render_nfl_focus(game, {})
        small_text = [call.args[1] for call in small.call_args_list]
        large_text = [call.args[1] for call in large.call_args_list]
        self.assertIn("2nd&7", small_text)
        self.assertIn("BUF 32", small_text)
        self.assertNotIn("2nd&7", large_text)
        with patch("common.football_focus.print_gfx_5x7") as large:
            render_nfl_focus(game, {})
        full_text = [call.args[1] for call in large.call_args_list]
        self.assertIn("2nd&7", full_text)
        self.assertIn("BUF 32", full_text)

    def test_mini_basketball_hides_the_bottom_stat_line(self):
        game = _nba()
        game.play_player = "V. Wembanyama"
        game.play_player_team = "SA"
        game.play_player_points = "22"
        game.play_player_rebounds = "11"
        game.play_player_assists = "4"
        with patch("common.board.board_width", return_value=192), \
             patch("nba.focus_renderer.print_4x5") as small:
            render_nba_focus(game, {})
        labels = [call.args[1] for call in small.call_args_list]
        self.assertFalse(any(text in {"PTS", "REB", "AST"} for text in labels))
        with patch("nba.focus_renderer.print_4x5") as small:
            render_nba_focus(game, {})
        labels = [call.args[1] for call in small.call_args_list]
        self.assertIn("PTS", labels)
        self.assertIn("REB", labels)
        self.assertIn("AST", labels)

    def test_mini_basketball_shrinks_the_play_and_shows_timeouts(self):
        game = _nba()
        game.last_play_text = "Victor Wembanyama makes three point jumper"
        game.last_play_type = "Jump Shot"
        game.last_play_athlete = "Victor Wembanyama"
        game.last_play_points = 3
        with patch("common.board.board_width", return_value=192), \
             patch("nba.focus_renderer.print_4x5_centered") as small, \
             patch("nba.focus_renderer.print_gfx_5x7_centered") as large:
            image = render_nba_focus(game, {})
        play = [call.args[1] for call in small.call_args_list]
        clock = [call.args[1] for call in large.call_args_list]
        self.assertEqual(play, ["WEMBANYAM 3PT"])
        self.assertTrue(any(text.startswith("Q4") for text in clock))
        self.assertFalse(any("3PT" in text for text in clock))
        self.assertEqual(image.getpixel((35, MINI_TIMEOUT_Y)), (255, 255, 255))
        self.assertNotEqual(image.getpixel((51, MINI_TIMEOUT_Y)), (255, 255, 255))
        self.assertEqual(image.getpixel((130, MINI_TIMEOUT_Y)), (255, 255, 255))
        empty = 130 + 3 * (MINI_PIP_W + MINI_PIP_GAP)
        self.assertNotEqual(image.getpixel((empty, MINI_TIMEOUT_Y)), (255, 255, 255))

        with patch("nba.focus_renderer.print_gfx_5x7_centered") as large, \
             patch("nba.focus_renderer.print_4x5_centered") as small:
            render_nba_focus(game, {})
        self.assertIn("WEMBANYAMA 3PT", [call.args[1] for call in large.call_args_list])
        self.assertNotIn("3PT", " ".join(call.args[1] for call in small.call_args_list))
        self.assertEqual(_mini_timeout_width(7), 27)

    def test_full_board_stays_six_panels_after_a_short_render(self):
        with patch("common.board.board_width", return_value=192):
            render_nba_focus(_nba(), {})
        image = render_nba_focus(_nba(), {})
        self.assertEqual(image.size, (FULL_WIDTH, 32))
