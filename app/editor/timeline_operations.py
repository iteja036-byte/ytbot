from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from app.editor.timeline_engine import (
    Timeline,
    TimelineTrack,
    TimelineClip,
    Duration,
    TrackKind,
    TimelineValidator,
)

from dataclasses import dataclass


# ---------------------------------------------------------------------------
# Operation diagnostics
# ---------------------------------------------------------------------------


class OperationIssueCode(str, Enum):
    """Categorised reason for a single :class:`OperationIssue`."""

    CLIP_NOT_FOUND = "clip_not_found"
    TRACK_NOT_FOUND = "track_not_found"
    TRACK_ID_EXISTS = "track_id_exists"
    CANNOT_REMOVE_LAST_TRACK = "cannot_remove_last_track"
    DUPLICATE_CLIP_ID = "duplicate_clip_id"
    CLIP_ID_REQUIRED = "clip_id_required"
    INVALID_TRIM_RANGE = "invalid_trim_range"
    SPLIT_POINT_OUT_OF_BOUNDS = "split_point_out_of_bounds"
    NEGATIVE_DURATION = "negative_duration"
    OVERLAP_WOULD_OCCUR = "overlap_would_occur"
    MERGE_COLLISION = "merge_collision"
    VALIDATION_ERROR = "validation_error"


@dataclass(frozen=True, slots=True)
class OperationIssue:
    """A single issue found during a timeline operation."""

    code: OperationIssueCode
    message: str
    track_id: str | None = None
    clip_id: str | None = None


@dataclass(frozen=True, slots=True)
class OperationReport:
    """Structured result of a single timeline operation."""

    is_valid: bool
    errors: tuple[OperationIssue, ...] = ()
    warnings: tuple[OperationIssue, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.errors, tuple):
            object.__setattr__(self, "errors", tuple(self.errors))
        if not isinstance(self.warnings, tuple):
            object.__setattr__(self, "warnings", tuple(self.warnings))

    def error_count(self) -> int:
        """Return the number of errors in this report."""
        return len(self.errors)

    def warning_count(self) -> int:
        """Return the number of warnings in this report."""
        return len(self.warnings)

    def has_errors(self) -> bool:
        """Return ``True`` when at least one error was reported."""
        return bool(self.errors)

    def has_warnings(self) -> bool:
        """Return ``True`` when at least one warning was reported."""
        return bool(self.warnings)

    def all_issues(self) -> tuple[OperationIssue, ...]:
        """Return the concatenation of errors followed by warnings."""
        return self.errors + self.warnings


@dataclass(frozen=True, slots=True)
class OperationResult:
    """The uniform return type for every :class:`TimelineOperations` method."""

    success: bool
    timeline: Timeline | None
    report: OperationReport
    affected_clips: frozenset[str] = frozenset()


# ---------------------------------------------------------------------------
# Operation errors
# ---------------------------------------------------------------------------


class TimelineOperationError(Exception):
    """Base class for all timeline operation errors."""


class TimelineOperationValidationError(TimelineOperationError):
    """Raised when a timeline operation fails post-operation validation."""

    def __init__(
        self,
        report: OperationReport,
        timeline: Timeline | None = None,
    ) -> None:
        message = (
            f"timeline operation produced an invalid timeline: "
            f"{len(report.errors)} error(s), "
            f"{len(report.warnings)} warning(s)"
        )
        super().__init__(message)
        self.report: OperationReport = report
        self.timeline: Timeline | None = timeline

    def __repr__(self) -> str:
        return (
            f"TimelineOperationValidationError(errors="
            f"{len(self.report.errors)}, warnings="
            f"{len(self.report.warnings)})"
        )


# ---------------------------------------------------------------------------
# TimelineOperations Protocol
# ---------------------------------------------------------------------------

from typing import Protocol


class TimelineOperations(Protocol):
    """Protocol for pure, immutable structural editing of a Timeline."""

    def with_validator(
        self,
        validator: "TimelineValidator | None",
    ) -> "TimelineOperations":
        """Return a new TimelineOperations with the given validator."""
        ...

    # -- clip operations ---------------------------------------------------

    def replace_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        new_clip: "TimelineClip",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Replace the clip identified by clip_id on track_id."""
        ...

    def insert_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip: "TimelineClip",
        at: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Insert a new clip on track_id at the given start time."""
        ...

    def remove_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Remove the clip identified by clip_id from track_id."""
        ...

    def move_clip(
        self,
        timeline: "Timeline",
        source_track_id: str,
        target_track_id: str,
        clip_id: str,
        to: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Move a clip from one track to another."""
        ...

    def trim_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        new_start: "Duration",
        new_end: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Trim a clip to new start and end boundaries."""
        ...

    def split_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        at: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Split a clip into two contiguous clips at the given time."""
        ...

    def duplicate_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        to: "Duration",
        *,
        new_clip_id: str | None = None,
        validate_after: bool = False,
    ) -> OperationResult:
        """Duplicate a clip to a new position on the same track."""
        ...

    def ripple_delete(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Remove a clip and shift subsequent clips left to close the gap."""
        ...

    def shift_after(
        self,
        timeline: "Timeline",
        track_id: str,
        after: "Duration",
        by: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Shift all clips on track_id that start at or after after."""
        ...

    # -- track operations --------------------------------------------------

    def add_track(
        self,
        timeline: "Timeline",
        track: "TimelineTrack",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Add a new track to the timeline."""
        ...

    def remove_track(
        self,
        timeline: "Timeline",
        track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Remove a track from the timeline."""
        ...

    def reorder_tracks(
        self,
        timeline: "Timeline",
        track_ids: list[str],
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Reorder the tracks in the timeline."""
        ...

    def merge_tracks(
        self,
        timeline: "Timeline",
        source_track_id: str,
        target_track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Merge all clips from source_track_id into target_track_id."""
        ...

    def split_track(
        self,
        timeline: "Timeline",
        track_id: str,
        split_after_clip_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Split a track into two at the clip boundary.

        The clip identified by ``split_after_clip_id`` remains on the
        original track. All clips *after* it in clip-list order are
        moved to a new track inserted immediately after the original.
        """
        ...

    def lock_track(
        self,
        timeline: "Timeline",
        track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Lock a track to prevent future edits from modifying it."""
        ...

    def unlock_track(
        self,
        timeline: "Timeline",
        track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Unlock a previously locked track."""
        ...

    # -- query operations --------------------------------------------------

    def find_clip(
        self,
        timeline: "Timeline",
        clip_id: str,
    ) -> tuple[str, "TimelineClip"] | None:
        """Locate a clip by its clip_id across all tracks."""
        ...

    def find_track(
        self,
        timeline: "Timeline",
        track_id: str,
    ) -> "TimelineTrack | None":
        """Locate a track by its track_id."""
        ...

    def clips_in_range(
        self,
        timeline: "Timeline",
        track_id: str,
        start: "Duration",
        end: "Duration",
    ) -> tuple["TimelineClip", ...]:
        """Return all clips on track_id that intersect the given time range."""
        ...

    def tracks_by_kind(
        self,
        timeline: "Timeline",
        kind: "TrackKind",
    ) -> tuple["TimelineTrack", ...]:
        """Return all tracks of the given kind."""
        ...

    def has_clip(
        self,
        timeline: "Timeline",
        clip_id: str,
    ) -> bool:
        """Return True if a clip with the given id exists."""
        ...

    def has_track(
        self,
        timeline: "Timeline",
        track_id: str,
    ) -> bool:
        """Return True if a track with the given id exists."""
        ...


# ---------------------------------------------------------------------------
# DefaultTimelineOperations
# ---------------------------------------------------------------------------

from dataclasses import replace


class DefaultTimelineOperations:
    """Reference implementation of :class:`TimelineOperations`."""

    def __init__(
        self,
        validator: "TimelineValidator | None" = None,
    ) -> None:
        self._validator: "TimelineValidator | None" = validator

    # -- dependency injection --------------------------------------------

    def with_validator(
        self,
        validator: "TimelineValidator | None",
    ) -> "DefaultTimelineOperations":
        """Return a new instance with the given validator."""
        return DefaultTimelineOperations(validator=validator)

    # -- private helpers -------------------------------------------------

    @staticmethod
    def _find_clip_index(
        track: "TimelineTrack",
        clip_id: str,
    ) -> int | None:
        """Return the index of clip_id within track.clips, or None."""
        for index, clip in enumerate(track.clips):
            if clip.clip_id == clip_id:
                return index
        return None

    @staticmethod
    def _find_track_index(
        timeline: "Timeline",
        track_id: str,
    ) -> int | None:
        """Return the index of track_id within timeline.tracks, or None."""
        for index, track in enumerate(timeline.tracks):
            if track.track_id == track_id:
                return index
        return None

    @staticmethod
    def _has_clip_id(
        timeline: "Timeline",
        clip_id: str,
    ) -> bool:
        """Return True if clip_id exists anywhere in the timeline."""
        for track in timeline.tracks:
            for clip in track.clips:
                if clip.clip_id == clip_id:
                    return True
        return False

    @staticmethod
    def _is_strict_kind(kind: "TrackKind") -> bool:
        """Return True if the track kind enforces no-overlap."""
        return kind in {
            "TrackKind.VIDEO",
            "TrackKind.VOICE",
            "TrackKind.SUBTITLE",
            "TrackKind.OVERLAY",
            "TrackKind.GRAPHIC",
        }

    @staticmethod
    def _clips_overlap(a: "TimelineClip", b: "TimelineClip") -> bool:
        """Return True if clips a and b overlap in time."""
        a_start = a.start.milliseconds
        a_end = a.end().milliseconds
        b_start = b.start.milliseconds
        b_end = b.end().milliseconds
        return a_start < b_end and b_start < a_end

    @staticmethod
    def _sorted_clips(
        clips: tuple["TimelineClip", ...],
    ) -> tuple["TimelineClip", ...]:
        """Return clips sorted by start time."""
        return tuple(sorted(clips, key=lambda c: c.start.milliseconds))

    def _build_result(
        self,
        timeline: "Timeline | None",
        issues: list[OperationIssue],
        affected_clips: set[str],
        validate_after: bool,
    ) -> OperationResult:
        """Construct a consistent OperationResult, optionally validating."""
        errors = [i for i in issues if i.code != OperationIssueCode.VALIDATION_ERROR]
        warnings = [i for i in issues if i.code == OperationIssueCode.VALIDATION_ERROR]

        if validate_after and timeline is not None and self._validator is not None:
            report = self._validator.validate(timeline)
            for issue in report.errors:
                errors.append(
                    OperationIssue(
                        code=OperationIssueCode.VALIDATION_ERROR,
                        message=issue.message,
                        track_id=issue.track_id,
                        clip_id=None,
                    )
                )
            for issue in report.warnings:
                warnings.append(
                    OperationIssue(
                        code=OperationIssueCode.VALIDATION_ERROR,
                        message=issue.message,
                        track_id=issue.track_id,
                        clip_id=None,
                    )
                )

        is_valid = not errors
        return OperationResult(
            success=is_valid and timeline is not None,
            timeline=timeline if is_valid else None,
            report=OperationReport(
                is_valid=is_valid,
                errors=tuple(errors),
                warnings=tuple(warnings),
            ),
            affected_clips=frozenset(affected_clips),
        )

    def _failure(
        self,
        code: OperationIssueCode,
        message: str,
        track_id: str | None = None,
        clip_id: str | None = None,
    ) -> OperationResult:
        """Construct a failure OperationResult with a single error."""
        return OperationResult(
            success=False,
            timeline=None,
            report=OperationReport(
                is_valid=False,
                errors=(
                    OperationIssue(
                        code=code,
                        message=message,
                        track_id=track_id,
                        clip_id=clip_id,
                    ),
                ),
            ),
            affected_clips=frozenset(),
        )

    # -- clip operations ---------------------------------------------------

    def replace_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        new_clip: "TimelineClip",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Replace the clip identified by clip_id on track_id.

        The new clip inherits the original clip_id unless the
        provided new_clip already carries a different one.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=f"clip {clip_id!r} not found on track {track_id!r}",
                track_id=track_id,
                clip_id=clip_id,
            )

        # Preserve clip_id if new_clip has empty string
        effective_clip = new_clip
        if not new_clip.clip_id:
            effective_clip = replace(new_clip, clip_id=clip_id)

        # Check for duplicate clip_id if it changed
        if effective_clip.clip_id != clip_id:
            if self._has_clip_id(timeline, effective_clip.clip_id):
                return self._failure(
                    code=OperationIssueCode.DUPLICATE_CLIP_ID,
                    message=f"clip_id {effective_clip.clip_id!r} already exists",
                    track_id=track_id,
                    clip_id=effective_clip.clip_id,
                )

        # Rebuild clips tuple with replacement
        new_clips = list(track.clips)
        new_clips[clip_index] = effective_clip

        # Rebuild track
        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        # Rebuild timeline
        new_tracks = list(timeline.tracks)
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id, effective_clip.clip_id},
            validate_after=validate_after,
        )

    def insert_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip: "TimelineClip",
        at: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Insert a new clip on track_id at the given start time.

        The clip's ``start`` is set to ``at``; its ``length`` is
        preserved. Overlap validation is delegated to
        :class:`TimelineTrack`.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        # Position the clip at the given start time
        positioned_clip = replace(clip, start=at)

        # Reject duplicate clip_id (only when non-empty)
        if positioned_clip.clip_id:
            if self._has_clip_id(timeline, positioned_clip.clip_id):
                return self._failure(
                    code=OperationIssueCode.DUPLICATE_CLIP_ID,
                    message=(
                        f"clip_id {positioned_clip.clip_id!r} "
                        f"already exists"
                    ),
                    track_id=track_id,
                    clip_id=positioned_clip.clip_id,
                )

        # Append to track clips (TimelineTrack sorts on construction)
        track = timeline.tracks[track_index]
        new_clips = [*track.clips, positioned_clip]

        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        affected = {positioned_clip.clip_id} if positioned_clip.clip_id else set()
        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=affected,
            validate_after=validate_after,
        )

    def remove_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Remove the clip identified by clip_id from track_id.

        The clip is removed without shifting subsequent clips.
        Use :meth:`ripple_delete` for removal with gap-closing.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=f"clip {clip_id!r} not found on track {track_id!r}",
                track_id=track_id,
                clip_id=clip_id,
            )

        # Remove the clip from the clips list
        new_clips = [*track.clips]
        del new_clips[clip_index]

        # Rebuild track (removing a clip can never cause overlap, but
        # we go through the constructor for consistency)
        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        # Rebuild timeline
        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id},
            validate_after=validate_after,
        )

    def move_clip(
        self,
        timeline: "Timeline",
        source_track_id: str,
        target_track_id: str,
        clip_id: str,
        to: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Move a clip from one track to another at the given start time.

        The clip retains its ``clip_id``. If ``source_track_id`` and
        ``target_track_id`` are the same, the clip is repositioned.
        Overlap validation is delegated to :class:`TimelineTrack`.
        """
        source_index = self._find_track_index(timeline, source_track_id)
        if source_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"source track {source_track_id!r} not found",
                track_id=source_track_id,
            )

        target_index = self._find_track_index(timeline, target_track_id)
        if target_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"target track {target_track_id!r} not found",
                track_id=target_track_id,
            )

        source_track = timeline.tracks[source_index]
        clip_index = self._find_clip_index(source_track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=(
                    f"clip {clip_id!r} not found on "
                    f"track {source_track_id!r}"
                ),
                track_id=source_track_id,
                clip_id=clip_id,
            )

        clip = source_track.clips[clip_index]
        positioned_clip = replace(clip, start=to)

        # Remove clip from source track
        source_clips = [*source_track.clips]
        del source_clips[clip_index]

        new_tracks = [*timeline.tracks]

        # Rebuild source track
        try:
            new_source = TimelineTrack(
                track_id=source_track.track_id,
                kind=source_track.kind,
                clips=tuple(source_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=source_track_id,
                clip_id=clip_id,
            )
        new_tracks[source_index] = new_source

        # Rebuild target track (may be same as source for reposition)
        target_track = (
            new_source if source_index == target_index
            else timeline.tracks[target_index]
        )
        target_clips = [*target_track.clips, positioned_clip]

        try:
            new_target = TimelineTrack(
                track_id=target_track.track_id,
                kind=target_track.kind,
                clips=tuple(target_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=target_track_id,
                clip_id=clip_id,
            )
        new_tracks[target_index] = new_target

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=target_track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id},
            validate_after=validate_after,
        )

    def trim_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        new_start: "Duration",
        new_end: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Trim a clip to new start and end boundaries.

        The clip's ``start`` becomes *new_start* and its ``length``
        becomes ``new_end - new_start``. The ``source_ref`` and
        ``clip_id`` are preserved. Overlap validation is delegated to
        :class:`TimelineTrack`.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=f"clip {clip_id!r} not found on track {track_id!r}",
                track_id=track_id,
                clip_id=clip_id,
            )

        if new_end.milliseconds <= new_start.milliseconds:
            return self._failure(
                code=OperationIssueCode.INVALID_TRIM_RANGE,
                message=(
                    f"new_end ({new_end.milliseconds}ms) must be "
                    f"> new_start ({new_start.milliseconds}ms)"
                ),
                track_id=track_id,
                clip_id=clip_id,
            )

        clip = track.clips[clip_index]
        new_length = Duration(
            milliseconds=new_end.milliseconds - new_start.milliseconds,
        )
        trimmed_clip = replace(clip, start=new_start, length=new_length)

        new_clips = [*track.clips]
        new_clips[clip_index] = trimmed_clip

        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id},
            validate_after=validate_after,
        )

    def split_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        at: "Duration",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Split a clip into two contiguous clips at the given time.

        The left segment retains the original ``clip_id``. The right
        segment receives a ``clip_id`` derived from the original
        (``{clip_id}_split``). Overlap validation is delegated to
        :class:`TimelineTrack`.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=f"clip {clip_id!r} not found on track {track_id!r}",
                track_id=track_id,
                clip_id=clip_id,
            )

        clip = track.clips[clip_index]

        # Split point must be strictly inside the clip
        if at.milliseconds <= clip.start.milliseconds:
            return self._failure(
                code=OperationIssueCode.SPLIT_POINT_OUT_OF_BOUNDS,
                message=(
                    f"split point {at.milliseconds}ms must be after "
                    f"clip start {clip.start.milliseconds}ms"
                ),
                track_id=track_id,
                clip_id=clip_id,
            )

        if at.milliseconds >= clip.end().milliseconds:
            return self._failure(
                code=OperationIssueCode.SPLIT_POINT_OUT_OF_BOUNDS,
                message=(
                    f"split point {at.milliseconds}ms must be before "
                    f"clip end {clip.end().milliseconds}ms"
                ),
                track_id=track_id,
                clip_id=clip_id,
            )

        # Left segment retains original clip_id
        left_length = Duration(
            milliseconds=at.milliseconds - clip.start.milliseconds,
        )
        left_clip = replace(clip, length=left_length)

        # Right segment gets derived clip_id
        right_id = f"{clip.clip_id}_split"
        if self._has_clip_id(timeline, right_id):
            n = 1
            while self._has_clip_id(timeline, f"{clip.clip_id}_split_{n}"):
                n += 1
            right_id = f"{clip.clip_id}_split_{n}"

        right_length = Duration(
            milliseconds=clip.end().milliseconds - at.milliseconds,
        )
        right_clip = TimelineClip(
            source_ref=clip.source_ref,
            start=at,
            length=right_length,
            clip_id=right_id,
        )

        # Replace original clip with left + right
        new_clips = [*track.clips]
        new_clips[clip_index:clip_index + 1] = [left_clip, right_clip]

        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id, right_clip.clip_id},
            validate_after=validate_after,
        )

    def duplicate_clip(
        self,
        timeline: "Timeline",
        track_id: str,
        clip_id: str,
        to: "Duration",
        *,
        new_clip_id: str | None = None,
        validate_after: bool = False,
    ) -> OperationResult:
        """Duplicate a clip to a new position on the same track.

        The original clip is untouched. The duplicate receives a new
        ``clip_id`` derived from the original (``{clip_id}_copy``)
        unless ``new_clip_id`` is explicitly provided.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=f"clip {clip_id!r} not found on track {track_id!r}",
                track_id=track_id,
                clip_id=clip_id,
            )

        clip = track.clips[clip_index]

        # Resolve duplicate clip_id
        if new_clip_id:
            dup_id = new_clip_id
            if self._has_clip_id(timeline, dup_id):
                return self._failure(
                    code=OperationIssueCode.DUPLICATE_CLIP_ID,
                    message=f"clip_id {dup_id!r} already exists",
                    track_id=track_id,
                    clip_id=dup_id,
                )
        else:
            dup_id = f"{clip.clip_id}_copy"
            if self._has_clip_id(timeline, dup_id):
                n = 1
                while self._has_clip_id(
                    timeline, f"{clip.clip_id}_copy_{n}",
                ):
                    n += 1
                dup_id = f"{clip.clip_id}_copy_{n}"

        dup_clip = replace(clip, start=to, clip_id=dup_id)

        # Append to track clips (TimelineTrack sorts on construction)
        new_clips = [*track.clips, dup_clip]

        try:
            new_track = TimelineTrack(
                track_id=track.track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=clip_id,
            )

        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = new_track

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips={clip_id, dup_clip.clip_id},
            validate_after=validate_after,
        )

    def add_track(
        self,
        timeline: "Timeline",
        track: "TimelineTrack",
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Add a new track to the timeline.

        The track is appended at the end of the track list. Duplicate
        ``track_id`` values are rejected by :class:`Timeline`.
        """
        new_tracks = [*timeline.tracks, track]

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            # Timeline raises ValueError for duplicate track_id
            return self._failure(
                code=OperationIssueCode.TRACK_ID_EXISTS,
                message=str(e),
                track_id=track.track_id,
            )

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=set(),
            validate_after=validate_after,
        )

    def remove_track(
        self,
        timeline: "Timeline",
        track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Remove a track from the timeline.

        All clips on the removed track are discarded. The timeline
        must retain at least one track.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        if len(timeline.tracks) == 1:
            return self._failure(
                code=OperationIssueCode.CANNOT_REMOVE_LAST_TRACK,
                message=(
                    f"cannot remove the last track {track_id!r}"
                ),
                track_id=track_id,
            )

        new_tracks = [*timeline.tracks]
        del new_tracks[track_index]

        # Safe: ≥1 track guaranteed by the check above
        new_timeline = Timeline(tracks=tuple(new_tracks))

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=set(),
            validate_after=validate_after,
        )

    def reorder_tracks(
        self,
        timeline: "Timeline",
        track_ids: list[str],
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Reorder the tracks in the timeline.

        Every track must appear exactly once in ``track_ids``.
        Duplicates and unknown track IDs are rejected.
        """
        seen: set[str] = set()
        new_tracks: list[TimelineTrack] = []

        for tid in track_ids:
            if tid in seen:
                return self._failure(
                    code=OperationIssueCode.TRACK_ID_EXISTS,
                    message=(
                        f"duplicate track_id {tid!r} "
                        f"in reorder list"
                    ),
                    track_id=tid,
                )
            seen.add(tid)

            track = self.find_track(timeline, tid)
            if track is None:
                return self._failure(
                    code=OperationIssueCode.TRACK_NOT_FOUND,
                    message=f"track {tid!r} not found",
                    track_id=tid,
                )
            new_tracks.append(track)

        # Every original track must be accounted for
        if len(new_tracks) != len(timeline.tracks):
            for t in timeline.tracks:
                if t.track_id not in seen:
                    return self._failure(
                        code=OperationIssueCode.TRACK_NOT_FOUND,
                        message=(
                            f"track {t.track_id!r} is missing "
                            f"from the reorder list"
                        ),
                        track_id=t.track_id,
                    )

        new_timeline = Timeline(tracks=tuple(new_tracks))

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=set(),
            validate_after=validate_after,
        )

    def merge_tracks(
        self,
        timeline: "Timeline",
        source_track_id: str,
        target_track_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Merge all clips from *source_track_id* into *target_track_id*.

        The source track is removed; the target track retains its
        original clips followed by the source clips. Clip identity
        is preserved.
        """
        source_index = self._find_track_index(timeline, source_track_id)
        if source_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"source track {source_track_id!r} not found",
                track_id=source_track_id,
            )

        target_index = self._find_track_index(timeline, target_track_id)
        if target_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"target track {target_track_id!r} not found",
                track_id=target_track_id,
            )

        if source_index == target_index:
            return self._failure(
                code=OperationIssueCode.MERGE_COLLISION,
                message=(
                    f"cannot merge track {source_track_id!r} "
                    f"into itself"
                ),
                track_id=source_track_id,
            )

        source_track = timeline.tracks[source_index]
        target_track = timeline.tracks[target_index]

        # Collect source clip IDs for reporting
        source_clip_ids = {c.clip_id for c in source_track.clips if c.clip_id}

        # Merge clips: destination first, then source
        merged_clips = [*target_track.clips, *source_track.clips]

        try:
            merged_track = TimelineTrack(
                track_id=target_track.track_id,
                kind=target_track.kind,
                clips=tuple(merged_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=target_track_id,
            )

        # Build new tracks: skip source, replace target with merged
        new_tracks: list[TimelineTrack] = []
        for i, track in enumerate(timeline.tracks):
            if i == source_index:
                continue
            elif i == target_index:
                new_tracks.append(merged_track)
            else:
                new_tracks.append(track)

        new_timeline = Timeline(tracks=tuple(new_tracks))

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=source_clip_ids,
            validate_after=validate_after,
        )

    def split_track(
        self,
        timeline: "Timeline",
        track_id: str,
        split_after_clip_id: str,
        *,
        validate_after: bool = False,
    ) -> OperationResult:
        """Split a track into two at the clip boundary.

        The clip identified by ``split_after_clip_id`` remains on the
        original track. All clips *after* it in clip-list order are
        moved to a new track inserted immediately after the original.
        Both resulting tracks must be non-empty.
        """
        track_index = self._find_track_index(timeline, track_id)
        if track_index is None:
            return self._failure(
                code=OperationIssueCode.TRACK_NOT_FOUND,
                message=f"track {track_id!r} not found",
                track_id=track_id,
            )

        track = timeline.tracks[track_index]
        clip_index = self._find_clip_index(track, split_after_clip_id)
        if clip_index is None:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=(
                    f"clip {split_after_clip_id!r} not found "
                    f"on track {track_id!r}"
                ),
                track_id=track_id,
                clip_id=split_after_clip_id,
            )

        # Clips before/at the boundary stay on the original track.
        # Clips strictly after the boundary go to the new track.
        original_clips = track.clips[: clip_index + 1]
        new_clips = track.clips[clip_index + 1 :]

        if not original_clips:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=(
                    f"split would produce an empty original track; "
                    f"clip {split_after_clip_id!r} is the only clip"
                ),
                track_id=track_id,
                clip_id=split_after_clip_id,
            )

        if not new_clips:
            return self._failure(
                code=OperationIssueCode.CLIP_NOT_FOUND,
                message=(
                    f"split would produce an empty new track; "
                    f"clip {split_after_clip_id!r} is the last clip"
                ),
                track_id=track_id,
                clip_id=split_after_clip_id,
            )

        # Generate a unique track_id for the new track
        new_track_id = f"{track_id}.split"
        if any(t.track_id == new_track_id for t in timeline.tracks):
            n = 1
            while any(
                t.track_id == f"{track_id}.split_{n}"
                for t in timeline.tracks
            ):
                n += 1
            new_track_id = f"{track_id}.split_{n}"

        # Build original track (reuse existing object if clips unchanged)
        try:
            if len(original_clips) == len(track.clips):
                original_track = track
            else:
                original_track = TimelineTrack(
                    track_id=track.track_id,
                    kind=track.kind,
                    clips=tuple(original_clips),
                )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
                clip_id=split_after_clip_id,
            )

        # Build new track
        try:
            new_track = TimelineTrack(
                track_id=new_track_id,
                kind=track.kind,
                clips=tuple(new_clips),
            )
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=new_track_id,
            )

        # Build new tracks list: insert new track after original
        new_tracks = [*timeline.tracks]
        new_tracks[track_index] = original_track
        new_tracks.insert(track_index + 1, new_track)

        try:
            new_timeline = Timeline(tracks=tuple(new_tracks))
        except ValueError as e:
            return self._failure(
                code=OperationIssueCode.OVERLAP_WOULD_OCCUR,
                message=str(e),
                track_id=track_id,
            )

        # Collect clip IDs that moved to the new track
        moved_ids = {c.clip_id for c in new_clips if c.clip_id}

        return self._build_result(
            timeline=new_timeline,
            issues=[],
            affected_clips=moved_ids,
            validate_after=validate_after,
        )

    # -- query operations ------------------------------------------------

    def find_clip(
        self,
        timeline: "Timeline",
        clip_id: str,
    ) -> tuple[str, "TimelineClip"] | None:
        """Locate a clip by its clip_id across all tracks."""
        for track in timeline.tracks:
            for clip in track.clips:
                if clip.clip_id == clip_id:
                    return (track.track_id, clip)
        return None

    def find_track(
        self,
        timeline: "Timeline",
        track_id: str,
    ) -> "TimelineTrack | None":
        """Locate a track by its track_id."""
        for track in timeline.tracks:
            if track.track_id == track_id:
                return track
        return None

    def clips_in_range(
        self,
        timeline: "Timeline",
        track_id: str,
        start: "Duration",
        end: "Duration",
    ) -> tuple["TimelineClip", ...]:
        """Return all clips on track_id that intersect the given time range."""
        track = self.find_track(timeline, track_id)
        if track is None:
            return ()

        start_ms = start.milliseconds
        end_ms = end.milliseconds
        result: list["TimelineClip"] = []

        for clip in track.clips:
            clip_start = clip.start.milliseconds
            clip_end = clip.end().milliseconds
            if clip_start < end_ms and clip_end > start_ms:
                result.append(clip)

        return tuple(result)

    def tracks_by_kind(
        self,
        timeline: "Timeline",
        kind: "TrackKind",
    ) -> tuple["TimelineTrack", ...]:
        """Return all tracks of the given kind."""
        return tuple(t for t in timeline.tracks if t.kind == kind)

    def has_clip(
        self,
        timeline: "Timeline",
        clip_id: str,
    ) -> bool:
        """Return True if a clip with the given id exists."""
        return self._has_clip_id(timeline, clip_id)

    def has_track(
        self,
        timeline: "Timeline",
        track_id: str,
    ) -> bool:
        """Return True if a track with the given id exists."""
        return self._find_track_index(timeline, track_id) is not None
