from __future__ import annotations

import asyncio
import random


async def backoff_delay(
    attempt: int,
    base: float = 1.0,
    max_delay: float = 60.0,
) -> None:
    delay = min(base * (2**attempt), max_delay)
    jitter = random.uniform(0, delay * 0.5)
    await asyncio.sleep(delay + jitter)
