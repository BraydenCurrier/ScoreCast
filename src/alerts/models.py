from dataclasses import dataclass

from alerts.touchdown_intro import INTRO_SECONDS

CHANT_WORD_SECONDS = 0.85
CHANT_BLANK_SECONDS = 0.25


@dataclass(frozen=True)
class PossessionAlert:
    game_id: str
    league: str
    alert_type: str
    team: str
    opponent: str
    headline: str
    detail: str
    possession_label: str
    chant: tuple[str, ...]
    primary: tuple[int, int, int]
    accent: tuple[int, int, int]
    down: int
    distance: int
    yardline_side: str
    yardline_number: int
    quarter: int
    clock: str
    created_at: float
    chant_frame_seconds: float
    details_frame_seconds: float
    is_player_alert: bool = False
    play_text: str = ""
    player_name: str = ""
    away: str = ""
    home: str = ""
    away_score: int = 0
    home_score: int = 0
    chant_enabled: bool = False

    def chant_words(self) -> tuple[str, ...]:
        if not self.chant_enabled:
            return ()

        return tuple(
            str(word).strip().upper()
            for word in self.chant
            if str(word).strip()
        )

    @property
    def intro_seconds(self) -> float:
        if str(self.alert_type or "").upper() == "TOUCHDOWN":
            return INTRO_SECONDS
        return 0.0

    @property
    def total_duration(self) -> float:
        chant_duration = len(self.chant_words()) * (
            CHANT_WORD_SECONDS + CHANT_BLANK_SECONDS
        )

        return (
            self.intro_seconds
            + chant_duration
            + max(1.0, self.details_frame_seconds)
        )