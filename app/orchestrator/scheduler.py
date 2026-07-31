from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Job:
    id: str
    description: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Scheduler:
    jobs: tuple[Job, ...] = ()

    def submit(self, job: Job) -> Scheduler:
        return Scheduler(jobs=(*self.jobs, job))

    def pending(self) -> tuple[Job, ...]:
        return self.jobs

    def clear(self) -> Scheduler:
        return Scheduler()
