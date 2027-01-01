"""Receipt-backed video delivery contracts. The adapter owns the signed-in session."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from .channel_plugins import ChannelPlugin
from .models import StrictModel


class PublicationTarget(StrictModel):
    platform: str = Field(min_length=1)
    account_id: str = ""
    reason: str | None = None
    environment: dict[str, str | bool] = Field(default_factory=dict)
    catalog_url: str = ""
    declaration_url: str = ""
    source_prefix: str = ""


class PublicationError(RuntimeError):
    """Operator-safe adapter failure. Only a definite refusal permits a retry."""

    def __init__(self, message: str, *, rejected: bool = False):
        super().__init__(message)
        self.rejected = rejected


@dataclass(frozen=True)
class VideoSubmission:
    title: str
    summary: str
    category_tid: int
    tags: tuple[str, ...]
    output_path: Path
    cover_path: Path | None
    digest: str
    timeout: float
    submission_guard: Callable[[], AbstractAsyncContextManager]


@dataclass(frozen=True)
class VideoSession:
    account_id: str
    submit: Callable[[VideoSubmission], Awaitable[dict[str, Any]]]


@runtime_checkable
class VideoPublisher(ChannelPlugin, Protocol):
    """Adapters must enter submission_guard exactly once at the irreversible send."""

    def publication_target(
        self, account: Any, *, runner: Callable | None, probe_environment: bool = False,
    ) -> PublicationTarget: ...
    def publication_id(self, receipt: dict) -> str | None: ...
    async def prepare_video(self, account: Any, *, runner: Callable | None) -> VideoSession: ...
    async def verify_video(self, receipt: dict, account_id: str) -> dict: ...
