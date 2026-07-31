from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


_LOG = logging.getLogger("app.pipeline.types")


@dataclass(frozen=True, slots=True)
class ResearchResult:
    topic: str
    summary: str
    key_points: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    search_queries: tuple[str, ...] = ()

    def validate(self) -> list[str]:
        errors = []
        if not self.topic:
            errors.append("topic is required")
        if not self.summary:
            errors.append("summary is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ScriptResult:
    title: str
    content: str
    estimated_duration_seconds: int = 0
    scenes: tuple[dict[str, Any], ...] = ()

    def validate(self) -> list[str]:
        errors = []
        if not self.title:
            errors.append("title is required")
        if not self.content:
            errors.append("content is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AssetManifest:
    assets: tuple[dict[str, Any], ...] = ()
    total_size_bytes: int = 0
    audio_path: str | None = None
    voiceover_path: str | None = None
    background_music_path: str | None = None
    image_paths: tuple[str, ...] = ()
    video_clips: tuple[str, ...] = ()

    def validate(self) -> list[str]:
        return []

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class VideoManifest:
    output_path: str
    format: str = "mp4"
    duration_seconds: int = 0
    resolution: str = "1920x1080"
    file_size_bytes: int = 0
    fps: int = 30
    ffmpeg_cmd: str | None = None

    def validate(self) -> list[str]:
        errors = []
        if not self.output_path:
            errors.append("output_path is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class SubtitleResult:
    format: str = "srt"
    content: str = ""
    language: str = "en"
    file_path: str | None = None
    word_count: int = 0
    line_count: int = 0

    def validate(self) -> list[str]:
        errors = []
        if not self.content and not self.file_path:
            errors.append("subtitle content or file_path is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ThumbnailResult:
    output_path: str
    format: str = "jpg"
    width: int = 1280
    height: int = 720
    source_frame: str | None = None

    def validate(self) -> list[str]:
        errors = []
        if not self.output_path:
            errors.append("output_path is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MetadataResult:
    title: str
    description: str
    tags: tuple[str, ...] = ()
    category: str = "Entertainment"
    language: str = "en"
    visibility: str = "public"
    made_for_kids: bool = False

    def validate(self) -> list[str]:
        errors = []
        if not self.title:
            errors.append("title is required")
        if not self.description:
            errors.append("description is required")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class UploadResult:
    platform: str = "youtube"
    video_id: str | None = None
    url: str | None = None
    status: str = "pending"
    upload_response: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        return []

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class NotificationResult:
    channels: tuple[str, ...] = ("log",)
    sent: bool = True
    message: str = ""
    recipients: tuple[str, ...] = ()

    def validate(self) -> list[str]:
        return []

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
