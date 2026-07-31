from __future__ import annotations

import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True, slots=True)
class Span:
    event: str
    timestamp: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Telemetry:
    level: str = "INFO"
    spans: tuple[Span, ...] = ()

    def __post_init__(self) -> None:
        self._configure_logging()

    def _configure_logging(self) -> None:
        level = getattr(logging, self.level.upper(), logging.INFO)
        logger = logging.getLogger("orchestrator")
        logger.setLevel(level)
        if not logger.handlers:
            handler = logging.StreamHandler(sys.stderr)
            handler.setFormatter(logging.Formatter(
                "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            ))
            logger.addHandler(handler)

    def trace(self, event: str, **attrs: Any) -> None:
        span = Span(
            event=event,
            timestamp=datetime.now(timezone.utc).isoformat(),
            attributes=attrs,
        )
        object.__setattr__(self, "spans", (*self.spans, span))
        logger = logging.getLogger("orchestrator")
        logger.debug("trace %s %s", event, attrs if attrs else "")

    def flush(self) -> None:
        pass

    def close(self) -> None:
        for handler in logging.getLogger("orchestrator").handlers[:]:
            handler.close()
            logging.getLogger("orchestrator").removeHandler(handler)
