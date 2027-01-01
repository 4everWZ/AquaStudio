import json

import pytest

from tests.support.private_share import CANDIDATE, OBSERVATION, SHORT, SIGNALS, SOURCE, install_review
from tuber_studio.persona.conversation_review import assess_private_share
from tuber_studio.persona.interaction import Interaction


@pytest.mark.parametrize("channel", ["wire", "qq", "telegram", "bilibili_dm"])
def test_frozen_existing_candidate_has_same_private_review_trigger(channel):
    service = Interaction(None)
    scope = dict(channel=channel, account="fixture", character="whale", thread="share", actor="viewer",
                 event="incoming", text=SOURCE, allowed=("reply",), participation="direct")
    assert service.private_share_review_needed(**scope, proposed="reply", reply=CANDIDATE, signals=SIGNALS)
    assert not service.private_share_review_needed(**scope, proposed="reply", reply=SHORT, signals=SIGNALS)
    assert service.private_share_review_needed(**scope, proposed="reply", reply=OBSERVATION, signals=SIGNALS)
    request = scope | {"text": "落地动画还是一直飘，怎么改缓冲节奏？"}
    assert not service.private_share_review_needed(**request, proposed="reply", reply=CANDIDATE,
                                                   signals=SIGNALS.model_copy(update={"question": True}))


async def test_private_review_only_observed_current_material_and_local_provider(monkeypatch):
    from types import SimpleNamespace
    provider = SimpleNamespace(generate_json=None)
    calls = install_review(monkeypatch, provider, "supported")
    assert await assess_private_share(provider, text=SOURCE, reply=OBSERVATION,
                                      visuals=[{"status": "observed", "description": "一段帧动画",
                                                "url": "private sentinel", "asset_id": "private identifier"},
                                               {"status": "metadata_only", "caption_text": "unread sentinel"}]) == "supported"
    assert json.loads(calls[0][1]["content"])["observed_materials"] == [{"description": "一段帧动画"}]
    provider.config = {"base_url": "https://example.com"}
    assert await assess_private_share(provider, text=SOURCE, reply=CANDIDATE) == "unavailable"
    assert len(calls) == 1
