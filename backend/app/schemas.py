from pydantic import BaseModel, Field


class UpdateRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    event_id: int = Field(..., ge=1, le=10)
    score: int = Field(..., ge=0)
