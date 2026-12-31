"""Touchdown intro frames for both board lengths."""

import unittest

from alerts.models import PossessionAlert
from alerts.renderer import render_possession_alert
from alerts.teams import get_team_alert
from alerts.touchdown_intro import INTRO_SECONDS, render_touchdown_intro


def _alert(**overrides):
    values = dict(
        game_id="test",
        league="nfl",
        alert_type="TOUCHDOWN",
        team="KC",
        opponent="BUF",
        headline="TOUCHDOWN",
        detail="12 YD TD",
        possession_label="CHIEFS BALL",
        chant=("TOUCH", "DOWN"),
        primary=(227, 24, 55),
        accent=(255, 184, 28),
        down=1,
        distance=10,
        yardline_side="BUF",
        yardline_number=12,
        quarter=2,
        clock="8:12",
        created_at=10.0,
        chant_frame_seconds=0.5,
        details_frame_seconds=5.0,
        chant_enabled=True,
    )
    values.update(overrides)
    return PossessionAlert(**values)


class TouchdownIntroTests(unittest.TestCase):
    def test_intro_moves_on_both_board_lengths(self):
        for width in (192, 384):
            early = render_touchdown_intro(0.18, width=width, height=32)
            wipe = render_touchdown_intro(0.70, width=width, height=32)
            title = render_touchdown_intro(2.20, width=width, height=32)
            self.assertEqual(early.size, (width, 32))
            self.assertEqual(wipe.size, (width, 32))
            self.assertNotEqual(early.tobytes(), wipe.tobytes())
            self.assertNotEqual(wipe.tobytes(), title.tobytes())

            opening = early.load()
            field_green = [
                opening[x, y]
                for y in range(32)
                for x in range(width)
                if opening[x, y][1] > opening[x, y][0] + 20
                and opening[x, y][1] > opening[x, y][2] + 20
            ]
            self.assertFalse(field_green)

            settled = render_touchdown_intro(
                2.50,
                width=width,
                height=32,
                primary=(227, 24, 55),
                accent=(255, 184, 28),
            )
            pixels = settled.load()
            # Settled bar: team-color end cap, bright letters in the middle.
            end = pixels[4 if width >= 280 else 2, 16]
            self.assertGreater(end[0], end[1])
            bright = [
                pixels[x, y]
                for y in range(8, 24)
                for x in range(width // 3, (2 * width) // 3)
                if sum(pixels[x, y]) > 600
            ]
            self.assertTrue(bright)

    def test_touchdown_alert_plays_the_intro_before_the_card(self):
        alert = _alert()
        self.assertGreater(alert.intro_seconds, 0.0)
        self.assertGreater(alert.total_duration, INTRO_SECONDS + 5.0)

        intro = render_possession_alert(alert, now=10.4)
        card = render_possession_alert(alert, now=10.0 + INTRO_SECONDS + 3.0)
        self.assertEqual(intro.size, card.size)
        self.assertNotEqual(intro.tobytes(), card.tobytes())

    def test_other_alerts_skip_the_intro(self):
        alert = _alert(alert_type="FIELD_GOAL", headline="FIELD GOAL")
        self.assertEqual(alert.intro_seconds, 0.0)

    def test_fill_and_settle_follow_the_scoring_team(self):
        for width in (192, 384):
            for team in ("KC", "GB", "BAL"):
                definition = get_team_alert(team)
                alert = _alert(
                    team=team,
                    opponent="DET" if team == "GB" else "BUF",
                    primary=definition.primary,
                    accent=definition.accent,
                )
                fill = render_touchdown_intro(
                    0.95,
                    width=width,
                    height=32,
                    primary=alert.primary,
                    accent=alert.accent,
                    alert=alert,
                )
                settled = render_touchdown_intro(
                    2.50,
                    width=width,
                    height=32,
                    primary=alert.primary,
                    accent=alert.accent,
                    alert=alert,
                )
                fill_px = fill.load()
                settled_px = settled.load()
                filled = [
                    fill_px[x, y]
                    for y in range(32)
                    for x in range(width)
                    if fill_px[x, y] == definition.primary
                ]
                self.assertTrue(filled, f"{team} fill on {width}")
                end = settled_px[4 if width >= 280 else 2, 16]
                self.assertEqual(end, definition.primary)

        packers = get_team_alert("GB")
        live = render_possession_alert(
            _alert(
                team="GB",
                opponent="DET",
                primary=packers.primary,
                accent=packers.accent,
            ),
            now=10.95,
        )
        pixels = live.load()
        green_fill = [
            pixels[x, y]
            for y in range(live.height)
            for x in range(live.width)
            if pixels[x, y] == packers.primary
        ]
        self.assertTrue(green_fill)

        ravens = get_team_alert("BAL")
        purple = render_touchdown_intro(
            0.95,
            width=384,
            height=32,
            primary=ravens.primary,
            accent=ravens.accent,
            alert=_alert(
                team="BAL",
                opponent="PIT",
                primary=ravens.primary,
                accent=ravens.accent,
            ),
        )
        purple_px = purple.load()
        purple_fill = [
            purple_px[x, y]
            for y in range(32)
            for x in range(384)
            if purple_px[x, y] == ravens.primary
        ]
        self.assertTrue(purple_fill)


if __name__ == "__main__":
    unittest.main()
