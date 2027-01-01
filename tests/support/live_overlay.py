"""Test playback sink and guarded condition wait."""

import asyncio
from typing import Any


class _Overlay:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def send_json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


async def _wait_for(predicate, *, timeout: float = 3.0):
    async with asyncio.timeout(timeout):
        while not (result := predicate()):
            await asyncio.sleep(0.01)
        return result
