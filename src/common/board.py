"""Live width of the LED chain.

The full board is six 64-pixel panels. A short board is three. Full-screen
frames follow this width. Scrolling score cards keep their own layout and
simply pass through the shorter window.
"""

from __future__ import annotations

import os
import sys

PANEL_COLS = 64
BOARD_HEIGHT = 32
FULL_PANELS = 6
SHORT_PANELS = 3
FULL_WIDTH = FULL_PANELS * PANEL_COLS


def normalize_panels(value) -> int:
    try:
        panels = int(value)
    except (TypeError, ValueError):
        return FULL_PANELS
    if panels == SHORT_PANELS:
        return SHORT_PANELS
    return FULL_PANELS


def board_panels(settings=None) -> int:
    from common.settings import get_developer_settings

    try:
        panels = get_developer_settings(settings).get("panels")
    except OSError:
        return FULL_PANELS
    return normalize_panels(panels)


def board_width(settings=None) -> int:
    return board_panels(settings) * PANEL_COLS


def short_board(settings=None) -> bool:
    return board_panels(settings) == SHORT_PANELS


def restore_focus(namespace, *, left, right, center_limit=None):
    """Put a focus renderer back on the full-board coordinates."""
    target = namespace if isinstance(namespace, dict) else namespace.__dict__
    target["FOCUS_WIDTH"] = FULL_WIDTH
    target["LEFT_PANEL_RIGHT"] = left
    target["RIGHT_PANEL_LEFT"] = right
    if center_limit is not None:
        target["CENTER_LIMIT"] = center_limit


def install_focus(namespace, *, left, right, center_limit=None, settings=None):
    """Point a focus renderer at the live board.

    The full board keeps the coordinates it was drawn with. The short
    board uses the same three columns, each half as wide.
    """
    target = namespace if isinstance(namespace, dict) else namespace.__dict__
    width = board_width(settings)
    if width >= FULL_WIDTH:
        target["FOCUS_WIDTH"] = FULL_WIDTH
        target["LEFT_PANEL_RIGHT"] = left
        target["RIGHT_PANEL_LEFT"] = right
        if center_limit is not None:
            target["CENTER_LIMIT"] = center_limit
        return width

    target["FOCUS_WIDTH"] = width
    target["LEFT_PANEL_RIGHT"] = 63
    target["RIGHT_PANEL_LEFT"] = width - 64
    if center_limit is not None:
        target["CENTER_LIMIT"] = max(
            24,
            target["RIGHT_PANEL_LEFT"] - target["LEFT_PANEL_RIGHT"] - 8,
        )
    return width


def relaunch_board() -> None:
    """Start the process again so the panel chain matches the new length."""
    if os.environ.get("INVOCATION_ID"):
        # scorecast.service uses Restart=always.
        os._exit(0)
    os.execv(sys.executable, [sys.executable, *sys.argv])
