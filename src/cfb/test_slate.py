"""College football slate coverage. No network is used."""

import unittest
from datetime import date, datetime
from unittest.mock import patch

from cfb.api import cfb_event_on_slate, cfb_slate_range
from common.timezone import get_local_timezone


class CfbSlateTests(unittest.TestCase):
    def test_wednesday_night_game_is_inside_the_current_week(self):
        now = datetime(2026, 12, 30, 21, 44, tzinfo=get_local_timezone())
        start, end = cfb_slate_range(now)
        self.assertEqual(start, date(2026, 12, 29))
        self.assertEqual(end, date(2027, 1, 4))

        event = {
            "date": "2026-12-31T00:30Z",
            "status": {"type": {"state": "in"}},
        }
        with patch("cfb.api.get_local_timezone", return_value=get_local_timezone()):
            self.assertTrue(cfb_event_on_slate(event, start, end))

    def test_live_game_stays_after_the_week_rolls(self):
        event = {
            "date": "2026-10-20T03:30Z",
            "status": {"type": {"state": "in"}},
        }
        self.assertTrue(
            cfb_event_on_slate(event, date(2026, 10, 20), date(2026, 10, 26))
        )

    def test_finished_game_from_the_previous_week_is_left_off(self):
        event = {
            "date": "2026-10-19T23:00Z",
            "status": {"type": {"state": "post"}},
        }
        local_date = datetime.fromisoformat("2026-10-19T23:00:00+00:00").astimezone(
            get_local_timezone()
        ).date()
        if local_date < date(2026, 10, 20):
            self.assertFalse(
                cfb_event_on_slate(event, date(2026, 10, 20), date(2026, 10, 26))
            )


if __name__ == "__main__":
    unittest.main()
