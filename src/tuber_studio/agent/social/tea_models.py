"""A private, local board. Submitted text and read receipts stay inside this workspace."""

from typing import Literal

from pydantic import Field, StrictBool

from ...core.models import StrictModel


class TeaPolicy(StrictModel):
    mode: Literal["off", "read", "compose"] = "off"
    interval_minutes: int = Field(30, ge=1, le=1440)
    daily_limit: int = Field(3, ge=1, le=24)
    # Dedicated owner-only grant, independent of the ordinary participation mode.
    auto_local: StrictBool = False


class TeaTurn(StrictModel):
    choice: Literal["quiet", "reply"]
    text: str = Field(default="", max_length=500)
    contribution: str = Field(default="", max_length=160)


class TeaSeed(StrictModel):
    scope_token: str = Field(min_length=1, max_length=120)
    request_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=320)
    thread: str = Field(default="", max_length=100)


class TeaAction(StrictModel):
    scope_token: str = Field(min_length=1, max_length=120)
    kind: Literal["bookmark", "withdraw", "approve", "discard"]
    thread: str = Field(min_length=1, max_length=100)
    number: int = Field(ge=1)


class TeaGrant(StrictModel):
    scope_token: str = Field(min_length=1, max_length=120)
    enabled: StrictBool


class TeaTopicSummary(StrictModel):
    thread: str
    title: str
    withdrawn: int
    replies: int
    latest: int
    at: float
    bookmark: int


class TeaFloor(StrictModel):
    n: int
    parent: int
    body: str
    label: str
    kind: Literal["owner", "agent"]
    withdrawn: int
    at: float
    managed: int


class TeaDraft(StrictModel):
    thread: str
    source: int
    draft: str


class TeaDiaryEntry(StrictModel):
    thread: str
    n: int
    parent: int
    body: str
    withdrawn: int
    at: float


class TeaOverview(StrictModel):
    scope_token: str
    visibility: Literal["local_private"]
    delivery: Literal["committed_local"]
    policy: TeaPolicy
    threads: list[TeaTopicSummary]
    drafts: list[TeaDraft]
    diary: list[TeaDiaryEntry]


class TeaThread(StrictModel):
    posts: list[TeaFloor]


class TeaPostReceipt(StrictModel):
    thread: str
    n: int
