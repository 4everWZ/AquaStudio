"""One bounded private review for an unsolicited substantive expansion, without a public ledger."""

from typing import Literal

from ..core.identity import without_model_identity
from ..core.meter import budgeted_json
from ..core.models import StrictModel
from ..core.store import dump
from ..core.validation import local_inference_endpoint


class PrivateShareAssessment(StrictModel):
    verdict: Literal["supported", "unverified"]


REVIEW = (
    "只核查同一私有会话本轮来信和拟答。对方已解决或分享成果时，自然的感想、庆祝、"
    "有实际依据的独立观点或真实纠错均可继续。不因长短或语气拒绝。"
    "没有实际作品/测量依据时，不能替对方诊断原因、断言发生了什么或者主动开处方，"
    "也不能把已解决的话题强行当求助。若拟答有这类不受支持的新增实质判断，选择 unverified。"
    "评判而非改稿；只输出 verdict。"
)


def holds_private_share(value):
    return value in ("unverified", "unavailable")


def invalidate_private_share_check(check, previous, current):
    """A feedback rewrite cannot reuse an assessment of different words."""
    if "private_share_review" in check and current != previous:
        check["private_share_review"] = "unavailable"
        check.setdefault("output", {})["needs_review"] = True
    return check


async def assess_private_share(provider, *, text, reply, visuals=(), check=None):
    """Only the already-authorized local inference route may evaluate this private candidate."""
    config = getattr(provider, "config", None)
    url = config.get("base_url", "") if isinstance(config, dict) else getattr(config, "base_url", "")
    if not local_inference_endpoint(url):
        return "unavailable"
    # Carry observations already visible in this same turn, never IDs, URLs, old private memory, or images.
    observed = [{key: v[key] for key in ("description", "action_description", "caption_text")
                 if v.get(key)} for v in visuals if v.get("status") == "observed"]
    messages = [{"role": "system", "content": REVIEW},
                {"role": "user", "content": dump(dict(current_message=text, proposed_reply=reply,
                                                       observed_materials=observed))}]
    if check:
        check()
    try:
        with without_model_identity():
            raw = await budgeted_json(provider, messages, PrivateShareAssessment.model_json_schema(),
                                      max_tokens=256)
        result = PrivateShareAssessment.model_validate(raw).verdict
    except Exception:
        # An unavailable review is a draft status, never a judgment that the share deserves silence.
        result = "unavailable"
    if check:
        check()
    return result
