from __future__ import annotations

from array import array
import logging
import os
import shutil
import struct
import subprocess
import tempfile
import uuid
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from fastapi import HTTPException, UploadFile

logger = logging.getLogger("unkosh.audio")

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
TARGET_SAMPLE_WIDTH = 2  # 16-bit PCM = 2 bytes

ALLOWED_EXTENSIONS = {".wav", ".m4a", ".webm", ".ogg", ".mp3", ".aac", ".mp4"}
ALLOWED_CONTENT_TYPE_PREFIXES = ("audio/", "video/webm", "application/octet-stream")


@dataclass
class NormalizedAudioResult:
    filename: str
    relative_path: str  # e.g. "wav/20261208_xxxx.wav" (relative to UPLOAD_DIR)
    disk_path: Path
    sample_rate: int
    channels: int
    bit_depth: int
    duration_sec: float
    file_size_bytes: int
    engine: str


def find_ffmpeg_binary() -> Optional[str]:
    """Locate ffmpeg in PATH or common Unix/macOS install locations."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_afconvert_binary() -> Optional[str]:
    """Locate macOS native CoreAudio converter as a secondary local fallback."""
    found = shutil.which("afconvert")
    if found:
        return found
    if os.path.isfile("/usr/bin/afconvert") and os.access("/usr/bin/afconvert", os.X_OK):
        return "/usr/bin/afconvert"
    return None


def is_ffmpeg_available() -> bool:
    return find_ffmpeg_binary() is not None


def _infer_extension(upload: UploadFile) -> str:
    raw_name = (upload.filename or "").strip().lower()
    ext = Path(raw_name).suffix.lower()
    if ext in ALLOWED_EXTENSIONS:
        return ext

    ctype = (upload.content_type or "").lower()
    if "webm" in ctype:
        return ".webm"
    if "m4a" in ctype or "mp4" in ctype or "aac" in ctype:
        return ".m4a"
    if "wav" in ctype or "wave" in ctype:
        return ".wav"
    if "ogg" in ctype:
        return ".ogg"
    if "mpeg" in ctype or "mp3" in ctype:
        return ".mp3"

    if ext:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext}'. Supported formats: .wav, .m4a, .webm",
        )
    return ".wav"


def inspect_wav_metadata(wav_path: Path) -> Tuple[int, int, int, float]:
    """Return (sample_rate, channels, bit_depth, duration_sec) from a PCM WAV file."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        duration = round(nframes / float(framerate), 3) if framerate > 0 else 0.0
        return framerate, channels, sampwidth * 8, duration


def _convert_with_ffmpeg(ffmpeg_bin: str, src_path: Path, dst_path: Path) -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_path),
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(TARGET_SAMPLE_RATE),
        "-acodec",
        "pcm_s16le",
        "-f",
        "wav",
        str(dst_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    if proc.returncode != 0 or not dst_path.exists() or dst_path.stat().st_size == 0:
        err_msg = (proc.stderr or proc.stdout or "Unknown ffmpeg error").strip()
        raise RuntimeError(f"ffmpeg conversion failed: {err_msg}")


def _convert_with_afconvert(afconvert_bin: str, src_path: Path, dst_path: Path) -> None:
    cmd = [
        afconvert_bin,
        "-f",
        "WAVE",
        "-d",
        f"LEI16@{TARGET_SAMPLE_RATE}",
        "-c",
        str(TARGET_CHANNELS),
        str(src_path),
        str(dst_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    if proc.returncode != 0 or not dst_path.exists() or dst_path.stat().st_size == 0:
        err_msg = (proc.stderr or proc.stdout or "Unknown afconvert error").strip()
        raise RuntimeError(f"afconvert conversion failed: {err_msg}")


def _normalize_pcm_wav_pure_python(src_path: Path, dst_path: Path) -> None:
    """
    Pure-Python fallback for normalizing an uncompressed PCM WAV file to
    16000 Hz, 1-channel Mono, 16-bit signed little-endian PCM WAV.
    Compatible with Python 3.9+ (including Python 3.13+ where audioop was removed).
    """
    with wave.open(str(src_path), "rb") as wf:
        if wf.getcomptype() != "NONE":
            raise ValueError(f"Compressed WAV format '{wf.getcomptype()}' requires ffmpeg")
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        src_rate = wf.getframerate()
        nframes = wf.getnframes()
        raw_bytes = wf.readframes(nframes)

    if nchannels < 1 or src_rate <= 0:
        raise ValueError("Invalid WAV header parameters")

    # Fast path: already 16kHz, Mono, 16-bit PCM
    if nchannels == TARGET_CHANNELS and sampwidth == TARGET_SAMPLE_WIDTH and src_rate == TARGET_SAMPLE_RATE:
        with wave.open(str(dst_path), "wb") as out_wf:
            out_wf.setnchannels(TARGET_CHANNELS)
            out_wf.setsampwidth(TARGET_SAMPLE_WIDTH)
            out_wf.setframerate(TARGET_SAMPLE_RATE)
            out_wf.writeframes(raw_bytes)
        return

    total_samples = nframes * nchannels
    if total_samples == 0 or len(raw_bytes) == 0:
        with wave.open(str(dst_path), "wb") as out_wf:
            out_wf.setnchannels(TARGET_CHANNELS)
            out_wf.setsampwidth(TARGET_SAMPLE_WIDTH)
            out_wf.setframerate(TARGET_SAMPLE_RATE)
            out_wf.writeframes(b"")
        return

    # Decode PCM samples into compact signed 16-bit array [-32768, 32767] (handles multi-minute interviews cleanly)
    decoded = array("h")
    if sampwidth == 2:
        actual_count = len(raw_bytes) // 2
        decoded.frombytes(raw_bytes[: actual_count * 2])
        if os.sys.byteorder != "little":
            decoded.byteswap()
    elif sampwidth == 1:
        decoded.extend(((b - 128) << 8) for b in raw_bytes)
    elif sampwidth == 3:
        for idx in range(0, len(raw_bytes) - 2, 3):
            # Take upper 16 bits of 24-bit signed little-endian PCM
            val = raw_bytes[idx + 1] | (raw_bytes[idx + 2] << 8)
            if val >= 0x8000:
                val -= 0x10000
            decoded.append(val)
    elif sampwidth == 4:
        actual_count = len(raw_bytes) // 4
        ints32 = struct.unpack(f"<{actual_count}i", raw_bytes[: actual_count * 4])
        decoded.extend(max(-32768, min(32767, v >> 16)) for v in ints32)
    else:
        raise ValueError(f"Unsupported PCM sample width: {sampwidth} bytes")

    # Mix down multi-channel audio to 1 channel (Mono)
    if nchannels == 1:
        mono = decoded
    else:
        usable = (len(decoded) // nchannels) * nchannels
        mono = array(
            "h",
            (int(sum(decoded[i : i + nchannels]) / nchannels) for i in range(0, usable, nchannels)),
        )

    # Resample to 16000 Hz using linear interpolation
    if src_rate == TARGET_SAMPLE_RATE or len(mono) == 0:
        resampled = mono
    else:
        src_len = len(mono)
        dst_len = max(1, int(round(src_len * (TARGET_SAMPLE_RATE / float(src_rate)))))
        if dst_len == 1 or src_len == 1:
            resampled = array("h", [mono[0]] * dst_len)
        else:
            scale = (src_len - 1) / float(dst_len - 1)
            resampled = array("h")
            for j in range(dst_len):
                pos = j * scale
                idx = int(pos)
                frac = pos - idx
                s0 = mono[idx]
                s1 = mono[idx + 1] if (idx + 1) < src_len else s0
                sample = int(round(s0 + (s1 - s0) * frac))
                resampled.append(max(-32768, min(32767, sample)))

    if os.sys.byteorder != "little":
        out_arr = array("h", resampled)
        out_arr.byteswap()
        packed = out_arr.tobytes()
    else:
        packed = resampled.tobytes()

    with wave.open(str(dst_path), "wb") as out_wf:
        out_wf.setnchannels(TARGET_CHANNELS)
        out_wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        out_wf.setframerate(TARGET_SAMPLE_RATE)
        out_wf.writeframes(packed)


async def save_and_normalize_upload(
    upload: UploadFile,
    upload_root: Path,
) -> NormalizedAudioResult:
    """
    Accept an uploaded .wav, .m4a, or .webm file, normalize it to
    16000 Hz, 1-channel Mono, 16-bit PCM WAV inside `<upload_root>/wav/`,
    and compute its exact duration.
    """
    if upload.content_type:
        ctype = upload.content_type.lower()
        if not any(ctype.startswith(prefix) for prefix in ALLOWED_CONTENT_TYPE_PREFIXES):
            ext_check = Path(upload.filename or "").suffix.lower()
            if ext_check not in ALLOWED_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid content type '{upload.content_type}'. Upload .wav, .m4a, or .webm audio.",
                )

    src_ext = _infer_extension(upload)

    wav_dir = upload_root / "wav"
    wav_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_filename = f"unkosh_{ts}_{uuid.uuid4().hex[:10]}.wav"
    dst_path = wav_dir / out_filename
    relative_path = f"wav/{out_filename}"

    header_magic = b""
    total_written = 0
    with tempfile.NamedTemporaryFile(suffix=src_ext, delete=False) as tmp_in:
        tmp_src_path = Path(tmp_in.name)
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            if not header_magic:
                header_magic = chunk[:4]
            tmp_in.write(chunk)
            total_written += len(chunk)

    if total_written == 0:
        tmp_src_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")

    engine_used = "raw_fallback"
    conversion_errors = []

    try:
        # 1. Primary production path: ffmpeg (supports .wav, .m4a, .webm, .ogg, .mp3, etc.)
        ffmpeg_bin = find_ffmpeg_binary()
        if ffmpeg_bin:
            try:
                _convert_with_ffmpeg(ffmpeg_bin, tmp_src_path, dst_path)
                engine_used = "ffmpeg"
            except Exception as exc:
                conversion_errors.append(str(exc))
                logger.warning("ffmpeg failed (%s); attempting fallback normalizer.", exc)

        # 2. Pure-Python stdlib wave normalizer (handles uncompressed PCM .wav without ffmpeg)
        if engine_used == "raw_fallback" and (src_ext == ".wav" or header_magic == b"RIFF"):
            try:
                _normalize_pcm_wav_pure_python(tmp_src_path, dst_path)
                engine_used = "python_wave"
            except Exception as exc:
                conversion_errors.append(f"python_wave: {exc}")

        # 3. macOS CoreAudio afconvert fallback (handles .m4a and .wav locally on macOS without ffmpeg)
        if engine_used == "raw_fallback":
            afconvert_bin = find_afconvert_binary()
            if afconvert_bin:
                try:
                    _convert_with_afconvert(afconvert_bin, tmp_src_path, dst_path)
                    engine_used = "afconvert"
                except Exception as exc:
                    conversion_errors.append(str(exc))

        # 4. Last-resort local dev fallback when ffmpeg is absent and container is .webm/.m4a
        if engine_used == "raw_fallback":
            logger.warning(
                "No local decoder could transcode '%s' (%s); saving raw upload as fallback. Details: %s",
                upload.filename,
                src_ext,
                "; ".join(conversion_errors) or "ffmpeg not installed",
            )
            shutil.copyfile(tmp_src_path, dst_path)
    finally:
        try:
            tmp_src_path.unlink(missing_ok=True)
        except OSError:
            pass

    # Extract exact audio specifications & duration
    try:
        sample_rate, channels, bit_depth, duration_sec = inspect_wav_metadata(dst_path)
    except Exception:
        if engine_used in ("ffmpeg", "python_wave", "afconvert"):
            dst_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail="Uploaded audio file is corrupted or could not be decoded into PCM WAV.",
            )
        sample_rate = TARGET_SAMPLE_RATE
        channels = TARGET_CHANNELS
        bit_depth = TARGET_SAMPLE_WIDTH * 8
        duration_sec = 0.0

    file_size_bytes = dst_path.stat().st_size

    return NormalizedAudioResult(
        filename=out_filename,
        relative_path=relative_path,
        disk_path=dst_path,
        sample_rate=sample_rate,
        channels=channels,
        bit_depth=bit_depth,
        duration_sec=duration_sec,
        file_size_bytes=file_size_bytes,
        engine=engine_used,
    )
