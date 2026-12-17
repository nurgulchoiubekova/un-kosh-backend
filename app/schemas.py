from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "ҮН КОШ — MBANK Kyrgyz Voice AI Platform"
    version: str = "1.0.0"
    database: str
    ffmpeg_available: bool
    audio_target_spec: str = "16000 Hz, 1 ch (Mono), 16-bit PCM WAV"


class PromptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    category: str
    text: str
    difficulty: str = "medium"
    points: int = Field(description="Points awarded when a recording for this prompt is approved")
    points_reward: int = Field(description="Alias for points (backward-compatible with mobile client)")
    domain: str
    hint: Optional[str] = None
    is_active: bool = True
    created_at: datetime


class PromptCreate(BaseModel):
    text: str = Field(..., description="Kyrgyz phrase or sentence text")
    category: str = Field(default="STT", description="STT or TTS")
    difficulty: str = Field(default="medium", description="easy, medium, or hard")
    points: Optional[int] = Field(
        default=None,
        ge=1,
        le=1000,
        description="Defaults to 10 for STT, 20 for TTS",
    )
    domain: str = Field(default="banking")
    hint: Optional[str] = None

    @field_validator("text")
    @classmethod
    def validate_text_not_empty(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Prompt text must not be empty.")
        return cleaned

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        cleaned = (v or "").strip().upper()
        if cleaned not in ("STT", "TTS"):
            raise ValueError("category must be 'STT' or 'TTS'.")
        return cleaned

    @field_validator("difficulty")
    @classmethod
    def validate_difficulty(cls, v: str) -> str:
        cleaned = (v or "medium").strip().lower()
        if cleaned not in ("easy", "medium", "hard"):
            raise ValueError("difficulty must be 'easy', 'medium', or 'hard'.")
        return cleaned


class PromptBulkCreate(BaseModel):
    texts: Union[List[str], str] = Field(
        ...,
        description="Newline-separated string or list of Kyrgyz sentences to add in bulk",
    )
    category: str = Field(default="STT", description="STT or TTS")
    difficulty: str = Field(default="medium", description="easy, medium, or hard")
    points: Optional[int] = Field(
        default=None,
        ge=1,
        le=1000,
        description="Defaults to 10 for STT, 20 for TTS",
    )
    domain: str = Field(default="banking")

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        cleaned = (v or "").strip().upper()
        if cleaned not in ("STT", "TTS"):
            raise ValueError("category must be 'STT' or 'TTS'.")
        return cleaned

    @field_validator("difficulty")
    @classmethod
    def validate_difficulty(cls, v: str) -> str:
        cleaned = (v or "medium").strip().lower()
        if cleaned not in ("easy", "medium", "hard"):
            raise ValueError("difficulty must be 'easy', 'medium', or 'hard'.")
        return cleaned


class PromptBulkCreateResponse(BaseModel):
    created_count: int
    category: str
    difficulty: str
    points: int
    prompts: List[PromptOut]


class PromptDeleteResponse(BaseModel):
    deleted: bool = True
    id: int
    message: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_name: str
    department: str
    region: str
    points: int
    recordings_count: int
    approved_count: int
    created_at: datetime


class RecordingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: Optional[int] = None
    prompt_id: Optional[int] = None
    category: str
    prompt_text: str
    user_name: str
    department: str
    region: str
    filename: str
    audio_url: str = Field(description="Full playback URL to the normalized 16kHz Mono WAV file")
    audio_path: str = Field(description="Relative URL path under /uploads")
    sample_rate: int
    channels: int
    bit_depth: int
    duration_sec: float
    file_size_bytes: int
    normalization_engine: str
    status: str
    status_label: str
    points_awarded: int
    reviewer_note: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None


class RecordingReviewUpdate(BaseModel):
    status: Literal["approved", "rejected", "pending"]
    reviewer_note: Optional[str] = None


class UserLeaderboardEntry(BaseModel):
    rank: int
    user_id: int
    user_name: str
    department: str
    region: str
    points: int
    total_recordings: int
    approved_recordings: int
    pending_recordings: int
    total_duration_sec: float


class DepartmentLeaderboardEntry(BaseModel):
    rank: int
    department: str
    contributors_count: int
    points: int
    total_recordings: int
    approved_recordings: int
    total_duration_sec: float


class PlatformSummary(BaseModel):
    total_recordings: int
    approved_recordings: int
    pending_recordings: int
    rejected_recordings: int
    total_duration_sec: float
    total_contributors: int
    total_points_awarded: int


class LeaderboardResponse(BaseModel):
    users: List[UserLeaderboardEntry]
    departments: List[DepartmentLeaderboardEntry]
    summary: PlatformSummary
