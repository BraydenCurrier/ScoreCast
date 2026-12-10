"""Animation engine tests.

Clocks are injected and frames are tiny images, so nothing here needs
the LED panel.
"""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from common.animations.composite import choose_effect, composite
from common.animations.display import DisplayDirector, strip_identity
from common.animations.easing import (
    ease_in_out_cubic,
    ease_out_cubic,
    ease_out_quad,
    linear,
)
from common.animations.engine import (
    PRIORITY_ALERT,
    PRIORITY_SCORE,
    PRIORITY_TRANSITION,
    Animation,
    Channel,
    EventDeduper,
    request_celebration,
    reset_engine,
    set_board_priority,
)
from common.animations.score import (
    animations_active,
    cancel_score,
    note_published_scores,
    observe,
    paint_score,
    reset_scores,
    score_frame_token,
    retain_scores,
    set_clock,
    slides,
    suppress_score_animations,
)
from common.animations.settings import (
    animation_settings_from_form,
    resolve_animation_settings,
)
from common.animations.startup import render_startup_frame
from common.fonts import print_gfx_5x7
from common.settings import clear_settings_cache, load_settings, update_settings


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


class EasingTests(unittest.TestCase):
    def test_endpoints_and_order(self):
        curves = (linear, ease_out_quad, ease_out_cubic, ease_in_out_cubic)
        for curve in curves:
            self.assertEqual(curve(-1), 0.0)
            self.assertEqual(curve(0), 0.0)
            self.assertEqual(curve(1), 1.0)
            self.assertEqual(curve(2), 1.0)
            self.assertLess(curve(0.2), curve(0.8))

    def test_score_curve_matches_the_old_football_ease(self):
        self.assertAlmostEqual(ease_out_cubic(0.5), 1.0 - (0.5 ** 3))


class ChannelTests(unittest.TestCase):
    def test_lower_priority_does_not_replace_an_alert(self):
        channel = Channel()
        alert = Animation(key="alert", duration=1, priority=PRIORITY_ALERT, now=0)
        score = Animation(key="score", duration=1, priority=PRIORITY_SCORE, now=0.1)
        self.assertTrue(channel.play(alert))
        self.assertFalse(channel.play(score))
        self.assertIs(channel.active(0.2), alert)

    def test_higher_priority_cancels_the_current_animation(self):
        channel = Channel()
        score = Animation(key="score", duration=1, priority=PRIORITY_SCORE, now=0)
        alert = Animation(key="alert", duration=1, priority=PRIORITY_ALERT, now=0.2)
        channel.play(score)
        self.assertTrue(channel.play(alert))
        self.assertTrue(score.cancelled)
        self.assertIs(channel.active(0.3), alert)

    def test_completion_clears_the_track(self):
        channel = Channel()
        animation = Animation(
            key="move",
            duration=0.3,
            priority=PRIORITY_TRANSITION,
            now=0,
        )
        channel.play(animation)
        self.assertIsNone(channel.active(0.3))
        self.assertTrue(animation.finished)


class DeduperTests(unittest.TestCase):
    def test_repeated_token_is_ignored_and_the_map_stays_bounded(self):
        deduper = EventDeduper(limit=3)
        self.assertTrue(deduper.accept("game", (0, 0)))
        self.assertFalse(deduper.accept("game", (0, 0)))
        self.assertTrue(deduper.accept("game", (1, 0)))
        for index in range(5):
            deduper.accept(f"other-{index}", index)
        self.assertLessEqual(len(deduper), 3)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        reset_scores()
        reset_engine()
        self.clock = Clock(10)
        set_clock(self.clock)

    def tearDown(self):
        set_clock(None)
        reset_scores()
        reset_engine()

    def test_initial_values_and_repeats_do_not_animate(self):
        shown, incoming, _progress, _celebrate = observe("g", "away", 0, now=1)
        self.assertEqual((shown, incoming), (0, None))
        shown, incoming, _progress, _celebrate = observe("g", "away", 0, now=1)
        self.assertIsNone(incoming)
        shown, incoming, progress, celebrate = observe("g", "away", 3, now=1)
        self.assertEqual(shown, 0)
        self.assertEqual(incoming, 3)
        self.assertLess(progress, 0.05)
        self.assertTrue(celebrate)
        started = slides[("g", "away")]["start"]
        observe("g", "away", 3, now=1.05)
        self.assertEqual(slides[("g", "away")]["start"], started)
        self.clock.now = 1.05
        self.assertTrue(animations_active())

    def test_a_correction_slides_without_a_celebration(self):
        observe("g", "home", 7, now=1)
        observe("g", "home", 7, now=1)
        _shown, incoming, _progress, celebrate = observe("g", "home", 6, now=1)
        self.assertEqual(incoming, 6)
        self.assertFalse(celebrate)

    def test_a_second_change_waits_then_plays(self):
        observe("g", "away", 1, now=0)
        observe("g", "away", 1, now=0)
        observe("g", "away", 2, now=0)
        observe("g", "away", 5, now=0.05)
        self.assertEqual(slides[("g", "away")]["to"], 2)
        self.assertEqual(slides[("g", "away")]["target"], 5)
        # Frames stay inside the visibility gap, the same way the
        # focus board repaints, so the first slide is allowed to finish.
        now = 0.05
        while slides[("g", "away")]["to"] == 2 and now < 2:
            now += 0.05
            shown, incoming, progress, _celebrate = observe("g", "away", 5, now=now)
        self.assertEqual((shown, incoming, progress), (2, 5, 0.0))
        now += 0.05
        while slides[("g", "away")]["playing"] and now < 4:
            now += 0.05
            shown, incoming, _progress, _celebrate = observe("g", "away", 5, now=now)
        self.assertEqual(shown, 5)
        self.assertIsNone(incoming)
        self.assertFalse(animations_active())

    def test_cancel_lands_on_the_latest_value(self):
        observe("g", "away", 1, now=0)
        observe("g", "away", 1, now=0)
        observe("g", "away", 4, now=0)
        cancel_score("g", "away")
        self.assertFalse(slides[("g", "away")]["playing"])
        self.assertEqual(slides[("g", "away")]["shown"], 4)

    def test_other_numbers_use_their_own_state(self):
        observe("g", "away", 1, now=0, component="points")
        observe("g", "away", 1, now=0, component="points")
        observe("g", "away", 9, now=0)
        self.assertIn(("g", "points", "away"), slides)
        self.assertIn(("g", "away"), slides)
        self.assertFalse(slides[("g", "points", "away")]["playing"])

    def test_disabled_scores_match_a_static_draw(self):
        image = Image.new("RGB", (32, 16), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        paint_score(
            image, draw,
            game_id="g",
            part="away",
            score=12,
            x=2,
            y=2,
            color=(255, 235, 0),
            align="left",
            font="5x7",
            settings={"developer": {"score_slide": False}},
        )
        still = Image.new("RGB", (32, 16), (0, 0, 0))
        print_gfx_5x7(ImageDraw.Draw(still), "12", 2, 2, (255, 235, 0))
        self.assertEqual(image.tobytes(), still.tobytes())

    def test_a_draw_error_falls_back_instead_of_raising(self):
        image = Image.new("RGB", (20, 12), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        with patch("common.animations.score.observe", side_effect=RuntimeError("boom")):
            paint_score(
                image, draw,
                game_id="g",
                part="away",
                score=4,
                x=1,
                y=1,
                color=(255, 255, 255),
                settings={},
            )
        self.assertGreater(sum(image.tobytes()), 0)

    def test_publish_dedupes_and_does_not_celebrate_the_first_snapshot(self):
        game = type("BaseballGame", (), {})()
        game.away = "NYY"
        game.home = "BOS"
        game.event_id = "100"
        game.away_score = 0
        game.home_score = 1
        note_published_scores([game], settings={})
        self.assertFalse(animations_active())
        note_published_scores([game], settings={})
        self.assertFalse(animations_active())
        game.away_score = 2
        note_published_scores([game], settings={})
        self.assertTrue(animations_active())

    def test_suppress_and_stale_games_are_cleaned_up(self):
        observe("keep", "away", 1, now=0)
        observe("keep", "away", 1, now=0)
        observe("old", "home", 1, now=0)
        slides[("old", "home")]["last_seen"] = 0
        suppress_score_animations()
        self.assertFalse(animations_active())
        retain_scores(["keep"], now=1000)
        self.assertNotIn(("old", "home"), slides)

    def test_an_unpainted_slide_ends_on_its_own(self):
        self.clock.now = 0
        observe("offscreen", "home", 1, now=0)
        observe("offscreen", "home", 1, now=0)
        observe("offscreen", "home", 4, now=0)
        self.assertTrue(animations_active())
        self.assertIsNotNone(score_frame_token(now=0.1))
        self.clock.now = 5
        self.assertFalse(animations_active())
        self.assertIsNone(score_frame_token())
        self.assertEqual(slides[("offscreen", "home")]["shown"], 4)


class TransitionTests(unittest.TestCase):
    def test_effects_are_chosen_from_the_change(self):
        self.assertEqual(
            choose_effect(("ticker", "nfl"), ("focus", "nfl", "1"), False),
            "wipe",
        )
        self.assertEqual(
            choose_effect(("focus", "nfl", "1"), ("focus", "nfl", "2"), False),
            "vertical",
        )
        self.assertEqual(
            choose_effect(("focus", "nfl", "1"), ("focus", "nba", "3"), True),
            "diagonal",
        )
        self.assertEqual(choose_effect(("alert", "a"), ("ticker",), False), "vertical")
        self.assertEqual(
            strip_identity(["nfl", "nfl"]),
            ("ticker", "nfl"),
        )
        self.assertEqual(strip_identity(["nfl", "nba"]), ("ticker",))
        self.assertEqual(strip_identity(["fantasy"]), ("board", "fantasy"))

    def test_wipe_is_pixel_exact(self):
        source = Image.new("RGB", (4, 1), (255, 0, 0))
        dest = Image.new("RGB", (4, 1), (0, 0, 255))
        frame = composite("wipe", source, dest, 0.5)
        self.assertEqual(
            [frame.getpixel((x, 0)) for x in range(4)],
            [(0, 0, 255), (0, 0, 255), (255, 0, 0), (255, 0, 0)],
        )
        self.assertEqual(composite("wipe", source, dest, 0).tobytes(), source.tobytes())
        self.assertEqual(composite("wipe", source, dest, 1).tobytes(), dest.tobytes())

    def test_vertical_slide_and_reveal_use_whole_pixels(self):
        source = Image.new("RGB", (2, 4), (255, 0, 0))
        dest = Image.new("RGB", (2, 4), (0, 255, 0))
        slid = composite("vertical", source, dest, 0.5)
        self.assertEqual(slid.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(slid.getpixel((0, 3)), (0, 255, 0))
        opened = composite("reveal", source, dest, 1)
        self.assertEqual(opened.tobytes(), dest.tobytes())

    def test_diagonal_frame_is_fast_enough_for_the_matrix(self):
        source = Image.new("RGB", (384, 32), (8, 12, 20))
        dest = Image.new("RGB", (384, 32), (20, 20, 24))
        started = time.perf_counter()
        frame = composite(
            "diagonal",
            source,
            dest,
            0.4,
            accent=((200, 20, 30), (10, 40, 140)),
        )
        elapsed = time.perf_counter() - started
        self.assertEqual(frame.size, (384, 32))
        self.assertLess(elapsed, 0.08)
        self.assertNotEqual(frame.tobytes(), source.tobytes())
        self.assertNotEqual(frame.tobytes(), dest.tobytes())


class DirectorTests(unittest.TestCase):
    def test_a_mode_change_snaps_to_the_destination(self):
        director = DisplayDirector()
        source = Image.new("RGB", (8, 2), (0, 0, 0))
        dest = Image.new("RGB", (8, 2), (255, 255, 255))
        director.seed(source, ("startup",))
        first = director.show(dest, ("ticker", "nfl"), now=0, settings={})
        self.assertIs(first, dest)
        self.assertFalse(director.active)
        held = director.show(dest, ("ticker", "nfl"), now=6, settings={})
        self.assertIs(held, dest)

    def test_reduced_motion_and_off_skip_the_blend(self):
        director = DisplayDirector()
        source = Image.new("RGB", (4, 1), (1, 2, 3))
        dest = Image.new("RGB", (4, 1), (4, 5, 6))
        director.seed(source, ("focus", "nfl", "1"))
        shown = director.show(
            dest,
            ("ticker", "nfl"),
            now=0,
            settings={"animations": {"reduced_motion": True}},
        )
        self.assertIs(shown, dest)
        director.seed(source, ("focus", "nfl", "1"))
        shown = director.show(
            dest,
            ("focus", "nba", "2"),
            now=1,
            settings={"animations": {"preset": "off"}},
        )
        self.assertIs(shown, dest)
        director.seed(source, ("ticker", "nfl"))
        shown = director.show(
            dest,
            ("alert", "goal"),
            now=2,
            settings={
                "animations": {
                    "preset": "balanced",
                    "transitions": False,
                    "alerts": True,
                }
            },
        )
        self.assertIs(shown, dest)
        self.assertFalse(director.active)

    def test_cancel_and_a_new_mode_interrupt(self):
        director = DisplayDirector()
        first = Image.new("RGB", (6, 1), (255, 0, 0))
        second = Image.new("RGB", (6, 1), (0, 255, 0))
        third = Image.new("RGB", (6, 1), (0, 0, 255))
        director.seed(first, ("ticker", "nfl"))
        director.show(second, ("focus", "nfl", "a"), now=0, settings={})
        self.assertFalse(director.active)
        director.cancel()
        self.assertFalse(director.active)

        director.seed(first, ("ticker", "nfl"))
        shown = director.show(second, ("focus", "nfl", "a"), now=0, settings={})
        self.assertIs(shown, second)
        director.show(third, ("alert", "goal"), now=0.12, settings={})
        self.assertEqual(director.identity[0], "alert")
        self.assertFalse(director.active)
        finished = director.show(third, ("alert", "goal"), now=5, settings={})
        self.assertEqual(finished.tobytes(), third.tobytes())

    def test_a_broken_effect_returns_the_still_frame(self):
        director = DisplayDirector()
        source = Image.new("RGB", (4, 1), (0, 0, 0))
        dest = Image.new("RGB", (4, 1), (9, 9, 9))
        director.seed(source, ("startup",))
        with patch(
            "common.animations.display.composite",
            side_effect=RuntimeError("composite"),
        ):
            shown = director.show(dest, ("ticker",), now=0, settings={})
        self.assertIs(shown, dest)

    def test_alerts_block_celebration_hooks(self):
        calls = []
        from common.animations.engine import hooks

        hooks.register("score-change", lambda game_id, payload: calls.append(game_id))
        set_board_priority(PRIORITY_ALERT)
        self.assertFalse(request_celebration("score-change", "g"))
        set_board_priority(PRIORITY_SCORE)
        self.assertTrue(request_celebration("score-change", "g"))
        self.assertEqual(calls, ["g"])
        self.assertFalse(request_celebration("touchdown", "g"))
        hooks.clear()


class StartupTests(unittest.TestCase):
    def test_the_intro_moves_and_the_still_frame_does_not(self):
        early = render_startup_frame(384, 32, "SCORES", 0.05, animated=True)
        later = render_startup_frame(384, 32, "SCORES", 0.45, animated=True)
        self.assertEqual(early.size, (384, 32))
        self.assertNotEqual(early.tobytes(), later.tobytes())
        still_a = render_startup_frame(128, 32, "NETWORK", 0.1, animated=False)
        still_b = render_startup_frame(128, 32, "NETWORK", 4.0, animated=False)
        self.assertEqual(still_a.tobytes(), still_b.tobytes())
        other = render_startup_frame(128, 32, "BETS", 4.0, animated=False)
        self.assertNotEqual(still_a.tobytes(), other.tobytes())


class SettingsTests(unittest.TestCase):
    def test_an_old_file_gains_balanced_without_losing_brightness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "settings.json"
            path.write_text(json.dumps({"brightness": 55}), encoding="utf-8")
            with (
                patch("common.settings.SETTINGS_DIR", root),
                patch("common.settings.SETTINGS_FILE", path),
            ):
                clear_settings_cache()
                loaded = load_settings()
                self.assertEqual(loaded["brightness"], 55)
                self.assertEqual(loaded["animations"]["preset"], "balanced")
                self.assertTrue(loaded["animations"]["scores"])
                saved = update_settings({
                    "animations": animation_settings_from_form({
                        "animation_preset": "off",
                        "animation_speed": "faster",
                        "animation_reduced": "1",
                        "animations_form": "1",
                    })
                })
                clear_settings_cache()
                again = load_settings()
            self.assertEqual(saved["brightness"], 55)
            self.assertEqual(again["animations"]["preset"], "off")
            self.assertFalse(again["animations"]["transitions"])
            self.assertFalse(again["animations"]["scores"])
            self.assertEqual(again["animations"]["speed"], "faster")
            self.assertTrue(again["animations"]["reduced_motion"])
            prefs = resolve_animation_settings(again)
            self.assertFalse(prefs.score_motion)
            self.assertFalse(prefs.startup_motion)

    def test_broadcast_keeps_an_individual_switch(self):
        prefs = resolve_animation_settings({
            "animations": {
                "preset": "broadcast",
                "transitions": True,
                "scores": False,
                "alerts": True,
                "startup": True,
                "speed": "slower",
            }
        })
        self.assertTrue(prefs.expressive)
        self.assertFalse(prefs.score_motion)
        self.assertGreater(prefs.transition_seconds(), 0.30)
        self.assertLessEqual(prefs.score_seconds(), 0.45)


if __name__ == "__main__":
    unittest.main()
