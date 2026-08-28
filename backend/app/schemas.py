from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .config import EVENT_COUNT


class UpdateRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    event_id: int = Field(..., ge=1, le=EVENT_COUNT)
    score: int = Field(..., ge=0)
    school: str | None = Field(default=None, max_length=200)


class TeamRenameRequest(BaseModel):
    old_username: str = Field(..., min_length=1, max_length=100)
    new_username: str = Field(..., min_length=1, max_length=100)
    event_id: int = Field(..., ge=1, le=EVENT_COUNT)


class ScoreDeleteRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    event_id: int = Field(..., ge=1, le=EVENT_COUNT)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=256)


class ModeratorCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(..., min_length=8, max_length=256)
    event_id: int = Field(..., ge=1, le=EVENT_COUNT)


class ModeratorUpdateRequest(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=256)
    active: bool | None = None


class GridboardConnectRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=200)
    registration_code: str | None = Field(default=None, max_length=256)


class GridboardEventConnectRequest(BaseModel):
    event: str = Field(..., min_length=1, max_length=100)


class FinalWinnerEntry(BaseModel):
    rank: int = Field(..., ge=1, le=5)
    school: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)


class GridboardUpdateRequest(BaseModel):
    mode: Literal[
        "next_event",
        "current_event",
        "trailer",
        "looping_trailer",
        "break",
        "single_leaderboard",
        "multi_leaderboard",
        "winner",
        "final_winner",
        "tams",
    ]
    event_id: int | None = Field(default=None, ge=1, le=EVENT_COUNT)
    event_ids: list[int] = Field(default_factory=list, max_length=8)
    message: str | None = Field(default=None, max_length=500)
    sub_message: str | None = Field(default=None, max_length=200)
    start_time: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    board_ids: list[int] = Field(default_factory=list, max_length=100)
    final_winners: list[FinalWinnerEntry] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_mode(self):
        if self.mode in {"next_event", "current_event", "single_leaderboard", "winner", "trailer", "looping_trailer"} and not self.event_id:
            raise ValueError("event_id is required for this display mode")
        if self.mode == "multi_leaderboard" and not self.event_ids:
            raise ValueError("Select at least one event (max 8)")
        if any(event < 1 or event > EVENT_COUNT for event in self.event_ids):
            raise ValueError("Invalid event id")
        if self.mode == "break" and not self.message:
            raise ValueError("message is required for break mode")
        if self.mode == "tams" and not self.title:
            raise ValueError("title is required for TAMS mode")
        if self.mode == "final_winner":
            if not self.final_winners:
                raise ValueError("At least one winner entry is required for final_winner mode")
            ranks = [w.rank for w in self.final_winners]
            if len(ranks) != len(set(ranks)):
                raise ValueError("Duplicate ranks are not allowed")
        return self


class SettingsUpdateRequest(BaseModel):
    header_text: str = Field(..., min_length=1, max_length=60)


class EventVenueUpdateRequest(BaseModel):
    venue: str = Field(default="", max_length=200)
