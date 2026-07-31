from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True, slots=True)
class RunRecord:
    timestamp: str
    prompt: str
    model: str
    provider: str
    response: str
    duration_ms: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Memory:
    records: tuple[RunRecord, ...] = ()
    _path: str | None = None

    @classmethod
    def from_path(cls, path: str) -> Memory:
        records: list[RunRecord] = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                for item in data if isinstance(data, list) else []:
                    if isinstance(item, dict):
                        records.append(RunRecord(
                            timestamp=item.get("timestamp", ""),
                            prompt=item.get("prompt", ""),
                            model=item.get("model", ""),
                            provider=item.get("provider", ""),
                            response=item.get("response", ""),
                            duration_ms=float(item.get("duration_ms", 0)),
                            metadata=item.get("metadata", {}),
                        ))
            except Exception:
                pass
        return cls(records=tuple(records), _path=path)

    def record(self, prompt: str, model: str, provider: str,
               response: str, duration_ms: float,
               metadata: dict[str, Any] | None = None) -> Memory:
        entry = RunRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            prompt=prompt,
            model=model,
            provider=provider,
            response=response,
            duration_ms=duration_ms,
            metadata=metadata or {},
        )
        return Memory(
            records=(*self.records, entry),
            _path=self._path,
        )

    def flush(self) -> None:
        if self._path is None:
            return
        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        data = [
            {
                "timestamp": r.timestamp,
                "prompt": r.prompt,
                "model": r.model,
                "provider": r.provider,
                "response": r.response,
                "duration_ms": r.duration_ms,
                "metadata": r.metadata,
            }
            for r in self.records
        ]
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def close(self) -> None:
        self.flush()
