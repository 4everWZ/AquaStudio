"""Real gallery media and adapter payload tests; no external account or traffic."""

import base64
import hashlib
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from tuber_studio.core.channel_plugins import BUILTIN_VISUAL_CHANNEL_PROFILES
from tuber_studio.core.social import Outbound, SocialImage
from tuber_studio.infra.platforms.qq import QQChannel, QQOneBotChannel
from tuber_studio.infra.platforms.telegram import TelegramChannel
from tuber_studio.persona.assets.meme_attribution import delivery_credit
from tuber_studio.persona.assets.meme_representation import delivery_mime, prepare_representation
from tuber_studio.persona.assets.visual_director import filter_gallery_candidates

ROOT = Path(__file__).parents[2]
WEBP = ROOT / "assets/whale/memes/archive-laptop-rage.webp"
GIF = ROOT / "assets/whale/cheerful.gif"


def asset(path, credited=False):
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        item = dict(
            asset_id="fixture",
            title="真实图库原图",
            usage_scope="interaction_only",
            bytes=len(raw),
            mime_type=Image.MIME[im.format],
            width=im.width,
            height=im.height,
            frames=im.n_frames,
            animated=im.n_frames > 1,
            sha256=hashlib.sha256(raw).hexdigest(),
        )
    if credited:
        item["license"] = {
            "name": "作者 GIF 非商业分享许可（保留作者与网站链接）",
            "url": "https://github.com/Loping151/dsh-nekowhale-stickers/blob/main/LICENSE-ASSETS",
        }
        item["source"] = {"author": "可以叫我云大人 / 雾雪", "url": "https://kiriyuki.com/media/gif/real.gif"}
    else:
        item["license"] = {"name": "CC0 1.0"}
    return item, raw


def test_same_real_webp_png_represents_pixels_and_retains_source_identity():
    item, raw = asset(WEBP)
    qq = QQChannel().visual_profile()
    onebot = QQOneBotChannel().visual_profile()
    tg = TelegramChannel().visual_profile()
    for profile in (qq, onebot):
        assert delivery_mime(profile, item) == "image/png"
        projected = prepare_representation(profile, item, raw, with_text=False)
        assert projected.mime == "image/png" and projected.source_mime == "image/webp"
        assert hashlib.sha256(projected.content).hexdigest() == projected.delivery_sha256
        with Image.open(io.BytesIO(raw)) as source, Image.open(io.BytesIO(projected.content)) as output:
            assert (
                source.size == output.size
                and source.convert("RGBA").tobytes() == output.convert("RGBA").tobytes()
            )
        packet = SocialImage(
            meme_id=item["asset_id"],
            mime=projected.mime,
            sha256=item["sha256"],
            source_mime=projected.source_mime,
            delivery_sha256=projected.delivery_sha256,
            content=projected.content,
        )
        assert packet.sha256 == hashlib.sha256(raw).hexdigest()
        assert (
            packet.model_dump()["delivery_sha256"] == projected.delivery_sha256
            and "content" not in packet.model_dump()
        )
        assert projected == prepare_representation(profile, item, raw, with_text=False)
        with pytest.raises(ValueError):
            prepare_representation(profile.model_copy(update={"max_bytes": 10}), item, raw, with_text=False)
    assert prepare_representation(tg, item, raw, with_text=False).content == raw
    assert prepare_representation(tg, item, raw, with_text=False).delivery_sha256 is None
    animated, gif = asset(GIF)
    assert delivery_mime(qq, animated) is None
    with pytest.raises(ValueError):
        prepare_representation(qq, animated, gif)
    # A falsely declared static image must not silently yield a frame from animated bytes.
    with pytest.raises(ValueError):
        prepare_representation(
            qq, {**animated, "mime_type": "image/webp", "animated": False, "frames": 1}, gif
        )


def test_credit_is_recipient_bound_not_gallery_management():
    item, raw = asset(GIF, credited=True)
    qq = QQChannel().visual_profile()
    tg = TelegramChannel().visual_profile()
    onebot = QQOneBotChannel().visual_profile()
    studio = BUILTIN_VISUAL_CHANNEL_PROFILES["owner_chat"]
    assert delivery_credit(studio, item) == ""
    assert filter_gallery_candidates([item], studio)
    assert not filter_gallery_candidates([item], BUILTIN_VISUAL_CHANNEL_PROFILES["bilibili_dm"])
    assert not filter_gallery_candidates([item], BUILTIN_VISUAL_CHANNEL_PROFILES["bilibili_comment"])
    assert delivery_mime(qq, item) is None
    for profile in (tg, onebot):
        projected = prepare_representation(profile, item, raw, with_text=False)
        assert projected.content == raw and projected.mime == "image/gif"
        assert (
            "https://space.bilibili.com/103739" in projected.credit
            and "https://kiriyuki.com" in projected.credit
        )


async def test_telegram_actual_gif_payload_caption_and_receipt():
    item, raw = asset(GIF, credited=True)
    channel = TelegramChannel()
    credit = delivery_credit(channel.visual_profile(), item)
    image = SocialImage(
        meme_id=item["asset_id"], mime=item["mime_type"], sha256=item["sha256"], credit=credit, content=raw
    )
    msg = Outbound(id="one", scope="direct", peer="123", text="", image=image)
    captured = []

    def http(req):
        assert req.url.path.endswith("/sendAnimation")
        assert credit.encode() in req.content and raw in req.content
        captured.append(req)
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "message_id": 42,
                    "chat": {"id": 123},
                    "caption": credit,
                    "animation": {"file_id": "native-animation"},
                },
            },
        )

    channel = TelegramChannel(httpx.MockTransport(http))
    assert (
        await channel.send({"bot_token": "123456:abcdefghijklmnopqrstuvwxyz"}, msg, lambda: None)
    ).state == "verified"
    assert len(captured) == 1
    bad = TelegramChannel(
        httpx.MockTransport(
            lambda _: httpx.Response(
                200, json={"ok": True, "result": {"message_id": 42, "chat": {"id": 123}}}
            )
        )
    )
    assert (
        await bad.send({"bot_token": "123456:abcdefghijklmnopqrstuvwxyz"}, msg, lambda: None)
    ).state == "uncertain"


async def test_onebot_image_credit_in_same_message_and_readback():
    item, raw = asset(GIF, credited=True)
    credit = delivery_credit(QQOneBotChannel().visual_profile(), item)
    image = SocialImage(
        meme_id=item["asset_id"], mime=item["mime_type"], sha256=item["sha256"], credit=credit, content=raw
    )
    msg = Outbound(id="one", scope="direct", peer="67890", text="", image=image)
    remove_credit = False
    calls = []

    def http(req):
        data = json.loads(req.content)
        calls.append(req.url.path)
        if req.url.path.endswith("send_private_msg"):
            assert len(data["message"]) == 2
            assert data["message"][0]["type"] == "image"
            assert base64.b64decode(data["message"][0]["data"]["file"].split("://", 1)[1]) == raw
            assert data["message"][1] == {"type": "text", "data": {"text": credit}}
            return httpx.Response(200, json={"status": "ok", "data": {"message_id": 1}})
        segments = [{"type": "image", "data": {"file": "original.gif"}}]
        if not remove_credit:
            segments.append({"type": "text", "data": {"text": credit}})
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "data": {
                    "message_id": 1,
                    "message_type": "private",
                    "target_id": 67890,
                    "sender": {"user_id": 12345},
                    "message": segments,
                },
            },
        )

    ch = QQOneBotChannel(httpx.MockTransport(http))
    session = {"port": "5700", "access_token": "fixture-token", "account_id": "12345"}
    result = await ch.send(session, msg, lambda: None)
    assert result.state == "accepted"
    assert (await ch.readback(session, msg, result.receipt)).state == "verified"
    remove_credit = True
    assert (await ch.readback(session, msg, result.receipt)).state == "uncertain"
    assert len(calls) == 3


async def test_official_qq_uploads_real_lossless_png_representation_only():
    item, raw = asset(WEBP)
    rep = prepare_representation(QQChannel().visual_profile(), item, raw, with_text=False)
    image = SocialImage(
        meme_id=item["asset_id"],
        mime=rep.mime,
        sha256=item["sha256"],
        delivery_sha256=rep.delivery_sha256,
        source_mime=rep.source_mime,
        content=rep.content,
    )
    packet = Outbound(id="one", scope="direct", peer="peer", text="", image=image)
    phases, calls = [], []

    def http(req):
        if req.url.path.startswith("/app/"):
            return httpx.Response(200, json={"access_token": "test"})
        data = json.loads(req.content)
        calls.append(req.url.path)
        if req.url.path.endswith("/files"):
            assert base64.b64decode(data["file_data"]) == rep.content and data["file_name"] == "image.png"
            assert data["srv_send_msg"] is False and phases == [True]
            return httpx.Response(200, json={"file_info": "staged"})
        assert data == {"msg_type": 7, "media": {"file_info": "staged"}} and phases == [True, False]
        return httpx.Response(200, json={"id": "out", "timestamp": "2026-07-21T10:00:00+08:00"})

    qq = QQChannel(httpx.MockTransport(http))
    out = await qq.send(
        {"app_id": "123", "secret": "fixture-secret"}, packet, lambda upload=False: phases.append(upload)
    )
    assert out.state == "verified" and len(calls) == 2
    # QQ without a verified same-message caption must reject a credited payload before even auth.
    credited = packet.model_copy(
        update={"image": image.model_copy(update={"credit": "图源：https://kiriyuki.com"})}
    )
    assert (
        await qq.send({"app_id": "123", "secret": "fixture-secret"}, credited, pytest.fail)
    ).state == "rejected"
    assert len(calls) == 2


async def test_telegram_actual_frame_types_and_native_receipt():
    # Three distinct real frames, not a MIME-labelled string or static fallback.
    frames = [Image.new("RGB", (24, 24), c) for c in ("red", "blue", "green")]
    blobs = {}
    for fmt in ("GIF", "WEBP"):
        buf = io.BytesIO()
        frames[0].save(buf, format=fmt, save_all=True, append_images=frames[1:], duration=70, loop=0)
        blobs[fmt] = buf.getvalue()
        with Image.open(io.BytesIO(blobs[fmt])) as im:
            assert im.n_frames == 3
            assert len({im.seek(i) or im.convert("RGB").getpixel((12, 12)) for i in range(3)}) == 3
    static = io.BytesIO()
    frames[0].save(static, format="WEBP")
    blobs["static"] = static.getvalue()
    session = {"bot_token": "123456:abcdefghijklmnopqrstuvwxyz"}
    result_type = "animation"
    calls = []

    def handle(req):
        endpoint = req.url.path.rsplit("/", 1)[-1]
        calls.append(endpoint)
        blob = blobs["GIF"] if endpoint == "sendAnimation" else blobs["static"]
        assert blob in req.content
        result = {"message_id": 42, "chat": {"id": 123}}
        if result_type in {"animation", "document"}:
            result[result_type] = {"file_id": "native-file"}
        elif result_type == "photo":
            result["photo"] = [{"file_id": "native-photo"}]
        return httpx.Response(200, json={"ok": True, "result": result})

    ch = TelegramChannel(httpx.MockTransport(handle))

    def packet(fmt):
        raw = blobs[fmt]
        mime = "image/gif" if fmt == "GIF" else "image/webp"
        return Outbound(
            id="frame",
            scope="direct",
            peer="123",
            text="",
            image=SocialImage(
                meme_id="three-frames", mime=mime, sha256=hashlib.sha256(raw).hexdigest(), content=raw
            ),
        )

    assert (await ch.send(session, packet("GIF"), lambda: None)).state == "verified"
    for result_type in ("photo", "document", "id"):
        assert (await ch.send(session, packet("GIF"), lambda: None)).state == "uncertain"
    before = len(calls)
    assert (await ch.send(session, packet("WEBP"), lambda: None)).state == "rejected"
    assert len(calls) == before
    with Image.open(io.BytesIO(blobs["WEBP"])) as im:
        item = dict(
            asset_id="anim",
            usage_scope="interaction_only",
            bytes=len(blobs["WEBP"]),
            mime_type="image/webp",
            width=im.width,
            height=im.height,
            frames=3,
            animated=True,
            license={"name": "CC0"},
            source={},
        )
    assert delivery_mime(ch.visual_profile(), item) is None
    with pytest.raises(ValueError):
        prepare_representation(ch.visual_profile(), {**item, "animated": False, "frames": 1}, blobs["WEBP"])
    result_type = "photo"
    assert (await ch.send(session, packet("static"), lambda: None)).state == "verified"
    assert calls == ["sendAnimation"] * 4 + ["sendPhoto"]


async def test_onebot_uncertain_without_actual_image_segment_even_for_cc0():
    item, raw = asset(GIF)

    def packet(credit):
        return Outbound(
            id="one",
            scope="direct",
            peer="67890",
            text="",
            image=SocialImage(
                meme_id=item["asset_id"],
                mime=item["mime_type"],
                sha256=item["sha256"],
                content=raw,
                credit=credit,
            ),
        )

    segments = []
    calls = []

    def handle(req):
        data = json.loads(req.content)
        calls.append(req.url.path)
        if req.url.path.endswith("send_private_msg"):
            assert data["message"][0]["type"] == "image"
            assert raw == base64.b64decode(data["message"][0]["data"]["file"].split("://", 1)[1])
            return httpx.Response(200, json={"status": "ok", "data": {"message_id": 1}})
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "data": {
                    "message_id": 1,
                    "message_type": "private",
                    "target_id": 67890,
                    "sender": {"user_id": 12345},
                    "message": segments,
                },
            },
        )

    ch = QQOneBotChannel(httpx.MockTransport(handle))
    session = {"port": "5700", "access_token": "fixture-token", "account_id": "12345"}
    for credit in ("", "图源：https://kiriyuki.com"):
        msg = packet(credit)
        r = await ch.send(session, msg, lambda: None)
        assert r.state == "accepted"
        text = [{"type": "text", "data": {"text": credit}}] if credit else []
        for segments in (text, [{"type": "image", "data": {}}] + text):
            assert (await ch.readback(session, msg, "1")).state == "uncertain"
        segments[:] = [{"type": "image", "data": {"file": "actual.gif"}}] + text
        assert (await ch.readback(session, msg, "1")).state == "verified"
