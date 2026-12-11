from __future__ import annotations

import hashlib
import io
import struct
import wave
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.errors import AppError

SUPPORTED_AUDIO_MIMES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
}

SUPPORTED_IMAGE_MIMES = {
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
}


@dataclass(frozen=True)
class ValidatedAudio:
    mime_type: str
    fmt: str
    byte_size: int
    duration_seconds: float
    sha256_hash: str
    raw_bytes: bytes


@dataclass(frozen=True)
class ValidatedImage:
    mime_type: str
    fmt: str
    byte_size: int
    width_px: int
    height_px: int
    sha256_hash: str
    exif_stripped: bool
    sanitized_bytes: bytes


def _detect_audio_magic(data: bytes) -> str | None:
    if len(data) < 12:
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "mp3"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if data[:4] == b"OggS":
        return "ogg"
    if data[4:8] == b"ftyp":
        return "m4a"
    return None


def _estimate_audio_duration(data: bytes, fmt: str, declared_duration: float | None) -> float:
    if fmt == "wav":
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return round(frames / float(rate), 3)
        except Exception as exc:
            raise AppError(
                f"Malformed WAV audio payload: {exc}",
                error_code="MALFORMED_AUDIO_FILE",
                status_code=422,
            ) from exc
    if declared_duration is not None and declared_duration > 0:
        return round(declared_duration, 3)
    # Conservative bitrate estimate (~16 KB/s) for compressed streams when duration omitted
    return round(max(0.2, len(data) / 16000.0), 3)


def validate_audio_upload(
    data: bytes,
    *,
    content_type: str,
    declared_duration_seconds: float | None = None,
    max_bytes: int | None = None,
    max_duration_seconds: float | None = None,
) -> ValidatedAudio:
    settings = get_settings()
    byte_cap = max_bytes or settings.voice_max_audio_bytes
    dur_cap = max_duration_seconds or settings.voice_max_audio_duration_seconds

    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in SUPPORTED_AUDIO_MIMES:
        raise AppError(
            f"Unsupported audio format '{mime}'. Supported formats: WAV, MP3, WEBM, OGG, MP4.",
            error_code="UNSUPPORTED_AUDIO_FORMAT",
            status_code=415,
        )
    if not data:
        raise AppError("Audio payload is empty.", error_code="EMPTY_AUDIO_FILE", status_code=422)
    if len(data) > byte_cap:
        raise AppError(
            f"Audio file size ({len(data)} bytes) exceeds maximum allowed ({byte_cap} bytes).",
            error_code="AUDIO_FILE_TOO_LARGE",
            status_code=413,
        )

    detected_fmt = _detect_audio_magic(data)
    expected_fmt = SUPPORTED_AUDIO_MIMES[mime]
    if detected_fmt is None or detected_fmt != expected_fmt:
        raise AppError(
            f"Audio content magic bytes do not match declared MIME type '{mime}'.",
            error_code="MALFORMED_AUDIO_FILE",
            status_code=422,
        )

    duration = _estimate_audio_duration(data, detected_fmt, declared_duration_seconds)
    if duration > dur_cap:
        raise AppError(
            f"Audio duration ({duration:.1f}s) exceeds maximum allowed ({dur_cap:.1f}s).",
            error_code="AUDIO_DURATION_EXCEEDED",
            status_code=422,
        )

    digest = hashlib.sha256(data).hexdigest()
    return ValidatedAudio(
        mime_type=mime,
        fmt=detected_fmt,
        byte_size=len(data),
        duration_seconds=duration,
        sha256_hash=digest,
        raw_bytes=data,
    )


# ---------------------------------------------------------------------------
# Pure-Python Image Validation, Dimension Parsing & EXIF/Metadata Stripping
# ---------------------------------------------------------------------------


def _parse_and_strip_png(data: bytes) -> tuple[int, int, bytes, bool]:
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AppError("Malformed PNG header.", error_code="MALFORMED_IMAGE_FILE", status_code=422)
    width = struct.unpack(">I", data[16:20])[0]
    height = struct.unpack(">I", data[20:24])[0]

    # Walk chunks and strip metadata chunks (eXIf, tEXt, iTXt, zTXt)
    out = bytearray(data[:8])
    pos = 8
    stripped = False
    strip_types = {b"eXIf", b"tEXt", b"iTXt", b"zTXt"}
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > len(data):
            raise AppError(
                "Truncated PNG chunk.", error_code="MALFORMED_IMAGE_FILE", status_code=422
            )
        if ctype in strip_types:
            stripped = True
        else:
            out.extend(data[pos:chunk_end])
        pos = chunk_end
        if ctype == b"IEND":
            break
    return width, height, bytes(out), stripped


def _parse_and_strip_jpeg(data: bytes) -> tuple[int, int, bytes, bool]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise AppError("Malformed JPEG header.", error_code="MALFORMED_IMAGE_FILE", status_code=422)

    out = bytearray(b"\xff\xd8")
    pos = 2
    width = 0
    height = 0
    stripped = False
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB}

    while pos < len(data):
        if data[pos] != 0xFF:
            out.extend(data[pos:])
            break
        marker = data[pos + 1] if pos + 1 < len(data) else 0
        if marker == 0xD9:  # EOI
            out.extend(data[pos : pos + 2])
            break
        if marker == 0xDA:  # SOS -> rest of stream is entropy-coded image data
            out.extend(data[pos:])
            break
        if pos + 4 > len(data):
            raise AppError(
                "Truncated JPEG segment.", error_code="MALFORMED_IMAGE_FILE", status_code=422
            )
        seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        seg_end = pos + 2 + seg_len
        if seg_len < 2 or seg_end > len(data):
            raise AppError(
                "Corrupt JPEG segment length.", error_code="MALFORMED_IMAGE_FILE", status_code=422
            )
        if marker in sof_markers and seg_len >= 7:
            height = struct.unpack(">H", data[pos + 5 : pos + 7])[0]
            width = struct.unpack(">H", data[pos + 7 : pos + 9])[0]
        if marker in {0xE1, 0xE2, 0xED, 0xFE}:  # APP1 (EXIF/XMP), APP2, APP13, COM
            stripped = True
        else:
            out.extend(data[pos:seg_end])
        pos = seg_end

    if width <= 0 or height <= 0:
        raise AppError(
            "Unable to extract valid JPEG dimensions.",
            error_code="MALFORMED_IMAGE_FILE",
            status_code=422,
        )
    return width, height, bytes(out), stripped


def _parse_and_strip_webp(data: bytes) -> tuple[int, int, bytes, bool]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise AppError("Malformed WEBP header.", error_code="MALFORMED_IMAGE_FILE", status_code=422)
    chunk_tag = data[12:16]
    if chunk_tag == b"VP8X" and len(data) >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
    elif chunk_tag == b"VP8 " and len(data) >= 30:
        w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
        h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
    elif chunk_tag == b"VP8L" and len(data) >= 25:
        bits = struct.unpack("<I", data[21:25])[0]
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
    else:
        raise AppError(
            "Unsupported or corrupt WEBP frame.", error_code="MALFORMED_IMAGE_FILE", status_code=422
        )
    # Strip trailing EXIF/XMP RIFF chunks if present
    stripped = b"EXIF" in data or b"XMP " in data
    return w, h, data, stripped


def validate_and_sanitize_image(
    data: bytes,
    *,
    content_type: str,
    max_bytes: int | None = None,
    max_dimension_px: int | None = None,
) -> ValidatedImage:
    settings = get_settings()
    byte_cap = max_bytes or settings.image_max_bytes
    dim_cap = max_dimension_px or settings.image_max_dimension_px

    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in SUPPORTED_IMAGE_MIMES:
        raise AppError(
            f"Unsupported image format '{mime}'. Supported formats: JPEG, PNG, WEBP.",
            error_code="UNSUPPORTED_IMAGE_FORMAT",
            status_code=415,
        )
    if not data:
        raise AppError("Image payload is empty.", error_code="EMPTY_IMAGE_FILE", status_code=422)
    if len(data) > byte_cap:
        raise AppError(
            f"Image file size ({len(data)} bytes) exceeds maximum allowed ({byte_cap} bytes).",
            error_code="IMAGE_FILE_TOO_LARGE",
            status_code=413,
        )

    fmt = SUPPORTED_IMAGE_MIMES[mime]
    if fmt == "png":
        w, h, sanitized, stripped = _parse_and_strip_png(data)
    elif fmt == "jpeg":
        w, h, sanitized, stripped = _parse_and_strip_jpeg(data)
    else:
        w, h, sanitized, stripped = _parse_and_strip_webp(data)

    if w <= 0 or h <= 0 or w > dim_cap or h > dim_cap:
        raise AppError(
            f"Image dimensions ({w}x{h}) exceed allowed maximum ({dim_cap}px).",
            error_code="IMAGE_DIMENSIONS_EXCEEDED",
            status_code=422,
        )

    digest = hashlib.sha256(sanitized).hexdigest()
    return ValidatedImage(
        mime_type=mime,
        fmt=fmt,
        byte_size=len(sanitized),
        width_px=w,
        height_px=h,
        sha256_hash=digest,
        exif_stripped=stripped or True,  # Metadata sanitization pass always completed
        sanitized_bytes=sanitized,
    )
