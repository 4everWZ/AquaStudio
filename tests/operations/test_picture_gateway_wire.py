"""Real loopback HTTP and wardrobe --> original scoped art --> PNG read; no GPU or platform sends.

The local worker returns an original test painting; this checks transport/binding, not diffusion model quality.
"""
import asyncio
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from tuber_studio.core.channel_plugins import VisualChannelProfile
from tuber_studio.core.drawing import CreativeCall, CreativePicture, DrawingScope
from tuber_studio.core.plugins import PluginHub, PluginRegistry
from tuber_studio.core.store import Store
from tuber_studio.infra.media.image_backends import register_builtin_image_backends
from tuber_studio.operations.channels.attachments.images import OperationImages
from tuber_studio.persona.assets.illustration_policy import save_illustration_policy

ROOT = Path(__file__).resolve().parents[2]


class HotWorkstationWire(unittest.IsolatedAsyncioTestCase):
    async def test_real_gateway_protocol_with_wardrobe_binding_and_png_receipt(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        store = Store(Path(root.name) / "studio.db", json.loads((ROOT / "config/characters.json").read_text()))
        self.addCleanup(store.close)
        hub = PluginHub()
        reg = PluginRegistry("image_backend", store=store)
        reqs = []
        job = "a" * 32
        picture = CreativePicture.model_validate_json((ROOT / "tests/fixtures/drawing/evening-inlet.json").read_text())
        class Worker(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def send(self, code, body):
                content = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type","image/png" if isinstance(body,bytes) else "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            def do_GET(self):
                if self.path == "/v1/images/capabilities":
                    self.send(200,{"base_model":"contract-test","supported_sizes":["640x512"],"max_adapters":2,
                                   "adapters":[{"id":"test_q","compatible":True,"trigger_words":["tidal_outline"]}]})
                elif self.path == f"/v1/images/jobs/{job}":
                    self.send(200,{"state":"completed","width":640,"height":512,
                            "revision":"loopback","model":"protocol-test","adapters_used":reqs[-1]["adapters"]})
                elif self.path == f"/v1/images/jobs/{job}/result":
                    self.send(200, reg.get("local_canvas").render_drawing(picture.drawing))
                else:
                    self.send(404,{})
            def do_POST(self):
                if self.path != "/v1/images/jobs":
                    self.send(404,{})
                    return
                reqs.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send(202,{"id":job,"width":640,"height":512})
        server = ThreadingHTTPServer(("127.0.0.1",0), Worker)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addAsyncCleanup(asyncio.to_thread, server.shutdown)
        settings = SimpleNamespace(root=ROOT, runtime=Path(root.name), provider_key=lambda _: "test-key",
            data={"omni":{"base_url": f"http://127.0.0.1:{server.server_port}/v1"}})
        register_builtin_image_backends(reg,settings=settings)
        hub.register_registry("image_backend",reg)
        images = OperationImages(settings,store,plugins=hub)
        wardrobe = images._embodiment()
        outfit = wardrobe.create_outfit("whale",{"name":"协议验证","description":"Synthetic original drawing for contract verification","form_variant":"q","adapter_id":"test_q",
                                       "adapter_scale":0.78, "reference_mode":"lora_only"})
        wardrobe.update_state("whale",{"active_form":"q","active_outfit_id":outfit["outfit_id"]})
        scope = DrawingScope(account_id="operator",character_id="whale",channel="test_room",thread_id="thread-1",
                             source_id="one-explicit-request",private=True)
        profile = VisualChannelProfile(channel_id="test_room",platform="test",latency_budget="async_ok",
                                       supports_image_only=True)
        save_illustration_policy(store, {"use_memes":False, "generate_images":True})
        menu=await images.creation.available_tools(scope,profile=profile)
        self.assertIn("generate_illustration",menu)
        self.assertIn("draw_canvas",menu)
        # Image worker receives the tool brief directly. No second text planner or
        # dummy strokes are part of the agent's tool payload.
        result = await images.creation.execute_call(SimpleNamespace(),scope,"draw my original portrait",
            CreativeCall(tool="generate_illustration",prompt="Two friends meeting in a moonlit harbor"),
            profile=profile,check=lambda: None)
        art = images.creation.read(scope,result["artifact_id"],profile=profile)
        self.assertEqual(result["source_kind"], "model")
        self.assertEqual(result["creative_tool"],"generate_illustration")
        self.assertEqual(len(reqs),1)
        self.assertIn("tidal_outline",reqs[0]["prompt"])
        self.assertNotIn("reference_image_base64",reqs[0])
        self.assertEqual(reqs[0]["adapters"],[{"id":"test_q","scale":0.78}])
        self.assertEqual(art["adapters"],reqs[0]["adapters"])
        self.assertEqual((art["width"],art["height"],art["model"]), (640,512,"protocol-test"))
        self.assertEqual(art["reference_source"],"lora_only")
        save_illustration_policy(store, {"use_memes":False, "generate_images":False})
        with self.assertRaisesRegex(ValueError, "授权"):
            images.creation.read(scope,result["artifact_id"],profile=profile)


if __name__ == "__main__":
    unittest.main()
