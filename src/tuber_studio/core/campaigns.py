"""Optional channel extension for vetted platform activities. No arbitrary URL, HTML or tool input."""

from collections.abc import Callable
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, StrictBool

from .channel_plugins import ChannelPlugin
from .models import StrictModel


class CampaignOffer(StrictModel):
    key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    revision: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    account_id: str = Field(min_length=1)
    # Only audited, non-personal titles may cross the channel boundary.
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^/:?#@\\\r\n]+$")
    expires_at: float | None = Field(gt=0, allow_inf_nan=False)
    access: Literal["unverified", "free", "paid", "disclosure", "new_grant"] = "unverified"
    authorized: StrictBool = False
    transport: Literal["api", "browser", "unavailable"] = "unavailable"
    public_reflection: StrictBool = False


class CampaignReceipt(StrictModel):
    status: Literal["confirmed", "uncertain", "rejected"]
    receipt_id: str = Field(default="", pattern=r"^[a-zA-Z0-9_-]{0,120}$")


@runtime_checkable
class CampaignChannel(ChannelPlugin, Protocol):
    """Channel owns evidence, fresh grant verification and the one permitted interaction."""

    async def campaign_offers(self, account_id: str) -> list[CampaignOffer]: ...
    async def participate(self, offer: CampaignOffer, *, before_send: Callable[[], None]) -> CampaignReceipt: ...
    async def reconcile_campaign(self, offer: CampaignOffer) -> CampaignReceipt: ...


class ActivityLead(StrictModel):
    name: str
    url: str
    matched: list[str]
    listing_from: str
    listing_until: str
    status: Literal["rules_required"] = "rules_required"


class RuleCheck(StrictModel):
    criterion: str
    outcome: Literal["pass", "fail", "check"]
    detail: str


class ActivityRuleCard(StrictModel):
    name: str
    url: str
    reviewed: str
    decision: Literal["manual_review", "incompatible"]
    topic: str
    checks: list[RuleCheck]


class ActivityDiscovery(StrictModel):
    status: Literal["not_requested", "available", "no_match", "unavailable", "partial"]
    checked_at: str | None = None
    examined: int = 0
    leads: list[ActivityLead] = Field(default_factory=list)
    directory: str = ""
    rules: list[ActivityRuleCard] = Field(default_factory=list)


@runtime_checkable
class PublicActivityCatalog(Protocol):
    async def public_video_activity_catalog(self, labels: list[str], *, cut: dict) -> dict: ...
