"""Same thread receive/draft/reply contract, with real image bytes and no platform requests."""
import json
from types import SimpleNamespace

import pytest

from tests.support.social_channels import Wire, direct, receive, set_access
from tests.support.social_channels import social_ready as social_ready
from tests.support.social_channels import social_studio as social_studio
from tuber_studio.agent.social.models import Decision, Send
from tuber_studio.core.social import InboundVisual, VisualInput
from tuber_studio.persona.assets.memes import MemeLabels


@pytest.fixture
async def visuals(ready, monkeypatch):
    state, s, wire, adapter = ready
    await s.close()
    wire.abilities = [*Wire.abilities, "receive_visual_direct", "receive_visual_group", "gif_direct"]
    wire.image_mimes = ("image/gif",)
    await s.logout("wire")
    await s.login("wire", {})
    set_access(s, capabilities=wire.abilities)
    content = (s.runtime.settings.root / "assets/whale/cheerful.gif").read_bytes()
    calls = []

    async def download(session, context, index):
        assert session == {"token": "server-secret"}
        assert context["visual_sources"][index]["token"] == "private-media-reference"
        calls.append(index)
        return VisualInput(content=content)

    async def observation(provider, data, **kwargs):
        assert data == content and kwargs["animated"]
        return {"labels": MemeLabels(description="挥动尾巴", action_description="先摇尾，再抬尾", emotion_progression="开心", interaction_direction="向对方示意")}, None

    monkeypatch.setattr(wire, "download_visual", download)
    monkeypatch.setattr(s.runtime.operation_llm, "config", {"base_url":"http://127.0.0.1:8000/v1"}, raising=False)
    monkeypatch.setattr(s.runtime.meme_harvester, "_visual_provider", SimpleNamespace(config={"base_url":"http://127.0.0.1:8000/v1"}))
    monkeypatch.setattr("tuber_studio.agent.social.inbound_media.classify_meme_with_vlm", observation)
    return s, wire, calls, content


def image_message(key="goal", text=""):
    return direct(key, text).model_copy(update={"visuals": [InboundVisual(kind="animation", readable=True)],
        "context": {"token": "reply-secret", "visual_sources": [{"token":"private-media-reference"}]}})


async def test_visual_only_reply_uses_real_scoped_observation_and_preserves_source(visuals, monkeypatch):
    s, wire, calls, content = visuals
    cat = s.runtime.pets.catalog
    asset = await cat.register(s.runtime.character, content, title="开心", emotions=["cheerful"],
        source={"kind":"user_upload", "author":"fixture"}, license={"name":"fixture"})
    old_count = len(cat.management(s.runtime.character))
    async def choose(payload):
        assert payload["input"] == ""
        assert payload["received_visuals"][0]["action_description"] == "先摇尾，再抬尾"
        assert any(m["meme_id"] == asset["asset_id"] for m in payload["memes"])
        return Decision(action="meme", meme_id=asset["asset_id"], signals={"novelty": True})
    monkeypatch.setattr(s, "decide", choose)
    key, mid = receive(s, image_message())
    assert s.thread(key).messages[-1].visuals[0].status == "pending"
    assert "private-media-reference" not in str(s.store.all("SELECT * FROM social_messages"))
    await s.draft(key, mid)
    assert calls == [0] and not wire.calls and len(cat.management(s.runtime.character)) == old_count
    message = s.message(mid)
    assert "visual_sources" not in s.secrets.read(message["context"], {})
    assert message["text"] == "" and json.loads(message["audit"])["visuals"][0]["status"] == "observed"
    with monkeypatch.context() as outside:
        outside.setattr(s.runtime.operation_llm, "config", {**s.runtime.operation_llm.config, "base_url":"https://external.example/v1"})
        assert s.received_visuals(*s.conversation(key), message) == [{"kind":"animation", "status":"metadata_only"}]
        assert s.thread(key).messages[0].visuals[0].status == "observed"
    draft = s.thread(key).messages[-1]
    assert draft.direction == "out" and draft.meme_id == asset["asset_id"] and not draft.text
    await s.send(key, Send(request_id="drawn-image", reply_to=mid, draft_id=draft.id, meme_id=asset["asset_id"]))
    assert len(wire.calls) == 1 and wire.calls[0].image.content == content and not wire.calls[0].text
    _, follow = receive(s, direct("follow", "哈哈"))
    payload, _ = s.context(*s.conversation(key), s.message(follow))
    assert any("received_visuals" in m for m in payload["conversation"])
    assert any(m.get("expression", {}).get("asset_id") == asset["asset_id"] for m in payload["conversation"])
    assert len(cat.management(s.runtime.character)) == old_count


async def test_receive_grant_and_local_provider_are_checked_before_fetch(visuals, monkeypatch):
    s, wire, calls, _ = visuals
    set_access(s, capabilities=[*Wire.abilities])
    key, mid = receive(s, image_message("blocked"))
    assert s.message(mid)["state"] == "blocked"
    with pytest.raises(ValueError):
        await s.draft(key, mid)
    assert not calls
    set_access(s, capabilities=wire.abilities)
    key, mid = receive(s, image_message("external"))
    monkeypatch.setattr(s.runtime.meme_harvester, "_visual_provider", SimpleNamespace(config={"base_url":"https://external.example/v1"}))
    async def choose(payload):
        assert payload["received_visuals"][0]["status"] == "unavailable"
        return Decision(action="silence", signals={})
    monkeypatch.setattr(s, "decide", choose)
    await s.draft(key, mid)
    assert not calls and not wire.calls
    assert "visual_sources" not in s.secrets.read(s.message(mid)["context"], {})



@pytest.mark.parametrize("extra_text", ["", "我给你画一幅海边的合照，轮廓简化了。"])
async def test_explicit_picture_is_real_scoped_attachment_not_gallery(ready, monkeypatch, extra_text):
    from io import BytesIO

    from PIL import Image

    state, s, wire, _ = ready
    await s.close()
    wire.abilities = [*Wire.abilities, "image_direct"]
    wire.image_mimes = ("image/png",)
    await s.logout("wire")
    await s.login("wire", {})
    set_access(s, capabilities=wire.abilities)
    gallery_before = len(s.runtime.pets.catalog.management(s.runtime.character))
    async def choose(payload):
        assert "create_image" in payload["interaction"]["available_actions"]
        assert payload["visual_delivery"] == {"image_only":True,"image_with_text":False,"can_create":True}
        assert "draw_canvas" in payload["creative_tools"]
        return Decision(action="create_image", creative_delivery="requested_image_only", text=extra_text,
                        request_quote="和我画一张海边合照",
                        creative_call={"tool":"draw_canvas","composition":{"subject":"pair","setting":"sea"}},
                        signals={"novelty": True})
    async def plan(*args,**kwargs):
        pytest.fail("explicit procedure must not call second planner")
    monkeypatch.setattr(s, "decide", choose)
    monkeypatch.setattr("tuber_studio.operations.channels.attachments.creation.plan_picture", plan)
    key, mid = receive(s, direct("create", "和我画一张海边合照"))
    await s.draft(key, mid)
    draft = s.thread(key).messages[-1]
    if extra_text:
        assert draft.state=="silent" and not draft.artifact_id and not wire.calls
        return
    assert draft.artifact_id and draft.artifact_url and not draft.meme_id and not draft.text
    data = s.preview_creative(draft.id)
    with Image.open(BytesIO(data["content"])) as image:
        assert image.format == "PNG" and image.size == (640,512)
    assert len(s.runtime.pets.catalog.management(s.runtime.character)) == gallery_before
    await s.send(key, Send(request_id="original-picture", reply_to=mid, draft_id=draft.id, artifact_id=draft.artifact_id))
    receipt = s.thread(key).messages[-1]
    assert receipt.state == "verified" and receipt.artifact_id == draft.artifact_id
    assert wire.calls[0].image.artifact_id == draft.artifact_id and wire.calls[0].image.content == data["content"]
    assert not wire.calls[0].image.meme_id and len(s.runtime.pets.catalog.management(s.runtime.character)) == gallery_before
    assert not s.runtime.pets.catalog.recent_usage(session_key=key)
    set_access(s, capabilities=Wire.abilities)
    with pytest.raises(ValueError):
        s.preview_creative(receipt.id)

async def test_static_webp_uses_same_gallery_identity_on_png_only_transport(ready, monkeypatch):
    import hashlib
    from io import BytesIO

    from PIL import Image

    state, s, wire, adapter = ready
    await s.close()
    wire.abilities = [*Wire.abilities, "image_direct"]
    wire.image_mimes = ("image/png",)
    await s.logout("wire")
    await s.login("wire", {})
    set_access(s, capabilities=wire.abilities)
    raw = (s.runtime.settings.root / "assets/whale/memes/archive-laptop-rage.webp").read_bytes()
    catalog = s.runtime.pets.catalog
    sha = hashlib.sha256(raw).hexdigest()
    current = catalog.management(s.runtime.character)
    item = next((x for x in current if x["sha256"] == sha), None)
    if item is None:
        item = await catalog.register(s.runtime.character, raw, title="电脑编译失败", emotions=["angry"],
                                      source={"kind":"user_upload","author":"fixture"},license={"name":"CC0 1.0"})
    before = len(catalog.management(s.runtime.character))
    key, mid = receive(s, direct("webp-png","电脑编译失败，好气哦"))
    async def choose(payload):
        found = next(x for x in payload["memes"] if x["meme_id"] == item["asset_id"])
        assert found["mime"] == "image/png"
        return Decision(action="meme",meme_id=item["asset_id"],signals={"novelty":True})
    monkeypatch.setattr(s, "decide", choose)
    await s.draft(key, mid)
    draft=s.thread(key).messages[-1]
    assert draft.meme_id == item["asset_id"] and not draft.text and not wire.calls
    await s.send(key, Send(request_id="webp-png",reply_to=mid,draft_id=draft.id,meme_id=item["asset_id"]))
    image = wire.calls[-1].image
    assert image.sha256 == sha and image.mime == "image/png" and image.source_mime == "image/webp"
    assert image.delivery_sha256 == hashlib.sha256(image.content).hexdigest() and image.credit == ""
    with Image.open(BytesIO(raw)) as old, Image.open(BytesIO(image.content)) as png:
        assert old.size == png.size and old.convert("RGBA").tobytes() == png.convert("RGBA").tobytes()
    assert catalog.read(item["asset_id"],s.runtime.character)["content"] == raw
    assert len(catalog.management(s.runtime.character)) == before

async def test_failed_static_representation_reranks_and_cannot_send(ready, monkeypatch):
    import hashlib

    from tuber_studio.infra.platforms.qq import QQChannel
    from tuber_studio.persona.assets.meme_representation import delivery_mime, prepare_representation

    _, s, wire, _ = ready
    catalog = s.runtime.pets.catalog
    rows=[]
    for path in (s.runtime.settings.root / "assets/whale/memes").glob("archive-*.webp"):
        raw=path.read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        item=next((x for x in catalog.management(s.runtime.character) if x["sha256"] == sha),None)
        if item is None:
            item=await catalog.register(s.runtime.character, raw, title=path.stem, emotions=["cheerful"],
                                        source={"kind":"user_upload","author":"1cyberlangke1"},
                                        license={"name":"CC0 1.0"})
        rep=prepare_representation(QQChannel().visual_profile(),item,raw,with_text=False)
        rows.append((len(rep.content),item,raw))
    assert len(rows)>=2
    rows.sort(key=lambda row:row[0])
    low,high=rows[0],rows[-1]
    assert low[0] < high[0]
    await s.close()
    wire.abilities=[*Wire.abilities,"image_direct"]
    wire.image_mimes=("image/png",)
    wire.image_bytes=low[0]
    await s.logout("wire")
    await s.login("wire",{})
    set_access(s,capabilities=wire.abilities)
    key, mid = receive(s,direct("oversize",high[1]["title"]+" "+low[1]["title"]))
    profile=s.image_profile(*s.conversation(key))
    assert delivery_mime(profile,high[1])=="image/png"
    with pytest.raises(ValueError):
        prepare_representation(profile,high[1],high[2],with_text=False)
    attempted=[]
    def observe(profile,asset,content,**kwargs):
        attempted.append(asset["asset_id"])
        return prepare_representation(profile,asset,content,**kwargs)
    monkeypatch.setattr("tuber_studio.agent.social.media.prepare_representation",observe)
    media=s.media_options(*s.conversation(key),context=high[1]["title"]+" "+low[1]["title"])
    assert high[1]["asset_id"] in attempted
    assert high[1]["asset_id"] not in {x.meme_id for x in media.candidates}
    assert media.candidates and any(x.meme_id==low[1]["asset_id"] for x in media.candidates)
    with pytest.raises(ValueError):
        await s.send(key, Send(request_id="oversize", reply_to=mid,meme_id=high[1]["asset_id"]))
    assert not wire.calls


async def test_nonstandalone_real_gallery_item_is_not_a_standalone_reply(ready, monkeypatch):
    import hashlib
    _,s,wire,_=ready
    await s.close()
    wire.abilities=[*Wire.abilities,"image_direct"]
    wire.image_mimes=("image/png",)
    await s.logout("wire")
    await s.login("wire",{})
    set_access(s,capabilities=wire.abilities)
    raw=(s.runtime.settings.root/"assets/whale/memes/archive-laptop-rage.webp").read_bytes()
    cat=s.runtime.pets.catalog
    item=next((x for x in cat.management(s.runtime.character) if x["sha256"] == hashlib.sha256(raw).hexdigest()),None)
    if item is None:
        item=await cat.register(s.runtime.character,raw,title="电脑编译失败",emotions=["angry"],
                                source={"kind":"user_upload","author":"1cyberlangke1"},license={"name":"CC0 1.0"})
    cat.update_labels(item["asset_id"],interaction_labels={"standalone_response":"no"})
    key,mid=receive(s,direct("never-alone","电脑编译出错了，好气哦"))
    async def choose(payload):
        found=next(x for x in payload["memes"] if x["meme_id"]==item["asset_id"])
        assert found["labels"]["standalone_response"]=="no"
        return Decision(action="meme",meme_id=item["asset_id"],signals={"novelty":True})
    monkeypatch.setattr(s,"decide",choose)
    await s.draft(key,mid)
    assert s.thread(key).messages[-1].state=="silent" and not wire.calls

def test_normalize_visual_decision_preserves_required_text_and_combined_media():
    from tuber_studio.agent.social.decision import normalize_visual_decision
    optional = Decision(action="create_image", creative_delivery="requested_image_only", text="这是一句可省略的说明")
    required = optional.model_copy(update={"creative_delivery":"required_text","text":"你明确要求的说明"})
    source = dict(request="请画图", addressed=True, image_only=True, image_with_text=False)
    assert normalize_visual_decision(optional, **source).text == optional.text
    assert normalize_visual_decision(required, **source).text == required.text
    assert normalize_visual_decision(optional, **(source|{"image_with_text":True})).text == optional.text
    assert normalize_visual_decision(optional, **(source|{"request":""})).text == optional.text
    assert normalize_visual_decision(optional, **(source|{"addressed":False})).text == optional.text
    assert normalize_visual_decision(optional, **(source|{"image_only":False})).text == optional.text
    stray=Decision(action="reply",text="这件事可以这么回答。",meme_id="meme_original")
    assert normalize_visual_decision(stray, **source).meme_id == ""
    assert normalize_visual_decision(stray, **source).text == stray.text
    wrong=Decision(action="meme",text="",meme_id="meme_original")
    assert normalize_visual_decision(wrong, **source) == wrong


async def test_explicit_reply_keeps_text_and_does_not_send_stray_meme(ready, monkeypatch):
    _,s,wire,_=ready
    await s.close()
    wire.abilities=[*Wire.abilities,"image_direct"]
    wire.image_mimes=("image/png",)
    await s.logout("wire")
    await s.login("wire",{})
    set_access(s,capabilities=wire.abilities)
    key,mid=receive(s,direct("reply-not-image","这个问题怎么解释？"))
    async def choose(payload):
        assert "reply" in payload["interaction"]["available_actions"]
        return Decision(action="reply",text="这是一个网络代理的超时。",meme_id="meme_stray",signals={"novelty":True})
    monkeypatch.setattr(s,"decide",choose)
    await s.draft(key,mid)
    draft=s.thread(key).messages[-1]
    assert not draft.meme_id and draft.text=="这是一个网络代理的超时。"
    await s.send(key,Send(request_id="text-not-stray-meme",reply_to=mid,draft_id=draft.id,text=draft.text))
    assert len(wire.calls)==1 and wire.calls[0].image is None and wire.calls[0].text==draft.text


@pytest.mark.parametrize("incoming,text",[
    ("这段代码怎么写？","这个函数需要返回结果。"),
    ("今天终于把程序写完了。","太好了，终于能歇一下。"),
    ("可以画一幅合照吗？","我需要先解释你问的问题。"),
])
def test_invalid_original_picture_never_erases_existing_answer(incoming,text):
    from tuber_studio.agent.social.decision import normalize_visual_decision
    decision=Decision(action="create_image",creative_delivery="requested_image_only",text=text)
    normalized=normalize_visual_decision(decision,request=incoming,addressed=True,image_only=True,image_with_text=False)
    assert normalized.text==text and normalized.action=="create_image"


def test_named_action_schema_separates_text_creation_and_existing_images():
    from tuber_studio.agent.social.action_tools import decode_social_action, social_action_wire, social_tools
    from tuber_studio.infra.inference.responses_provider import FunctionCall, ResponseTurn
    payload={"interaction":{"available_actions":["reply","meme","silence","create_image"]},
        "creative_tools":{"draw_canvas":"简单原创程序画布"},
        "visual_delivery":{"image_only":True,"image_with_text":False}}
    tools = social_tools(payload)
    by_name = {t["name"]: t for t in tools}
    assert "text" not in by_name["draw_canvas"]["parameters"]["properties"]
    assert set(by_name["draw_canvas"]["parameters"]["required"])=={"request_quote","composition"}
    assert "composition" not in by_name["reply"]["parameters"]["properties"]
    _,definition=social_action_wire([],tools)
    assert definition["tool_choice"]["name"]=="choose_action"
    def response(name,args):
        return ResponseTurn("fixture",(FunctionCall("call","choose_action",{"action":{"name":name,"arguments":args}}),),"",{})
    reply=decode_social_action(response("reply",{"text":"实际技术答复"}),tools)
    assert (reply.action,reply.text)==("reply","实际技术答复")
    args={"request_quote":"请画我们两个人","composition":{"subject":"pair","setting":"night"}}
    result=decode_social_action(response("draw_canvas",args),tools)
    assert result.action=="create_image" and result.creative_call.tool=="draw_canvas" and not result.text
    with pytest.raises(ValueError,match="动作参数"):
        decode_social_action(response("draw_canvas",{**args,"text":"不可删的技术说明"}),tools)
    with pytest.raises(ValueError,match="动作参数"):
        decode_social_action(response("draw_canvas",{"composition":args["composition"]}),tools)


async def test_unbound_creative_action_never_calls_canvas(ready,monkeypatch):
    _,s,wire,_=ready
    await s.close()
    wire.abilities=[*Wire.abilities,"image_direct"]
    wire.image_mimes=("image/png",)
    await s.logout("wire")
    await s.login("wire", {})
    set_access(s,capabilities=wire.abilities)
    async def choose(payload):
        return Decision(action="create_image",request_quote="请画合照",
            creative_call={"tool":"draw_canvas","composition":{"subject":"pair","setting":"night"}},signals={"novelty":True})
    async def no_creation(*args,**kwargs):
        pytest.fail("unbound request must not execute image")
    monkeypatch.setattr(s,"decide",choose)
    monkeypatch.setattr(s.runtime.operation_images.creation,"execute_call",no_creation)
    for i,text in enumerate(("这个技术问题怎么解决？","今天项目完成啦")):
        key,mid=receive(s,direct("unbound"+str(i),text))
        await s.draft(key,mid)
        assert s.thread(key).messages[-1].state=="silent" and not wire.calls
