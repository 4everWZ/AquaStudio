"""Protocol fixtures for authenticated inbound images and their original source binding."""
import io

import httpx
import pytest
from PIL import Image

from tests.support.social_media_wire import QQ_SESSION, WX_SESSION
from tests.support.social_media_wire import QQ_STAMP as _STAMP
from tests.support.social_media_wire import WX_URL as _URL
from tests.support.social_media_wire import qq_dispatch as _dispatch
from tests.support.social_media_wire import wx_encrypt as _encrypt
from tests.support.social_media_wire import wx_media as _media
from tuber_studio.plugins.qq.backend.official import QQChannel, webhook
from tuber_studio.plugins.qq.backend.onebot import _decode_event as onebot_event
from tuber_studio.plugins.telegram.backend import TelegramChannel, _decode_message
from tuber_studio.plugins.wechat.backend.ilink import WeixinILinkChannel, _event


def png():
    out = io.BytesIO()
    Image.new("RGB", (24, 24), "red").save(out, format="PNG")
    return out.getvalue()


async def test_qq_signed_image_only_and_no_arbitrary_download(monkeypatch):
    data = png()
    calls = []
    def handle(req):
        calls.append(req.url.host)
        assert req.url.host == "qqbot.ugcimg.cn" and "authorization" not in req.headers
        return httpx.Response(200, content=data)
    monkeypatch.setattr(webhook.time, "time", lambda: int(_STAMP))
    channel = QQChannel(httpx.MockTransport(handle))
    event, = (await channel.callback(QQ_SESSION, *_dispatch({"content_type":"image/png", "url":"https://qqbot.ugcimg.cn/userimage/example.png"}))).events
    assert not event.text and not event.forwarded and event.visuals[0].readable
    assert (await channel.download_visual(QQ_SESSION, event.context, 0)).content == data
    with pytest.raises(ValueError):
        await channel.download_visual(QQ_SESSION, {**event.context, "peer":"different"}, 0)
    other, = (await channel.callback(QQ_SESSION, *_dispatch({"content_type":"image/png", "url":"https://example.org/image.png"}))).events
    assert not other.visuals[0].readable
    assert calls == ["qqbot.ugcimg.cn"]


async def test_telegram_photo_sticker_and_native_animation_distinct():
    data = png()
    session = {"bot_token":"123456:abcdefghijklmnopqrstuvwxyz", "bot_id":"123456"}
    msg = {"message_id":1, "chat":{"type":"private","id":123}, "from":{"id":123}, "date":1}
    event = _decode_message(session, {**msg, "photo":[{"file_id":"file1", "file_size":len(data)}]})
    assert event and not event.text and event.visuals[0].kind == "image"
    paths = []
    def handle(req):
        paths.append(req.url.path)
        if req.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok":True,"result":{"file_path":"photos/file.png"}})
        return httpx.Response(200, content=data)
    channel = TelegramChannel(httpx.MockTransport(handle))
    assert (await channel.download_visual(session, event.context, 0)).content == data
    sticker = _decode_message(session, {**msg,"sticker":{"file_id":"sticker","is_animated":True,"emoji":"🐋"}})
    assert sticker.visuals[0].kind == "sticker" and not sticker.visuals[0].readable and sticker.visuals[0].hint == "🐋"
    assert len(paths) == 2


def test_onebot_native_face_and_image_without_text():
    event = onebot_event({"account_id":"12345"}, {"post_type":"message", "message_type":"private",
        "sub_type":"friend", "user_id":67890, "message_id":123, "message":[
            {"type":"face", "data":{"id":"14"}},
            {"type":"image", "data":{"url":"https://multimedia.nt.qq.com.cn/download?image=test"}},
            {"type":"mface", "data":{"url":"file:///private.png"}}]})
    assert not event.text and [v.kind for v in event.visuals] == ["emoji","image","sticker"]
    assert [v.readable for v in event.visuals] == [False,True,False]


async def test_ilink_native_image_decrypts_only_verified_context():
    data = png()
    event = _event(WX_SESSION, {"from_user_id":"peer", "to_user_id":"bot", "message_id":1, "message_type":1,
        "message_state":2,"context_token":"original", "item_list":[{"type":2,"image_item":{"media":_media(full_url=_URL)}}]})
    assert event.visuals[0].readable and not event.forwarded
    calls = []
    def handle(req):
        calls.append(str(req.url))
        assert str(req.url) == _URL
        return httpx.Response(200, content=_encrypt(data))
    channel = WeixinILinkChannel(httpx.MockTransport(handle))
    assert (await channel.download_visual(WX_SESSION,event.context,0)).content == data
    with pytest.raises(ValueError):
        await channel.download_visual(WX_SESSION,{**event.context,"message_id":"different"},0)
    assert len(calls) == 1
