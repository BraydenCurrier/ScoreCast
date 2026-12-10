"""Shared LED animation engine for GameLine Pro.

The display loop stays in charge of what is on the board. This package
only times, composites, and draws motion for the frame the loop already
chose. Future celebrations register a handler; nothing here plays one.
"""
