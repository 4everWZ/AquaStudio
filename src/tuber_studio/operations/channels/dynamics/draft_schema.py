"""Native dynamic submission schemas, with and without public invitations."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ....core.models import StrictModel, tool_function
from .mention_intent import DynamicInvitation


class DynamicSourceEvidence(StrictModel):
    source_id: str = Field(min_length=1, max_length=280, description="已读取素材的 ID")
    source_excerpt: str = Field(min_length=1, max_length=300, description="从素材原文中逐字复制的短句，不含来源标签和作者栏")
    caption_excerpt: str = Field(min_length=1, max_length=300, description="从本次 content 逐字摘录这份素材支持的发现、感受或新进展")
    public_reference: bool = Field(description="true：读者需要回原出处核对的具体证据；false：仅影响灵感、情绪或语境，不需要公开评论图或链接")


class CitedDraft(StrictModel):
    disposition: Literal["post", "collect", "merge", "shelve"] = Field(
        default="post", description="post 分享，collect 私下积累，merge 联系旧灵感，shelve 搁置。后三项 content 仅写想法。"
    )
    content: str = Field(min_length=1, description="准备分享的完整动态正文")
    sources: list[DynamicSourceEvidence] = Field(max_length=12, description="真正用到的素材和对应片段，未使用素材时填空列表")

    @classmethod
    def from_checkpoint(cls, arguments):
        """Retain already-saved native receipts that predate public-reference selection."""
        fields = {key: value for key, value in arguments.items() if key != "invitations"}
        if isinstance(fields.get("sources"), list):
            fields["sources"] = [
                {"public_reference": True, **item} if isinstance(item, dict) else item
                for item in fields["sources"]
            ]
        return cls.model_validate(fields)


class DynamicDraftSubmission(CitedDraft):
    invitations: list[DynamicInvitation] = Field(
        default_factory=list, description="想请当事人参与这次话题时，从可邀请对象中选择并说明缘由。仅引用或署名填 []。",
    )


DYNAMIC_DRAFT_TOOL = tool_function(
    "submit_dynamic_draft",
    "一次提交最终动态正文及实际用到的材料。逐字摘录原素材和正文中的对应片段，两个片段可因转述而不同。"
    "逐项区分具体观点的公开证据和仅供写作的背景，后者 public_reference 填 false。"
    "不列未用候选。独立随想未取材时 sources 填 []。与取材或等待工具分开调用。",
    DynamicDraftSubmission,
)
_CITATION_ONLY_TOOL = tool_function(DYNAMIC_DRAFT_TOOL["name"], DYNAMIC_DRAFT_TOOL["description"], CitedDraft)
