"""All board reads and writes require the Studio administrator. No public/machine endpoint."""

from pydantic import Field

from ...agent.social.tea_models import (
    TeaAction,
    TeaGrant,
    TeaOverview,
    TeaPolicy,
    TeaPostReceipt,
    TeaSeed,
    TeaThread,
)
from ...core.models import StrictModel


class TeaSettings(StrictModel):
    scope_token: str = Field(min_length=1, max_length=120)
    policy: TeaPolicy


def register_tea_routes(router, runtime, checked):
    @router.get("/teahouse", response_model=TeaOverview)
    async def tea_overview():
        with checked():
            return runtime.teahouse.overview()

    @router.get("/teahouse/threads/{thread}", response_model=TeaThread)
    async def tea_thread(thread: str, scope_token: str, after: int = 0):
        with checked():
            runtime.teahouse.check(scope_token)
            if after < 0:
                raise ValueError("起始楼层无效")
            return {"posts": runtime.teahouse.posts(thread, after=after)}

    @router.post("/teahouse/settings", response_model=TeaOverview)
    async def tea_settings(body: TeaSettings):
        with checked():
            b = runtime.teahouse
            b.check(body.scope_token)
            if body.policy.auto_local != b.policy().auto_local:
                raise ValueError("免逐条审核须用专用授权开关")
            b.configure_policy(body.policy.model_dump(exclude={"auto_local"}))
            return b.overview()

    @router.post("/teahouse/grant", response_model=TeaOverview)
    async def tea_grant(body: TeaGrant):
        with checked():
            runtime.teahouse.grant(body)
            return runtime.teahouse.overview()

    @router.post("/teahouse/topics", response_model=TeaPostReceipt)
    async def tea_seed(body: TeaSeed):
        with checked():
            receipt = runtime.teahouse.seed(body)
            runtime.agenda.wake()
            return receipt

    @router.post("/teahouse/actions", response_model=TeaOverview)
    async def tea_action(body: TeaAction):
        with checked():
            runtime.teahouse.action(body)
            return runtime.teahouse.overview()
