"""Focus mode plays only the touchdown animation unless alerts are on."""

import unittest

from alerts.focus_touchdown import FocusTouchdownController
from alerts.teams import get_team_alert
from alerts.touchdown_intro import INTRO_SECONDS
from nfl.models import FootballGame


def _game(**overrides):
    values = dict(
        away="GB",
        home="DET",
        status="STATUS_IN_PROGRESS",
        start_time="",
        away_score=7,
        home_score=0,
        away_wins=0,
        away_losses=0,
        home_wins=0,
        home_losses=0,
        quarter=1,
        clock="10:00",
        possession="GB",
        down=1,
        distance=10,
        yardline_side="DET",
        yardline_number=20,
        event_id="focus-1",
        last_play_text="Love pass to Reed for 20 yards",
    )
    values.update(overrides)
    return FootballGame(**values)


class FocusTouchdownTests(unittest.TestCase):
    def test_focus_plays_only_the_animation_when_alerts_are_off(self):
        controller = FocusTouchdownController()
        game = _game()
        self.assertIsNone(controller.frame([game], {}, now=10.0))

        scored = _game(
            away_score=13,
            last_play_text="Love pass to Reed for 12 yard touchdown",
        )
        frame = controller.frame([scored], {}, now=11.0)
        self.assertIsNotNone(frame)
        self.assertEqual(frame.image.size[1], 32)
        self.assertEqual(frame.accent[0], get_team_alert("GB").primary)
        self.assertEqual(frame.identity[0], "focus-touchdown")

        still = controller.frame([scored], {}, now=11.0 + INTRO_SECONDS - 0.1)
        self.assertIsNotNone(still)
        self.assertIsNone(
            controller.frame([scored], {}, now=11.0 + INTRO_SECONDS)
        )

    def test_focus_leaves_the_touchdown_to_alerts_when_the_team_is_watched(self):
        controller = FocusTouchdownController()
        settings = {
            "alerts": {
                "enabled": True,
                "touchdown_enabled": True,
                "teams": {"nfl": ["GB"]},
            }
        }
        game = _game()
        controller.frame([game], settings, now=10.0)
        scored = _game(
            away_score=14,
            last_play_text="Love rush for 8 yards, touchdown",
        )
        self.assertIsNone(controller.frame([scored], settings, now=12.0))

    def test_field_goals_do_not_start_the_touchdown_animation(self):
        controller = FocusTouchdownController()
        game = _game()
        controller.frame([game], {}, now=10.0)
        scored = _game(
            away_score=10,
            last_play_text="McManus 42 yard field goal is good",
        )
        self.assertIsNone(controller.frame([scored], {}, now=12.0))


if __name__ == "__main__":
    unittest.main()
