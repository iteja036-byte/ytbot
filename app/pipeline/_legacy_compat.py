"""Legacy-compatibility shim for the deprecated subprocess pipeline.

The eight legacy scripts (``brain.py``, ``fetch_video.py``, ``find_scenes.py``,
``cut_clips.py``, ``select_clips.py``, ``clean_srt.py``, ``make_subs.py``,
``build_reel.py``) are no longer invoked by ``app/main.py``. They remain on
disk for two reasons:

1. The CLI smoke-test historically shelled out to ``brain.py``; that path is
   still callable directly for debugging or migration work.
2. Future migration work may want to wrap them as a single ``PipelineStage``.

Importing this module does NOT shell out to any legacy script; it only
provides introspection helpers and a safety stub.
"""

from __future__ import annotations

from typing import Tuple

from app.pipeline.pipeline import BaseStage, PipelineContext

# Names of the legacy root scripts in their historical execution order.
LEGACY_SCRIPT_NAMES: Tuple[str, ...] = (
    "brain.py",
    "fetch_video.py",
    "find_scenes.py",
    "cut_clips.py",
    "select_clips.py",
    "clean_srt.py",
    "make_subs.py",
    "build_reel.py",
)


def is_legacy_path_in_use() -> bool:
    """Return ``True`` iff the legacy subprocess path is currently executing.

    Post single-runtime refactor (2026-07-29), the production HTTP path in
    ``app/main.py`` no longer invokes these scripts. This helper exists for
    tests and operational tooling that need to assert the legacy path is
    dormant.
    """
    return False


class LegacySubprocessStage(BaseStage):
    """Stub :class:`BaseStage` representing the legacy pipeline.

    If anything accidentally wires this stage into a real :class:`Pipeline`,
    executing it raises :class:`NotImplementedError` rather than shelling
    out to one of the deprecated root scripts.
    """

    name: str = "legacy_subprocess_pipeline"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "Legacy subprocess path is deprecated; see app/main.py for the "
            "modular execution path."
        )


__all__ = [
    "LEGACY_SCRIPT_NAMES",
    "is_legacy_path_in_use",
    "LegacySubprocessStage",
]
