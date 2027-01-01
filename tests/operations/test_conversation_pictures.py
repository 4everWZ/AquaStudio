"""Exercise a real original drawing through the shared creator and durable PNG store."""
import asyncio
import hashlib
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
from PIL import Image

from tuber_studio.core.channel_plugins import VisualChannelProfile
from tuber_studio.core.drawing import CreativePicture, DrawingScope
from tuber_studio.core.plugins import PluginHub, PluginRegistry
from tuber_studio.core.store import Store
from tuber_studio.infra.media.image_backends import OmniGatewayImageBackend, register_builtin_image_backends
from tuber_studio.operations.channels.attachments.creation import plan_picture
from tuber_studio.operations.channels.attachments.images import OperationImages
from tuber_studio.persona.assets.illustration_policy import save_illustration_policy

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/drawing/evening-inlet.json"


class OriginalPictureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "isolated.db", [])
        self.addCleanup(self.store.close)
        self.hub = PluginHub()
        self.reg = PluginRegistry("image_backend", store=self.store)
        register_builtin_image_backends(self.reg)
        self.hub.register_registry("image_backend", self.reg)
        self.images = OperationImages(None, self.store, plugins=self.hub)
        self.scope = DrawingScope(account_id="demo-account", character_id="demo-character", channel="qq",
                                  thread_id="conversation-a", source_id="drawing-request", private=True)
        self.profile = VisualChannelProfile(channel_id="qq", platform="qq", latency_budget="fast_preferred",
                              deferred_generation_allowed=True, supports_image_only=True, supports_image_with_text=False)
        self.picture = CreativePicture.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
        save_illustration_policy(self.store, {"use_memes": False, "generate_images": False})

    async def create(self, check=lambda: None, **kwargs):
        return await self.images.creation.create(self.scope, self.picture, profile=self.profile, check=check, **kwargs)

    async def test_real_scoped_drawing(self):
        first, duplicate = await asyncio.gather(self.create(), self.create())
        self.assertEqual(first, duplicate)
        self.assertEqual((first["source_kind"], first["status"]), ("drawing", "ready"))
        second_connection = OperationImages(None, self.store, plugins=self.hub)
        image = second_connection.creation.read(self.scope, first["artifact_id"], profile=self.profile)
        with Image.open(BytesIO(image["content"])) as decoded:
            self.assertEqual((decoded.format, decoded.size), ("PNG", (640, 512)))
            decoded.load()
            self.assertGreater(len(decoded.getcolors(maxcolors=1_000_000)), 100)
            self.assertEqual(decoded.getpixel((480, 100)), (247, 214, 147))  # moon
            self.assertEqual(decoded.getpixel((10, 20)), (64, 85, 117))  # sky
        self.assertEqual(image["sha256"], hashlib.sha256(image["content"]).hexdigest())
        self.assertEqual((image["model"], image["adapters"]), ("", []))
        other = self.scope.model_copy(update={"thread_id": "conversation-b"})
        with self.assertRaises(LookupError):
            second_connection.creation.read(other, first["artifact_id"], profile=self.profile)
        with self.assertRaises(ValueError):
            second_connection.creation.read(self.scope, first["artifact_id"], profile=self.profile, with_text=True)
        stored = self.store.one("SELECT material,brief,remote_id FROM operation_image_jobs")
        self.assertNotIn(self.picture.prompt, json.dumps(stored))
        self.assertIsNone(stored["remote_id"])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM operation_image_artifacts")["n"], 1)

    async def test_distinct_drawings_and_revoked_output(self):
        first = await self.create()
        other = self.scope.model_copy(update={"source_id": "second-explicit-request"})
        picture = CreativePicture.model_validate({"prompt": "A single red planet in empty space",
            "drawing": {"background": "#161B32", "strokes": [
                {"op": "ellipse", "points": [[400, 400], [620, 620]], "color": "#D46B68"}]}})
        alternative = await self.images.creation.create(other, picture, profile=self.profile, check=lambda: None)
        image = self.images.creation.read(other, alternative["artifact_id"], profile=self.profile)
        with Image.open(BytesIO(image["content"])) as decoded:
            self.assertEqual(decoded.getpixel((260,260)), (212,107,104))
            self.assertEqual(decoded.size, (512,512))
        self.assertNotEqual(first["artifact_id"], alternative["artifact_id"])
        self.reg.set_enabled("local_canvas", False)
        with self.assertRaisesRegex(ValueError, "授权"):
            self.images.creation.read(other, alternative["artifact_id"], profile=self.profile)

    async def test_stroke_plan_uses_budget_for_actual_drawing_not_reasoning(self):
        calls = []

        async def generate_json(messages, schema, *, max_tokens, enable_thinking):
            calls.append((max_tokens, enable_thinking))
            self.assertIn("drawing", schema["properties"])
            return self.picture.model_dump()

        @asynccontextmanager
        async def offline_generation(mode):
            self.assertEqual(mode, "direct")
            yield

        provider = SimpleNamespace(config={"base_url":"http://127.0.0.1:8000/v1"},generate_json=generate_json)
        runtime = SimpleNamespace(operation_llm=provider,offline_generation=offline_generation)
        result = await plan_picture(runtime,"画一张海边合照",character={"name":"Aqua"},private=True)
        self.assertEqual(calls,[(4000,False)])
        self.assertEqual(result,self.picture)

    async def test_programmatic_fallback_on_actual_budget_failure_and_no_local_planner(self):
        from tuber_studio.infra.inference.http_api import InferenceBudgetExceeded

        calls = []
        async def fail(messages, schema, *, max_tokens, enable_thinking):
            calls.append((max_tokens, enable_thinking))
            raise InferenceBudgetExceeded("exact previous typed gateway failure")
        @asynccontextmanager
        async def offline_generation(mode):
            yield
        runtime = SimpleNamespace(operation_llm=SimpleNamespace(
            config={"base_url":"http://127.0.0.1:8000/v1"}, generate_json=fail),
            offline_generation=offline_generation)
        request = "你能画一幅印象里我们两个的合影吗？我不要现成表情包。"
        plan=await plan_picture(runtime,request,character={"name":"Aqua"},private=True)
        self.assertEqual((plan._planning_origin,plan._planning_reason),("procedural","InferenceBudgetExceeded"))
        self.assertEqual(calls,[(4000,False)])
        result=await self.images.creation.create(self.scope,plan,profile=self.profile,check=lambda:None)
        data=self.images.creation.read(self.scope,result["artifact_id"],profile=self.profile)
        self.assertEqual((data["source_kind"],data["plan_origin"], data["planning_reason"]),("drawing","procedural","InferenceBudgetExceeded"))
        with Image.open(BytesIO(data["content"])) as im:
            self.assertEqual((im.format,im.size),("PNG",(640,512)))
            self.assertGreater(len(im.convert("RGB").getcolors(maxcolors=640*512)),100)
        absent=SimpleNamespace(operation_llm=SimpleNamespace(config={"base_url":"https://example.invalid"}))
        original=await plan_picture(absent,request,character={"name":"Aqua"},private=True)
        self.assertEqual(original.drawing,plan.drawing)
        signatures={data["sha256"]}
        for idx,query in enumerate(("画蓝色圆和红色三角形，中间有箭头","画一只猫在公园里","画一朵花和日落")):
            p=await plan_picture(absent,query,character={"name":"Aqua"},private=True)
            scope=self.scope.model_copy(update={"source_id":"query"+str(idx)})
            r=await self.images.creation.create(scope,p,profile=self.profile,check=lambda:None)
            a=self.images.creation.read(scope,r["artifact_id"],profile=self.profile)
            self.assertEqual(a["planning_reason"],"local_planner_unavailable")
            with Image.open(BytesIO(a["content"])) as im:
                self.assertEqual(im.format,"PNG")
                im.load()
            signatures.add(a["sha256"])
        self.assertEqual(len(signatures),4)
        for unsupported in ("画精确的电路结构图", "画一只狗在公园里", "画猫和鲸在海边"):
            with self.assertRaisesRegex(ValueError,"不能可靠表达"):
                await plan_picture(runtime,unsupported,character={"name":"Aqua"},private=True)

    def test_direct_canvas_preserves_moonlit_shared_activity_and_simple_geometry(self):
        from tuber_studio.persona.assets.procedural_drawing import procedural_picture

        scene = procedural_picture("月下在海边一起喝茶。", reason="explicit_local_canvas")
        assert scene and "pair in night" in scene.prompt
        assert scene.drawing.background == "#203952"
        geometry = procedural_picture("一起画一个蓝色圆", reason="explicit_local_canvas")
        assert geometry and "geometric shapes" in geometry.prompt
        assert procedural_picture("画猫和鲸在海边一起喝茶", reason="explicit_local_canvas") is None

    async def test_explicit_canvas_tool_draws_without_model_and_delivery_profiles(self):
        from pydantic import ValidationError

        from tuber_studio.core.drawing import CreativeCall
        from tuber_studio.core.social import Outbound, SocialImage
        from tuber_studio.infra.platforms.qq import QQChannel
        from tuber_studio.infra.platforms.telegram import TelegramChannel
        with self.assertRaises(ValidationError):
            CreativeCall(tool="draw_canvas",composition={"subject":"pair","shapes":[{"kind":"circle","color":"#659BCB"}]})
        for channel in (QQChannel(),TelegramChannel()):
            profile=channel.visual_profile()
            scope=self.scope.model_copy(update={"channel":profile.channel_id,"source_id":profile.channel_id})
            menu=await self.images.creation.available_tools(scope,profile=profile)
            self.assertIn("draw_canvas", menu)
            self.assertNotIn("generate_illustration", menu)
            call=CreativeCall(tool="draw_canvas",composition={"subject":"pair","setting":"night","object":"mug"})
            result=await self.images.creation.execute_call(SimpleNamespace(),scope,"画月光下两个朋友喝茶",call,
                      profile=profile,check=lambda:None)
            self.assertEqual((result["source_kind"],result["creative_tool"],result["plan_origin"]),
                             ("drawing","draw_canvas","procedural"))
            data=self.images.creation.read(scope,result["artifact_id"],profile=profile)
            with Image.open(BytesIO(data["content"])) as im:
                self.assertEqual((im.format, im.size), ("PNG", (640, 512)))
                im.load()
            image=SocialImage(artifact_id=result["artifact_id"],mime="image/png",sha256=data["sha256"],content=data["content"])
            stages = []
            calls = []

            def http(req):
                if req.url.path.startswith("/app/"):
                    return httpx.Response(200,json={"access_token":"fixture"})
                calls.append(req.url.path)
                if req.url.path.endswith("/files"):
                    import base64
                    body=json.loads(req.content)
                    self.assertEqual(base64.b64decode(body["file_data"]),data["content"])
                    return httpx.Response(200,json={"file_info":"local-art"})
                if req.url.path.endswith("/sendPhoto"):
                    self.assertIn(data["content"],req.content)
                    return httpx.Response(200,json={"ok":True,"result":{"message_id":1,"chat":{"id":123},
                        "photo":[{"file_id":"native-art"}]}})
                self.assertEqual(json.loads(req.content),{"msg_type":7,"media":{"file_info":"local-art"}})
                return httpx.Response(200,json={"id":"fixture","timestamp":"2026-12-31T10:00:00+08:00"})
            adapter=type(channel)(httpx.MockTransport(http))
            session={"app_id":"123","secret":"fixture","bot_token":"123456:abcdefghijklmnopqrstuvwxyz"}
            wire=await adapter.send(session,Outbound(id="art",scope="direct",peer="123",text="",image=image),
                                    lambda upload=False:stages.append(upload))
            self.assertEqual(wire.state,"verified")
            self.assertEqual(len(calls),2 if isinstance(channel,QQChannel) else 1)
        self.reg.set_enabled("local_canvas",False)
        self.assertNotIn("draw_canvas",await self.images.creation.available_tools(self.scope,profile=self.profile))
        with self.assertRaisesRegex(ValueError,"画布"):
            await self.images.creation.execute_call(SimpleNamespace(),self.scope,"画圆",
                CreativeCall(tool="draw_canvas",composition={"shapes":[{"kind":"circle","color":"#659BCB"}]}),
                profile=self.profile,check=lambda:None)
        with self.assertRaisesRegex(ValueError,"不能可靠"):
            await self.images.creation.execute_call(SimpleNamespace(),self.scope,"画精确电路",None,
                profile=self.profile,check=lambda:None)

    async def test_cold_cached_gateway_does_not_wake_or_submit(self):
        calls = []
        async def respond(req):
            calls.append((req.method, req.url.path))
            return httpx.Response(200, json={"base_model":"registered-but-asleep"},
                                  headers={"X-Omni-Capabilities-Source":"cached","X-Omni-Lifecycle":"cold"})
        plugin = OmniGatewayImageBackend(
            client_factory=lambda: httpx.AsyncClient(base_url="http://localhost/v1/",
                                                      transport=httpx.MockTransport(respond)))
        self.reg.register(plugin, replace=True)
        self.scope = self.scope.model_copy(update={"private":False})
        save_illustration_policy(self.store, {"use_memes": False, "generate_images": True})
        result = await self.create()
        self.assertEqual(result["source_kind"], "drawing")
        self.assertEqual(calls,[("GET","/v1/images/capabilities")])

    async def test_private_route_never_probes_external_backend_or_planner(self):
        async def forbid(req):
            self.fail("private info must not leave workstation")
        plugin = OmniGatewayImageBackend(
            client_factory=lambda: httpx.AsyncClient(base_url="https://example.org/",
                                                     transport=httpx.MockTransport(forbid)))
        self.reg.register(plugin, replace=True)
        save_illustration_policy(self.store, {"use_memes": False, "generate_images": True})
        self.assertEqual((await self.create())["source_kind"], "drawing")
        provider = SimpleNamespace(config={"base_url":"https://example.org/v1"})
        with self.assertRaisesRegex(ValueError, "私聊"):
            await plan_picture(SimpleNamespace(operation_llm=provider), "an original scene", character={}, private=True)

    async def test_block_disabled_canvas_revoked_access_and_executable_inputs(self):
        self.reg.set_enabled("local_canvas", False)
        with self.assertRaisesRegex(ValueError, "画布"):
            await self.create()
        def revoked():
            raise PermissionError("revoked")
        with self.assertRaises(PermissionError):
            await self.create(check=revoked)
        with self.assertRaises(ValueError):
            CreativePicture.model_validate({"prompt":"x","drawing":{"background":"#000000",
                "strokes":[{"op":"svg","color":"#ffffff","points":[[0,0],[1,1]],"url":"file:///tmp/input"}]}})

if __name__ == "__main__":
    unittest.main()
