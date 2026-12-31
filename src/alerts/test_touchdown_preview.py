"""Touchdown preview uses the selected NFL team."""

import unittest
from unittest.mock import patch

from alerts.manager import PossessionAlertManager
from alerts.teams import get_team_alert


class TouchdownPreviewTests(unittest.TestCase):
    def test_preview_uses_the_selected_team_colors_and_chant(self):
        manager = PossessionAlertManager()
        with patch(
            "common.settings.get_settings",
            return_value={"alerts": {"chant_enabled": True}},
        ):
            self.assertTrue(manager.show_touchdown_preview(team="GB", now=1.0))

        alert = manager._active_alert
        packers = get_team_alert("GB")
        self.assertEqual(alert.team, "GB")
        self.assertEqual(alert.league, "nfl")
        self.assertEqual(alert.alert_type, "TOUCHDOWN")
        self.assertEqual(alert.primary, packers.primary)
        self.assertEqual(alert.accent, packers.accent)
        self.assertEqual(alert.chant, packers.chant)
        self.assertEqual(alert.possession_label, "PACKERS BALL")
        self.assertEqual(alert.home, "GB")
        self.assertNotEqual(alert.opponent, "GB")

    def test_preview_rejects_an_unknown_team(self):
        manager = PossessionAlertManager()
        with patch(
            "common.settings.get_settings",
            return_value={"alerts": {}},
        ):
            self.assertFalse(manager.show_touchdown_preview(team="ZZZ", now=1.0))
        self.assertIsNone(manager._active_alert)


if __name__ == "__main__":
    unittest.main()
