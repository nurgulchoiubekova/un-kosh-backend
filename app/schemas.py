from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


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
    domain: str
    hint: Optional[str] = None
    points_reward: int = Field(description="Points awarded when a recording for this prompt is approved")
    is_active: bool = True
    created_at: datetime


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
