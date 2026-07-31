from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.agents.asset_agent import AssetPackage
    from app.agents.planner import ProductionPlan
    from app.script.script_agent import ScriptPackage


class TrackKind(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    VOICE = "voice"
    MUSIC = "music"
    SFX = "sfx"
    SUBTITLE = "subtitle"
    OVERLAY = "overlay"
    GRAPHIC = "graphic"


from dataclasses import dataclass



@dataclass(frozen=True, slots=True)
class Duration:
    milliseconds: int
    def __post_init__(self) -> None:
        if self.milliseconds < 0 :
            raise ValueError("Duration should not be negative ")

    def __add__(self, others : "Duration") -> "Duration":
        return Duration(milliseconds=self.milliseconds + others.milliseconds)

@dataclass(frozen=True, slots=True)
class TimelineClip:
    source_ref : str
    start: Duration
    length: Duration
    clip_id: str = ""

    def end(self) -> Duration:
        return self.start + self.length
@dataclass(frozen=True, slots=True)
class TimelineTrack:
    track_id : str
    kind: TrackKind
    clips: tuple[TimelineClip, ...] = ()
    def __post_init__(self) -> None:
        strict_kinds =(
            TrackKind.VIDEO,
            TrackKind.VOICE,
            TrackKind.SUBTITLE,
            TrackKind.OVERLAY,
            TrackKind.GRAPHIC,
        )
        if self.kind not in strict_kinds:
            return
        ordered = sorted(self.clips, key=lambda c: c.start.milliseconds)
        for previous, current in zip(ordered, ordered[1:]):
            if current.start.milliseconds < previous.end().milliseconds:
                raise ValueError(
                    f"clips overlap on the track {self.track_id!r}: "
                    f"{previous.source_ref!r} ends at "
                    f"{previous.end().milliseconds}ms but "
                    f"{current.source_ref!r} starts at "
                    f"{current.start.milliseconds}ms at "
                )
@dataclass(frozen=True, slots=True)
class Timeline:
    tracks: tuple[TimelineTrack, ...]

    def __post_init__(self) -> None:
        if len(self.tracks) == 0:
            raise ValueError("a video must contain atleat one track")
        seen_ids: set(str) = set()
        for track in self.tracks:
            if track.track_id in seen_ids:
                raise ValueError(
                    f"duplicate track_id found:{track.track_id!r}"
                )
            seen_ids.add(track.track_id)


    def total_duration(self) -> Duration:
        longest = Duration(milliseconds=0)
        for track in self.tracks:
            if not track.clips:
                continue
            last_clip= max(track.clips, key=lambda c: c.end().milliseconds)
            track_end= last_clip.end()
            if track_end.milliseconds > longest.milliseconds:
                longest = track_end
        return longest


# ---------------------------------------------------------------------------
# Timeline validation
# ---------------------------------------------------------------------------
#
# The :class:`Timeline` and :class:`TimelineTrack` value objects enforce a
# small set of *local* invariants on construction (non-negative duration,
# non-overlapping clips on "strict" tracks, unique track identifiers, at
# least one track per timeline). They do not, however, perform
# *structural* validation across the whole timeline: empty track ids,
# malformed clip references, zero-length clips, or clips that start in
# negative time cannot be detected until the timeline is composed by
# upstream subsystems.
#
# :class:`TimelineValidator` is the dedicated, pure, dependency-injectable
# component that fills that gap. It walks an entire :class:`Timeline` and
# returns a :class:`ValidationReport` describing every structural problem
# it found. It never mutates the timeline, never raises for recoverable
# issues, and never encodes project-specific policy (for example, the
# requirement that "a project must contain a video track" is intentionally
# *not* a structural invariant — that is a project-level policy and lives
# in a higher-level orchestrator).
#
# Design contract:
#   * Pure function of the input timeline. No I/O, no logging side effects,
#     no global state.
#   * Dependency-injectable: the validator is a :class:`Protocol` with a
#     default implementation. Replacing it never touches the timeline
#     value objects.
#   * Never raises for structural issues. The timeline dataclasses remain
#     the single source of truth for hard preconditions (they raise
#     ``ValueError`` on construction); the validator *reports* problems
#     that should be fixed before downstream engines consume the timeline.
#   * Issues are categorised by :class:`TimelineIssueCode` so downstream
#     subsystems can react programmatically to specific failure modes.
# ---------------------------------------------------------------------------


class TimelineIssueCode(str, Enum):
    """Categorised reason for a single :class:`TimelineIssue`.

    Each code is a stable, machine-readable identifier. Downstream
    subsystems (render, quality, automation) can branch on these codes
    without parsing the human-readable ``message`` field.
    """

    EMPTY_TRACK_ID = "empty_track_id"
    EMPTY_SOURCE_REF = "empty_source_ref"
    NON_POSITIVE_CLIP_LENGTH = "non_positive_clip_length"
    NEGATIVE_CLIP_START = "negative_clip_start"
    DUPLICATE_TRACK_ID = "duplicate_track_id"
    NO_TRACKS = "no_tracks"
    NO_PLAYABLE_CONTENT = "no_playable_content"


@dataclass(frozen=True, slots=True)
class TimelineIssue:
    """A single structural issue found by :class:`TimelineValidator`.

    Attributes
    ----------
    code:
        Stable, machine-readable category (see :class:`TimelineIssueCode`).
    message:
        Human-readable description of the problem. The format is stable
        enough to display to operators but is not a contract for
        programmatic consumers — use ``code`` for that.
    track_id:
        Identifier of the track that contains the issue, or ``None``
        when the issue is at timeline scope (for example, a duplicate
        ``track_id`` or a zero total duration).
    clip_index:
        Zero-based index of the offending clip within ``track.clips``,
        or ``None`` when the issue is at track or timeline scope.
    """

    code: TimelineIssueCode
    message: str
    track_id: str | None = None
    clip_index: int | None = None


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """Structured result of a :class:`TimelineValidator` invocation.

    A report is *valid* (``is_valid is True``) when no errors were
    found. Warnings never invalidate the report — they describe
    conditions that downstream subsystems can safely choose to ignore
    or escalate. This split mirrors the conventions used by the
    orchestrator's :class:`EditorAgent` validation surface.
    """

    is_valid: bool
    errors: tuple[TimelineIssue, ...] = ()
    warnings: tuple[TimelineIssue, ...] = ()

    def __post_init__(self) -> None:
        # Defensive normalisation: callers must never be able to smuggle
        # in mutable sequences. The validator already produces tuples,
        # but the type system allows callers to pass lists, and the
        # ``frozen=True`` contract on this dataclass is meaningless if
        # the contents are mutable.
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

    def all_issues(self) -> tuple[TimelineIssue, ...]:
        """Return the concatenation of errors followed by warnings.

        Useful for logging and for human-facing summaries where the
        distinction between error and warning is irrelevant.
        """
        return self.errors + self.warnings


class TimelineValidator(Protocol):
    """Protocol for structural validators of a :class:`Timeline`.

    Implementations must be *pure functions* of the supplied timeline:
    no I/O, no global state, no mutation of the input. They must never
    raise for recoverable structural issues; the timeline dataclasses
    are responsible for hard preconditions, while the validator is
    responsible for *reporting* problems in a structured form.
    """

    def validate(self, timeline: "Timeline") -> ValidationReport:
        """Inspect ``timeline`` and return a :class:`ValidationReport`.

        Parameters
        ----------
        timeline:
            The timeline to validate. Must not be mutated by the
            implementation.

        Returns
        -------
        ValidationReport
            A report describing every structural issue found. The
            report's ``is_valid`` flag is ``True`` if and only if no
            errors were reported.
        """
        ...


class DefaultTimelineValidator:
    """Reference implementation of :class:`TimelineValidator`.

    This validator checks the following structural invariants:

    * **Timeline scope**
        * The timeline contains at least one track.
        * The timeline has at least one clip with strictly positive
          length (i.e. there is some playable content on the timeline).

    * **Track scope**
        * The ``track_id`` is a non-empty string.
        * ``track_id`` is unique across the timeline.

    * **Clip scope**
        * The ``source_ref`` is a non-empty string.
        * The clip's ``length`` is strictly positive
          (zero or negative lengths are reported as errors).
        * The clip's ``start`` is non-negative (a negative start would
          place the clip before the timeline origin).

    The validator does **not** enforce:

    * Project-specific policy (for example, "a project must contain
      a video track"). Such rules belong to higher-level orchestrators.
    * The "no overlap on strict tracks" rule. That invariant is a
      *hard precondition* of :class:`TimelineTrack` and is enforced at
      construction time; re-reporting it here would be redundant and
      would conflate preconditions with structural findings.
    * Duplicate ``source_ref`` values. The same asset may legitimately
      appear on multiple tracks or multiple times within a single track
      (for example, a background plate reused across two shots).

    **On derived values.** The validator reasons exclusively about
    *primary facts* it observes while traversing clips and tracks. It
    does not call :meth:`Timeline.total_duration` (a derived value) and
    does not treat any derived property as a separate source of truth.
    Aggregate conclusions — for example, "the timeline has no playable
    content" — are formed by accumulating per-clip observations during
    the same traversal, not by consulting a precomputed aggregate.
    This keeps the validator aligned with the domain ownership of
    facts: clip length is owned by :class:`TimelineClip`; track
    identity is owned by :class:`TimelineTrack`; the timeline itself
    owns *only* its collection of tracks.

    The implementation is intentionally allocation-light: it produces
    two ``list[TimelineIssue]`` buffers and converts them to tuples
    only at the end. This keeps validation cheap enough to run on every
    edit without becoming a bottleneck in the pipeline.
    """

    def validate(self, timeline: "Timeline") -> ValidationReport:
        errors: list[TimelineIssue] = []
        warnings: list[TimelineIssue] = []

        if len(timeline.tracks) == 0:
            errors.append(
                TimelineIssue(
                    code=TimelineIssueCode.NO_TRACKS,
                    message="timeline contains no tracks",
                )
            )
            # A trackless timeline necessarily has no playable content,
            # but emitting both NO_TRACKS and NO_PLAYABLE_CONTENT would
            # report the same root cause twice. NO_TRACKS is the
            # stronger structural finding; we stop here.
            return ValidationReport(
                is_valid=False,
                errors=tuple(errors),
                warnings=tuple(warnings),
            )

        seen_track_ids: set[str] = set()
        has_positive_duration_clip: bool = False
        for track in timeline.tracks:
            track_has_playable = self._validate_track(
                track=track,
                seen_track_ids=seen_track_ids,
                errors=errors,
                warnings=warnings,
            )
            has_positive_duration_clip = (
                has_positive_duration_clip or track_has_playable
            )

        if not has_positive_duration_clip:
            errors.append(
                TimelineIssue(
                    code=TimelineIssueCode.NO_PLAYABLE_CONTENT,
                    message=(
                        "timeline has no clip with strictly positive length"
                    ),
                )
            )

        return ValidationReport(
            is_valid=not errors,
            errors=tuple(errors),
            warnings=tuple(warnings),
        )

    @staticmethod
    def _validate_track(
        track: "TimelineTrack",
        seen_track_ids: set[str],
        errors: list[TimelineIssue],
        warnings: list[TimelineIssue],
    ) -> bool:
        """Append structural issues for a single track to the buffers.

        ``seen_track_ids`` is mutated in place so that duplicate
        ``track_id``s are reported exactly once across the whole
        timeline rather than per-track.

        Returns
        -------
        bool
            ``True`` if this track contains at least one clip with
            strictly positive length, ``False`` otherwise. The caller
            ORs this across all tracks to decide whether the timeline
            has any playable content — an aggregate conclusion derived
            from primary per-clip facts, never from a precomputed
            aggregate property of the timeline.
        """

        if not track.track_id:
            errors.append(
                TimelineIssue(
                    code=TimelineIssueCode.EMPTY_TRACK_ID,
                    message="track has an empty track_id",
                )
            )
        elif track.track_id in seen_track_ids:
            errors.append(
                TimelineIssue(
                    code=TimelineIssueCode.DUPLICATE_TRACK_ID,
                    message=(
                        f"duplicate track_id {track.track_id!r} "
                        f"in timeline"
                    ),
                    track_id=track.track_id,
                )
            )
        else:
            seen_track_ids.add(track.track_id)

        track_has_playable: bool = False
        for index, clip in enumerate(track.clips):
            if not clip.source_ref:
                errors.append(
                    TimelineIssue(
                        code=TimelineIssueCode.EMPTY_SOURCE_REF,
                        message=(
                            f"clip at index {index} on track "
                            f"{track.track_id!r} has an empty source_ref"
                        ),
                        track_id=track.track_id,
                        clip_index=index,
                    )
                )

            if clip.length.milliseconds <= 0:
                errors.append(
                    TimelineIssue(
                        code=TimelineIssueCode.NON_POSITIVE_CLIP_LENGTH,
                        message=(
                            f"clip {clip.source_ref!r} at index {index} "
                            f"on track {track.track_id!r} has "
                            f"non-positive length "
                            f"({clip.length.milliseconds}ms)"
                        ),
                        track_id=track.track_id,
                        clip_index=index,
                    )
                )
            else:
                track_has_playable = True

            if clip.start.milliseconds < 0:
                errors.append(
                    TimelineIssue(
                        code=TimelineIssueCode.NEGATIVE_CLIP_START,
                        message=(
                            f"clip {clip.source_ref!r} at index {index} "
                            f"on track {track.track_id!r} has a "
                            f"negative start "
                            f"({clip.start.milliseconds}ms)"
                        ),
                        track_id=track.track_id,
                        clip_index=index,
                    )
                )

        return track_has_playable


# ---------------------------------------------------------------------------
# Timeline builder
# ---------------------------------------------------------------------------
#
# The :class:`Timeline` and :class:`TimelineTrack` value objects are
# purely structural. They do not know how to *originate* their content —
# they only describe the result. Something has to read the upstream
# planning data (:class:`ProductionPlan`, :class:`ScriptPackage`,
# :class:`AssetPackage`) and turn it into a :class:`Timeline`.
#
# That something is :class:`TimelineBuilder`. It is the single,
# mechanical, replaceable component that performs that translation. The
# builder is intentionally *stupid* — it does not decide pacing, music,
# transitions, camera motion, subtitle segmentation, or any other
# editorial choice. Its only job is:
#
#   1. Normalise the inputs.
#   2. Resolve asset references via the injected :class:`AssetResolver`.
#   3. Place initial clips on role-keyed tracks.
#   4. Return an immutable :class:`Timeline` plus its
#      :class:`ValidationReport`.
#
# The builder does **not**:
#
#   * Decide which music track to use (Music Engine concern).
#   * Decide where to insert transitions (Transition Engine concern).
#   * Decide pacing, rhythm, or beat-matching (Pacing Engine concern).
#   * Decide camera motion (Camera Motion Engine concern).
#   * Decide subtitle segmentation (Subtitle Engine concern) — and
#     crucially, the builder does **not** create a SUBTITLE track or
#     any placeholder subtitle clips. The Subtitle Engine owns
#     subtitle tracks end-to-end.
#   * Create effects, filters, or compositing layers (Effects Engine
#     concern).
#   * Probe media, open files, call AI providers, or perform any I/O.
#   * Mutate its inputs.
#
# Properties the builder guarantees:
#
#   * **Pure** — no I/O, no global state, no side effects beyond the
#     resolver calls it makes.
#   * **Deterministic** — given the same ``BuilderInput`` and the same
#     injected dependencies, the builder produces the same clips in
#     the same order on the same tracks.
#   * **Idempotent** — repeated calls with the same input and the same
#     dependencies produce :class:`Timeline` objects that compare
#     *equal*. No timestamps, no UUIDs, no global counters.
#   * **Validating** — every constructed timeline is passed through the
#     injected :class:`TimelineValidator` before being returned. If the
#     report is invalid, the builder raises
#     :class:`TimelineBuilderValidationError` carrying the report.
# ---------------------------------------------------------------------------


class TrackRole(str, Enum):
    """Editorial *role* of a track in the timeline.

    Roles are an editorial concept that lives one level above
    :class:`TrackKind`. They describe the *purpose* of a track in the
    edit (``voice``, ``music``, ``sfx``…), while :class:`TrackKind`
    describes the *technical kind* of media it carries. The builder
    uses roles to decide which tracks to create by default; the role
    then maps to a concrete :class:`TrackKind` for the actual
    :class:`TimelineTrack` value object.
    """

    VIDEO = "video"
    OVERLAY = "overlay"
    GRAPHICS = "graphics"
    VOICE = "voice"
    MUSIC = "music"
    SFX = "sfx"


#: Static mapping from :class:`TrackRole` to :class:`TrackKind`.
#: This is the single source of truth for the role -> kind translation.
#: Adding a new role requires updating this mapping *and* the
#: :class:`TimelineBuilderConfig` default for ``roles``; the builder
#: itself does not embed the mapping as policy.
ROLE_TO_KIND: dict[TrackRole, TrackKind] = {
    TrackRole.VIDEO: TrackKind.VIDEO,
    TrackRole.OVERLAY: TrackKind.OVERLAY,
    TrackRole.GRAPHICS: TrackKind.GRAPHIC,
    TrackRole.VOICE: TrackKind.VOICE,
    TrackRole.MUSIC: TrackKind.MUSIC,
    TrackRole.SFX: TrackKind.SFX,
}


class MusicCueTreatment(str, Enum):
    """How the builder translates a :class:`MusicCue` into a clip.

    The builder does not select music — the :class:`AssetResolver` does.
    This enum only describes the *geometric* translation of a cue
    (start/duration) into a clip rectangle on the MUSIC track.
    """

    PLACE_AT_START_OF_OVERLAP = "place_at_start_of_overlap"


class SfxCueTreatment(str, Enum):
    """How the builder translates a :class:`SfxCue` into a clip."""

    PLACE_AT_INSTANT = "place_at_instant"


class BuilderInputPurpose(str, Enum):
    """The role an :class:`AssetReference` plays when resolving assets.

    The builder produces :class:`AssetReference` objects with a
    ``purpose`` so the resolver (and any logging / audit layer) can
    distinguish a primary video asset from a music cue, an sfx cue,
    a voiceover, and so on. The set of purposes is intentionally
    closed and small — it mirrors the editorial roles the builder
    knows about, not the full asset taxonomy.
    """

    PRIMARY_VIDEO = "primary_video"
    VOICE = "voice"
    MUSIC = "music"
    SFX = "sfx"


@dataclass(frozen=True, slots=True)
class AssetReference:
    """A request to the :class:`AssetResolver` to materialise a source_ref.

    The reference is the *only* information the builder hands to the
    resolver. It identifies (a) which scene the asset belongs to, (b)
    what editorial role the asset plays, and (c) an optional
    sub-identifier for cases where one scene has multiple assets of
    the same role (for example, several SFX cues on the same scene).
    The resolver is free to interpret these fields however it likes;
    the builder treats the returned string as opaque.

    ``scene_index`` is the index of the body scene the asset belongs
    to. The sentinel value ``-1`` means "not scene-bound" — used
    for voice segments and any other top-level asset that does not
    correspond to a single body scene.
    """

    scene_index: int
    purpose: BuilderInputPurpose
    sub_id: str = ""

    def __post_init__(self) -> None:
        if self.scene_index < -1:
            raise ValueError(
                f"AssetReference.scene_index must be >= -1 "
                f"(sentinel for not scene-bound), got "
                f"{self.scene_index}"
            )


class AssetResolver(Protocol):
    """Resolves an :class:`AssetReference` into a timeline source_ref.

    Implementations may hit a database, a content-addressed cache, a
    network, or a signed-URL service. The builder does not know which
    and must not assume any particular resolution strategy.

    Contract
    --------
    * The returned string is opaque to the builder. It is used as the
      ``source_ref`` on the :class:`TimelineClip` and is the only
      handle downstream engines have for the asset.
    * The implementation must be **deterministic** for a given
      :class:`AssetReference`. The builder's idempotence guarantee
      depends on this.
    * Implementations should raise :class:`AssetNotFoundError` (or a
      subclass of it) when the asset cannot be resolved. Other
      exceptions are propagated unchanged.
    """

    def resolve(self, reference: AssetReference) -> str:
        """Return the source_ref for the given reference.

        Raises
        ------
        AssetNotFoundError
            If the asset cannot be resolved.
        """
        ...


class VoiceSegmentSource(str, Enum):
    """Identifies a contiguous voice source declared by the input.

    The builder creates one VOICE clip per declared source. This enum
    exists so the builder can refer to segment identities in a
    *domain-neutral* way — it does not name "Hook", "Intro", "Body",
    or "Ending" directly, because future script packages may add
    ``SPONSOR``, ``CTA``, or any other segment.

    The mapping from this enum to the concrete fields of
    :class:`ScriptPackage` lives in :class:`DefaultTimelineBuilder`
    and is intentionally the *only* place that knows the script's
    current segment structure.
    """

    HOOK = "hook"
    INTRO = "intro"
    BODY = "body"
    ENDING = "ending"


@dataclass(frozen=True, slots=True)
class VoiceSegment:
    """A contiguous voice source described by the input package.

    The builder treats each :class:`VoiceSegment` as one unit of
    voiceover that should become a single VOICE clip. The
    :attr:`start_ms` is computed from the script's accumulated scene
    durations and is *not* read from the input package directly —
    this is what makes the placement deterministic.
    """

    source: VoiceSegmentSource
    start_ms: int
    length_ms: int

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise ValueError(
                f"VoiceSegment.start_ms must be >= 0, got {self.start_ms}"
            )
        if self.length_ms < 0:
            raise ValueError(
                f"VoiceSegment.length_ms must be >= 0, got {self.length_ms}"
            )


@dataclass(frozen=True, slots=True)
class BuilderInput:
    """The single input bundle accepted by :class:`TimelineBuilder`.

    Bundling the inputs in a frozen dataclass (rather than as separate
    parameters on ``build(...)``) keeps the call signature stable as
    new packages are added (``StylePackage``, ``VoicePackage``,
    ``BrandPackage``…). The builder is forward-compatible by field
    addition, never by signature change.
    """

    plan: ProductionPlan
    script: ScriptPackage
    assets: AssetPackage


@dataclass(frozen=True, slots=True)
class TimelineBuilderConfig:
    """Configuration for a single :meth:`TimelineBuilder.build` call.

    All fields have safe defaults. The defaults are deliberately
    conservative: one track per editorial role, no spacing between
    scenes, and the standard cue-to-clip translations.
    """

    roles: tuple[TrackRole, ...] = (
        TrackRole.VIDEO,
        TrackRole.OVERLAY,
        TrackRole.GRAPHICS,
        TrackRole.VOICE,
        TrackRole.MUSIC,
        TrackRole.SFX,
    )
    music_cue_treatment: MusicCueTreatment = (
        MusicCueTreatment.PLACE_AT_START_OF_OVERLAP
    )
    sfx_cue_treatment: SfxCueTreatment = SfxCueTreatment.PLACE_AT_INSTANT


@dataclass(frozen=True, slots=True)
class BuiltTimeline:
    """The result of a successful :meth:`TimelineBuilder.build` call.

    The :class:`ValidationReport` is returned even on success so the
    caller can inspect warnings (for example, structural issues that
    the builder chose to leave for the caller to decide on).
    """

    timeline: Timeline
    report: ValidationReport


class TimelineBuilderError(Exception):
    """Base class for all :class:`TimelineBuilder` errors."""


class AssetNotFoundError(TimelineBuilderError):
    """Raised by an :class:`AssetResolver` when an asset cannot be resolved.

    Resolver implementations should raise this (or a subclass) for
    missing assets. The builder propagates the exception unchanged.
    """


class TimelineBuilderValidationError(TimelineBuilderError):
    """Raised when the constructed timeline fails structural validation.

    The full :class:`ValidationReport` is carried on the exception
    so that callers, logging, and any future UI can inspect every
    issue without re-running the validator.
    """

    def __init__(self, report: ValidationReport) -> None:
        message = (
            f"built timeline is invalid: "
            f"{len(report.errors)} error(s), "
            f"{len(report.warnings)} warning(s)"
        )
        super().__init__(message)
        self.report: ValidationReport = report

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return (
            f"TimelineBuilderValidationError(errors="
            f"{len(self.report.errors)}, warnings="
            f"{len(self.report.warnings)})"
        )


class TimelineBuilder(Protocol):
    """Protocol for timeline builders.

    Implementations take a :class:`BuilderInput` and an optional
    :class:`TimelineBuilderConfig`, and return a :class:`BuiltTimeline`.
    The protocol does not prescribe how the builder obtains
    ``source_ref``s — that is delegated to the injected
    :class:`AssetResolver`.
    """

    def build(
        self,
        input: BuilderInput,
        config: TimelineBuilderConfig | None = None,
    ) -> BuiltTimeline:
        """Construct a :class:`Timeline` from the given input.

        Parameters
        ----------
        input:
            The planning + script + asset packages to translate.
        config:
            Optional per-call configuration. If ``None``, a default
            :class:`TimelineBuilderConfig` is used.

        Returns
        -------
        BuiltTimeline
            The constructed timeline and its validation report.

        Raises
        ------
        AssetNotFoundError
            If the :class:`AssetResolver` cannot resolve a required
            asset.
        TimelineBuilderValidationError
            If the constructed timeline fails structural validation.
        TimelineBuilderError
            For other unrecoverable builder-level failures.
        """
        ...


def _seconds_to_ms(value: float) -> int:
    """Convert a non-negative number of seconds to integer milliseconds.

    Uses banker's rounding (Python's default ``round``) to keep the
    conversion deterministic across runs. Negative values are
    rejected — the builder never produces negative starts.
    """
    if value < 0:
        raise ValueError(f"duration must be non-negative, got {value}")
    return int(round(value * 1000))


class DefaultTimelineBuilder:
    """Reference implementation of :class:`TimelineBuilder`.

    The default builder is mechanical and dependency-driven:

    * **Resolver-injected**: every ``source_ref`` on a clip is obtained
      by calling ``self._asset_resolver.resolve(reference)``. The
      builder has no fallback or identity policy.
    * **Validator-injected**: every constructed timeline is run
      through ``self._validator`` before being returned. The default
      is :class:`DefaultTimelineValidator`.
    * **Configurable**: per-call configuration is supplied via
      :class:`TimelineBuilderConfig`; the constructor itself takes no
      per-project state.

    What it places, in order:

    1. **One track per role** (from ``config.roles``), with track ids
       of the form ``"<role>:0"`` (deterministic, role-based).
    2. **One VIDEO clip per scene**, with ``source_ref`` from the
       resolver (``purpose=PRIMARY_VIDEO``).
    3. **One VOICE clip per declared voice segment** (hook, intro,
       body, ending), with ``source_ref`` from the resolver
       (``purpose=VOICE``). The builder treats "contiguous voice
       source" as the unit of placement — it does not hard-code the
       four names; the mapping from script fields to segments lives
       in :meth:`_collect_voice_segments` and can be extended without
       touching the rest of the builder.
    4. **One MUSIC clip per music cue**, with ``source_ref`` from
       the resolver (``purpose=MUSIC``).
    5. **One SFX clip per SFX cue**, with ``source_ref`` from the
       resolver (``purpose=SFX``).

    The builder never creates a SUBTITLE track and never creates a
    placeholder clip. Subtitle placement is the Subtitle Engine's
    responsibility, end-to-end.

    Idempotence
    -----------
    The builder is idempotent: calling :meth:`build` twice with the
    same ``input``, ``config``, resolver, and validator produces
    :class:`Timeline` objects that compare equal. There are no
    timestamps, no UUIDs, no global counters, no hidden mutable
    state. Track ids are derived from the role and the per-role
    index. Clip start times are derived from the script's
    accumulated scene durations in input order.
    """

    def __init__(
        self,
        asset_resolver: AssetResolver,
        validator: TimelineValidator | None = None,
    ) -> None:
        if asset_resolver is None:
            raise ValueError("asset_resolver is required")
        self._asset_resolver: AssetResolver = asset_resolver
        self._validator: TimelineValidator = (
            validator if validator is not None else DefaultTimelineValidator()
        )

    def build(
        self,
        input: BuilderInput,
        config: TimelineBuilderConfig | None = None,
    ) -> BuiltTimeline:
        cfg = config if config is not None else TimelineBuilderConfig()

        # 1) Initialise one empty track per role, with deterministic ids.
        tracks: dict[TrackRole, list[TimelineClip]] = {
            role: [] for role in cfg.roles
        }

        # 2) Compute the cumulative start time of each scene so clips
        #    placed later (voice, music, sfx) can be offset correctly.
        scene_starts_ms: list[int] = self._compute_scene_starts_ms(input)

        # 3) Place one VIDEO clip per scene.
        for scene_index, scene in enumerate(input.script.body.scenes):
            start_ms = scene_starts_ms[scene_index]
            video_ref = self._asset_resolver.resolve(
                AssetReference(
                    scene_index=scene_index,
                    purpose=BuilderInputPurpose.PRIMARY_VIDEO,
                )
            )
            length_ms = _seconds_to_ms(scene.duration_sec)
            if length_ms > 0 and TrackRole.VIDEO in tracks:
                tracks[TrackRole.VIDEO].append(
                    TimelineClip(
                        source_ref=video_ref,
                        start=Duration(start_ms),
                        length=Duration(length_ms),
                        clip_id=f"video:{scene_index}",
                    )
                )

        # 4) Place VOICE clips, one per declared voice segment.
        for segment in self._collect_voice_segments(input):
            if segment.length_ms <= 0:
                # A zero-length segment has nothing to play; skip it
                # rather than emitting a non-positive-length clip
                # (which the validator would then flag).
                continue
            if TrackRole.VOICE not in tracks:
                continue
            voice_ref = self._asset_resolver.resolve(
                AssetReference(
                    scene_index=-1,  # voice segments are not scene-bound
                    purpose=BuilderInputPurpose.VOICE,
                    sub_id=segment.source.value,
                )
            )
            tracks[TrackRole.VOICE].append(
                TimelineClip(
                    source_ref=voice_ref,
                    start=Duration(segment.start_ms),
                    length=Duration(segment.length_ms),
                )
            )

        # 5) Place MUSIC and SFX clips from cues, offset by scene start.
        for scene_index, scene in enumerate(input.script.body.scenes):
            scene_start_ms = scene_starts_ms[scene_index]
            for cue_index, cue in enumerate(scene.music):
                self._place_music_cue(
                    tracks=tracks,
                    cue=cue,
                    scene_start_ms=scene_start_ms,
                    scene_index=scene_index,
                    cue_index=cue_index,
                )
            for cue_index, cue in enumerate(scene.sfx):
                self._place_sfx_cue(
                    tracks=tracks,
                    cue=cue,
                    scene_start_ms=scene_start_ms,
                    scene_index=scene_index,
                    cue_index=cue_index,
                )

        # 6) Materialise tracks as immutable TimelineTrack objects.
        timeline_tracks: list[TimelineTrack] = []
        for role in cfg.roles:
            kind = ROLE_TO_KIND[role]
            timeline_tracks.append(
                TimelineTrack(
                    track_id=f"{role.value}:0",
                    kind=kind,
                    clips=tuple(tracks[role]),
                )
            )

        timeline = Timeline(tracks=tuple(timeline_tracks))

        # 7) Validate. Always.
        report = self._validator.validate(timeline)
        if not report.is_valid:
            raise TimelineBuilderValidationError(report)

        return BuiltTimeline(timeline=timeline, report=report)

    # --- placement helpers ---------------------------------------------

    def _compute_scene_starts_ms(self, input: BuilderInput) -> list[int]:
        """Return the cumulative start time (ms) of each body scene.

        Pre-body segments (hook, intro) are *not* represented as
        scenes in the body — they are voice segments with their own
        start times computed separately. Body scenes start at
        ``max(0, ...)`` relative to the body's own origin.
        """
        starts: list[int] = []
        cursor_ms = 0
        for scene in input.script.body.scenes:
            starts.append(cursor_ms)
            cursor_ms += _seconds_to_ms(scene.duration_sec)
        return starts

    def _collect_voice_segments(
        self,
        input: BuilderInput,
    ) -> tuple[VoiceSegment, ...]:
        """Collect every contiguous voice source declared by the script.

        The mapping from :class:`ScriptPackage` fields to
        :class:`VoiceSegment` is the **only** place that knows the
        current script's segment structure. To support a future
        segment (for example, a ``SPONSOR`` or ``CTA`` block), this
        is the only method that needs to be extended — the rest of
        the builder iterates over whatever segments are returned
        here.
        """
        segments: list[VoiceSegment] = []
        cursor_ms = 0

        hook_len = _seconds_to_ms(input.script.hook.duration_sec)
        if hook_len > 0:
            segments.append(
                VoiceSegment(
                    source=VoiceSegmentSource.HOOK,
                    start_ms=cursor_ms,
                    length_ms=hook_len,
                )
            )
            cursor_ms += hook_len

        intro_len = _seconds_to_ms(input.script.intro.duration_sec)
        if intro_len > 0:
            segments.append(
                VoiceSegment(
                    source=VoiceSegmentSource.INTRO,
                    start_ms=cursor_ms,
                    length_ms=intro_len,
                )
            )
            cursor_ms += intro_len

        body_len = sum(
            _seconds_to_ms(scene.duration_sec)
            for scene in input.script.body.scenes
        )
        if body_len > 0:
            segments.append(
                VoiceSegment(
                    source=VoiceSegmentSource.BODY,
                    start_ms=cursor_ms,
                    length_ms=body_len,
                )
            )
            cursor_ms += body_len

        ending_len = _seconds_to_ms(input.script.ending.duration_sec)
        if ending_len > 0:
            segments.append(
                VoiceSegment(
                    source=VoiceSegmentSource.ENDING,
                    start_ms=cursor_ms,
                    length_ms=ending_len,
                )
            )

        return tuple(segments)

    def _place_music_cue(
        self,
        tracks: dict[TrackRole, list[TimelineClip]],
        cue: Any,
        scene_start_ms: int,
        scene_index: int,
        cue_index: int,
    ) -> None:
        if TrackRole.MUSIC not in tracks:
            return
        start_ms = scene_start_ms + _seconds_to_ms(cue.start_sec)
        length_ms = _seconds_to_ms(cue.end_sec - cue.start_sec)
        if length_ms <= 0:
            return
        music_ref = self._asset_resolver.resolve(
            AssetReference(
                scene_index=scene_index,
                purpose=BuilderInputPurpose.MUSIC,
                sub_id=str(cue_index),
            )
        )
        tracks[TrackRole.MUSIC].append(
            TimelineClip(
                source_ref=music_ref,
                start=Duration(start_ms),
                length=Duration(length_ms),
            )
        )

    def _place_sfx_cue(
        self,
        tracks: dict[TrackRole, list[TimelineClip]],
        cue: Any,
        scene_start_ms: int,
        scene_index: int,
        cue_index: int,
    ) -> None:
        if TrackRole.SFX not in tracks:
            return
        start_ms = scene_start_ms + _seconds_to_ms(cue.at_sec)
        length_ms = _seconds_to_ms(cue.duration_sec)
        if length_ms <= 0:
            return
        sfx_ref = self._asset_resolver.resolve(
            AssetReference(
                scene_index=scene_index,
                purpose=BuilderInputPurpose.SFX,
                sub_id=str(cue_index),
            )
        )
        tracks[TrackRole.SFX].append(
            TimelineClip(
                source_ref=sfx_ref,
                start=Duration(start_ms),
                length=Duration(length_ms),
            )
        )

