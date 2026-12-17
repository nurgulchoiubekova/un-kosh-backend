from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


STATUS_LABELS = {
    "pending": "Текшерилүүдө",
    "approved": "Кабыл алынды",
    "rejected": "Кайра жаздыруу",
}

ALLOWED_CATEGORIES = ("STT", "TTS")

CATEGORY_POINTS = {
    "STT": 10,
    "TTS": 20,
}


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_name: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    department: Mapped[str] = mapped_column(String(120), index=True, default="Жалпы", nullable=False)
    region: Mapped[str] = mapped_column(String(120), index=True, default="Бишкек", nullable=False)
    points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recordings_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    approved_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    recordings: Mapped[List["Recording"]] = relationship("Recording", back_populates="user")


class Prompt(Base):
    __tablename__ = "prompts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    category: Mapped[str] = mapped_column(String(16), index=True, nullable=False)  # "STT" or "TTS"
    text: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)  # easy | medium | hard
    points: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    domain: Mapped[str] = mapped_column(String(64), default="banking", nullable=False)
    hint: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    recordings: Mapped[List["Recording"]] = relationship("Recording", back_populates="prompt")


class Recording(Base):
    __tablename__ = "recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    prompt_id: Mapped[Optional[int]] = mapped_column(ForeignKey("prompts.id"), index=True, nullable=True)

    category: Mapped[str] = mapped_column(String(16), index=True, nullable=False)  # "STT" or "TTS"
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)

    user_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    department: Mapped[str] = mapped_column(String(120), index=True, default="Жалпы", nullable=False)
    region: Mapped[str] = mapped_column(String(120), index=True, default="Бишкек", nullable=False)

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    sample_rate: Mapped[int] = mapped_column(Integer, default=16000, nullable=False)
    channels: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    bit_depth: Mapped[int] = mapped_column(Integer, default=16, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    normalization_engine: Mapped[str] = mapped_column(String(32), default="ffmpeg", nullable=False)

    status: Mapped[str] = mapped_column(String(24), index=True, default="pending", nullable=False)
    status_label: Mapped[str] = mapped_column(String(64), default="Текшерилүүдө", nullable=False)
    points_awarded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reviewer_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[Optional["User"]] = relationship("User", back_populates="recordings")
    prompt: Mapped[Optional["Prompt"]] = relationship("Prompt", back_populates="recordings")
