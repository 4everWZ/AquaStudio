"""Draft-scoped original pictures. Composition, drawing/rendering and delivery are separate acts."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from io import BytesIO
from uuid import uuid4
from weakref import WeakValueDictionary

from httpx import HTTPError
from PIL import Image

from ....core.drawing import CREATIVE_TOOL_INFO, CreativeCall, CreativePicture, DrawingBackend, DrawingScope
from ....core.identity import without_model_identity
from ....core.image_plugins import AdapterRef, ImageGenerationRequest
from ....core.models import content_hash
from ....core.store import dump
from ....core.validation import local_inference_endpoint as local_picture_endpoint
from ....infra.inference.http_api import InferenceQueueBusy
from ....infra.media.creative_space import budget
from ....persona.assets.procedural_drawing import compose_picture, procedural_picture
from ....persona.assets.workstation_images import ImageBrief, image_payload, size_for_aspect_ratio


async def plan_picture(runtime, request: str, *, character: dict, context: str | None = None,
                       private: bool, check: Callable[[], None] | None = None) -> CreativePicture:
    """Only the private-capable local text engine receives private scene material; attachments never enter."""
    if type(request) is not str or not request.strip() or context is not None and type(context) is not str:
        raise ValueError("需要单一文字绘图请求")
    provider = runtime.operation_llm
    unavailable = not callable(getattr(provider, "generate_json", None))
    if unavailable or (private and not local_picture_endpoint((getattr(provider, "config", {}) or {}).get("base_url"))):
        if check:
            check()
        fallback = procedural_picture(request, reason="local_planner_unavailable")
        if fallback is not None:
            if check:
                check()
            return fallback
        raise ValueError("没有可确认的本地构图服务；未发送私聊内容，程序画布也不能可靠表达该请求")
    system = (
        "根据这次请求原创一幅真正可辨的画。prompt 只写画面构图，不抄对话或标识。"
        "drawing 是即使没有图片模型也能直接画出来的画稿。选配色、景别、角色姿态、前后遮挡和一个有意思的细节，"
        "画出主体轮廓和表情，不画文字卡片；不要臆测聊天者的真实外貌。"
        "points 的坐标是 0–1000 整数；ellipse/rect 要左上、右下；line、polygon 是点列；"
        "curve 是线、shape 是填色轮廓：起点之后每段给两个控制点和终点。按远景到近景铺色。"
        "场景可取 12–36 笔按需增加，不照搬同一构图。"
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": dump({
        "request": request[:3600], "scene_notes": (context or "")[:1200],
        "character": {k: str(character.get(k) or "")[:440] for k in ("name", "core", "style")},
    })}]
    if check:
        check()
    failure = None
    async with runtime.offline_generation("direct"):
        if check:
            check()
        with without_model_identity():
            try:
                # The budget is for the completed stroke list, not an invisible reasoning trace.
                result = await provider.generate_json(messages, CreativePicture.model_json_schema(), max_tokens=4000,
                                                      enable_thinking=False)
                picture = CreativePicture.model_validate(result)
                if picture.drawing is None:
                    raise ValueError("模型没有生成完整画稿")
            except (ValueError, InferenceQueueBusy, TimeoutError, HTTPError) as exc:
                failure = exc
    if check:
        check()
    if failure is not None:
        fallback = procedural_picture(request, reason=type(failure).__name__)
        if fallback is None:
            raise ValueError("模型构图未完成，程序画布暂不能可靠表达该请求") from failure
        return fallback
    return picture


def _allow(scope, profile, with_text, size=0):
    if profile.channel_id != scope.channel or not profile.allows_image("image/png", with_text=with_text, size=size):
        raise ValueError("当前会话或渠道不允许这项图片交付")


class PictureCreation:
    """One owner for original PNGs and their receipts; never admits anything to the shared meme catalogue."""

    def __init__(self, images, scope_type):
        self.images, self.store, self.scope_type = images, images.store, scope_type
        self.locks = WeakValueDictionary()

    def _scope(self, value):
        # Key contains no contact text. The digest includes the thread and exact source event.
        value = DrawingScope.model_validate(value)
        return self.scope_type(account_id=value.account_id, character_id=value.character_id, channel="social",
                               source_id=content_hash(value.model_dump(mode="json")))

    def _registry(self):
        hub = self.images.plugins
        return hub.get_registry("image_backend") if hub else None

    def _lock(self, key):
        return self.locks.setdefault(key, asyncio.Lock())

    def _job(self, scope):
        return self.store.one("SELECT * FROM operation_image_jobs WHERE scope=? AND request_key=?",
                              (self._scope(scope).model_dump_json(), "original_picture"))

    def _result(self, row):
        material = json.loads(row["material"] or "{}")
        return {"job_id": row["job_id"], "status": row["status"], "artifact_id": row["artifact_id"],
                "source_kind": "drawing" if str(row["endpoint"]).startswith("drawing") else "model",
                "plan_origin": material.get("plan_origin", "model"), "planning_reason": material.get("planning_reason", ""), "creative_tool": material.get("creative_tool","auto"),
                "error": row["error"]}

    def read(self, scope, artifact_id: str, *, profile, with_text: bool = False):
        scope = DrawingScope.model_validate(scope)
        item = self.images.read(self._scope(scope), artifact_id)
        _allow(scope, profile, with_text, len(item["content"]))
        row = self._job(scope)
        if not row or row["status"] != "ready" or row["artifact_id"] != artifact_id:
            raise LookupError("原稿工件不存在")
        kind = self._result(row)["source_kind"]
        plugin_id = row["endpoint"].partition(":")[2]
        registry = self._registry()
        if (not registry or not plugin_id or not registry.is_enabled(plugin_id)
                or kind == "model" and (not self.images.can_generate() or not profile.supports_generated_illustration)):
            raise ValueError("原稿的图片能力或授权已变化")
        if hashlib.sha256(item["content"]).hexdigest() != item["sha256"]:
            raise ValueError("原稿的图片字节已变化")
        origin = self._result(row)
        return item | {"source_kind": kind, "plan_origin": origin["plan_origin"],
                       "planning_reason": origin["planning_reason"]}

    def discard(self, scope, artifact_id, *, db):
        """Erase one positively bound private conversation picture within its existing clear transaction."""
        bound = self._scope(scope).model_dump_json()
        job = db.execute("SELECT job_id FROM operation_image_jobs WHERE scope=? AND artifact_id=? "
                         "AND request_key='original_picture'", (bound, artifact_id)).fetchone()
        if not job:
            return
        for table in ("operation_image_artifacts", "operation_image_gateway_receipts", "operation_image_references",
                      "operation_image_jobs"):
            db.execute("DELETE FROM " + table + " WHERE job_id=?", (job["job_id"],))

    async def create(self, scope, plan, *, profile, with_text: bool = False, check: Callable[[], None], method="auto"):
        """Explicit drawing intent only. Caller's guard revalidates account, thread, draft and revocation."""
        scope, plan = DrawingScope.model_validate(scope), CreativePicture.model_validate(plan)
        bound = self._scope(scope)
        async with self._lock(bound.source_id):
            check()
            _allow(scope, profile, with_text)
            row = self._job(scope)
            if row:
                if row["remote_id"] and row["status"] in {"running", "failed"} and self.store.one(
                    "SELECT 1 FROM operation_image_gateway_receipts WHERE job_id=? "
                    "AND state IN ('failed','canceled','cancelled')", (row["job_id"],)
                ) is None:
                    await self._resume(row)
                    row = self._job(scope)
                check()
                if row["status"] == "ready":
                    self.read(scope, row["artifact_id"], profile=profile, with_text=with_text)
                return self._result(row)
            reg = self._registry()
            if not reg:
                raise ValueError("绘图服务未装配")
            chosen = None if method in {"draw_canvas","draw_strokes"} else await self._ready_model(scope,plan,profile)
            if method=="generate_illustration" and chosen is None and plan.drawing is None:
                raise ValueError("当前未核实可用图像模型，未开始绘图")
            check()
            row = {"job_id": uuid4().hex, "scope": bound.model_dump_json(), "remote_id": None}
            raw_brief = ImageBrief(variant=plan.variant, kind=plan.kind,
                                   prompt=plan.prompt if not scope.private else "原会话原创画稿")
            endpoint = "plugin:" + chosen[0].meta.id if chosen and self.images.can_generate() else "drawing"
            # State/audit store contains no private text or input assets; a known remote receipt can be resumed.
            self.store.execute("INSERT INTO operation_image_jobs(job_id,scope,request_key,material,status,brief,"
                               "endpoint,created) VALUES(?,?,'original_picture',?,'creating',?,?,?)",
                               (row["job_id"], row["scope"], dump({"with_text": with_text, "creative_tool": method, "plan_origin": plan._planning_origin,
                                          "planning_reason": plan._planning_reason}), raw_brief.model_dump_json(),
                                endpoint, time.time()))
            try:
                if endpoint != "drawing":
                    backend, req, ref_sha, ref_source, rev = chosen
                    self.store.execute("INSERT INTO operation_image_references VALUES(?,?,?,?,?,?)",
                                       (row["job_id"], plan.variant, rev, ref_source, "", ref_sha))
                    check()
                    if self.images.can_generate() and reg.is_enabled(backend.meta.id):
                        result = await self._model(row, backend, req, ref_sha, plan.variant)
                        if result:
                            check()
                            self.read(scope, result, profile=profile, with_text=with_text)
                            return self._result(self._job(scope))
                    # A cold/busy result demonstrably did not start a job: local drawing is still the same intent.
                    self.store.execute("DELETE FROM operation_image_references WHERE job_id=?", (row["job_id"],))
                check()
                if plan.drawing is None:
                    raise ValueError("图像模型未完成，当前没有可用的程序画稿")
                if method=="generate_illustration":
                    self.store.execute("UPDATE operation_image_jobs SET material=? WHERE job_id=?",
                        (dump({"with_text":with_text,"creative_tool":method,"plan_origin":"procedural",
                               "planning_reason":"image_job_not_started"}),row["job_id"]))
                canvas = next((p for p in reg.enabled_plugins() if isinstance(p, DrawingBackend)), None)
                if not canvas:
                    raise ValueError("本地画布不可用")
                outcome = await reg.arun_isolated(canvas.meta.id, canvas.render_drawing, plan.drawing)
                if not outcome.ok:
                    raise ValueError("画布未完成，请重新构图")
                check()
                _allow(scope, profile, with_text, len(outcome.result))
                self._finish(row, outcome.result, {"model": "", "revision": canvas.meta.version},
                             plan.variant, "", canvas_id=canvas.meta.id)
            except Exception:
                self.store.execute("UPDATE operation_image_jobs SET status='failed',finished_at=?,error="
                                   "CASE WHEN status='submitting' THEN '图片提交未确认；不会重投' ELSE '本次绘图未完成' END "
                                   "WHERE job_id=? AND status NOT IN ('ready','running')", (time.time(), row["job_id"]))
                raise
            return self._result(self._job(scope))

    async def _ready_model(self, scope, plan, profile):
        reg=self._registry()
        if not reg or not (self.images.can_generate() and profile.supports_generated_illustration
                and profile.latency_budget != "instant_only"
                and (profile.latency_budget!="fast_preferred" or profile.deferred_generation_allowed)):
            return None
        for backend in reg.enabled_plugins():
            probe=getattr(backend,"ready_capabilities",None)
            if not callable(probe) or not callable(getattr(backend,"submit_job",None)):
                continue
            if scope.private and not getattr(backend,"private_workstation",False):
                continue
            outcome=await reg.arun_isolated(backend.meta.id,probe)
            if outcome.ok and outcome.result is not None:
                try:
                    chosen=self._model_request(scope,plan,profile,backend,outcome.result)
                except (OSError,LookupError,ValueError):
                    chosen=None
                if chosen:
                    return chosen
        return None

    async def available_tools(self, scope, *, profile):
        """Read-only truthful capability menu; no image or text generation."""
        reg=self._registry()
        if not reg or not (profile.allows_image("image/png",with_text=False) or
                           profile.allows_image("image/png",with_text=True)):
            return {}
        canvas=any(isinstance(p,DrawingBackend) for p in reg.enabled_plugins())
        tools={k:CREATIVE_TOOL_INFO[k] for k in ("draw_canvas","draw_strokes")} if canvas else {}
        for variant in ("q","mature"):
            plan=CreativePicture(prompt="visual capability check",variant=variant,drawing=None)
            if await self._ready_model(scope,plan,profile):
                tools["generate_illustration"]=CREATIVE_TOOL_INFO["generate_illustration"]
                break
        return tools

    def local_tools(self,profile):
        reg=self._registry()
        canvas=bool(reg and any(isinstance(p,DrawingBackend) for p in reg.enabled_plugins()))
        return {k:CREATIVE_TOOL_INFO[k] for k in ("draw_canvas","draw_strokes")} if canvas and (
            profile.allows_image("image/png",with_text=False) or profile.allows_image("image/png",with_text=True)) else {}

    async def execute_call(self,runtime,scope,request,call,*,profile,with_text=False,context=None,check):
        check()
        _allow(scope,profile,with_text)
        if call is None:
            # Old explicit slash/legacy messages can use the local simple parser,
            # without a second model call. Unsupported requests need a real tool choice.
            plan=procedural_picture(request,reason="explicit_local_canvas")
            if plan is None:
                raise ValueError("当前请求需选择可用的图像模型或自由笔画工具；不能可靠程序绘制")
            return await self.create(scope,plan,profile=profile,with_text=with_text,check=check,method="draw_canvas")
        call=CreativeCall.model_validate(call)
        if call.tool in ("draw_canvas","draw_strokes") and call.tool not in self.local_tools(profile):
            raise ValueError("本地画布当前未授权或不可用")
        if call.tool=="draw_canvas":
            plan=compose_picture(call.composition,request=request)
            plan.variant,plan.kind=call.variant,call.kind
        elif call.tool=="generate_illustration":
            fallback=compose_picture(call.composition,request=request,reason="image_job_not_started") if call.composition else None
            plan=CreativePicture(prompt=call.prompt,variant=call.variant,kind=call.kind,
                                 drawing=fallback.drawing if fallback else None)
            # The actual model result remains source_kind=model; only a real canvas fallback has procedural provenance.
            if fallback:
                plan._planning_reason="image_job_not_started"
        else:
            plan=await plan_picture(runtime,request,character=runtime.character,context=context,private=scope.private,check=check)
        check()
        return await self.create(scope,plan,profile=profile,with_text=with_text,check=check,method=call.tool)

    def _model_request(self, scope, plan, profile, backend, caps):
        embodiment = self.images._embodiment()
        if not embodiment:
            return None
        v = embodiment.resolve_visual_binding(scope.character_id, form=plan.variant, available_adapters=caps.adapters)
        refs = v["adapters"][:caps.max_adapters]
        ref = None
        if v["include_reference"] and v["reference_sha256"]:
            ref = embodiment.resolve_outfit_reference(scope.character_id, outfit_id=v["outfit_id"],
                        form=plan.variant, sha256=v["reference_sha256"])
        if not refs and not ref:
            return None
        ratio = "1:1" if plan.kind == "reaction" else profile.default_aspect_ratio
        width, height = size_for_aspect_ratio(ratio, caps.supported_sizes)
        payload = image_payload(ImageBrief(kind=plan.kind, variant=plan.variant, prompt=plan.prompt),
                      ref.data if ref else None, character_id=scope.character_id, width=width, height=height,
                      outfit_guidance=v["visual_guidance"], adapters=refs, trigger_words=v["trigger_words"])
        extra = {"ready_only": True}
        if "reference_image_base64" in payload:
            extra["reference_image_base64"] = payload["reference_image_base64"]
        req = ImageGenerationRequest(prompt=payload["prompt"], size=f"{width}x{height}", aspect_ratio=ratio,
                                     adapters=[AdapterRef.model_validate(a) for a in refs], extra=extra)
        return backend, req, ref.sha256 if ref else "", ref.source if ref else "lora_only", (
            self.store.character(scope.character_id)["version"])

    async def _model(self, row, backend, req, ref_sha, variant):
        from ....core.drawing import NoDrawingJob
        reg = self._registry()
        skip = False
        async def render():
            nonlocal skip
            try:
                return await self.images._run_plugin_backend_job(row["job_id"], row, backend, req)
            except NoDrawingJob:
                skip = True
                return None
            except Exception:
                # A provider's HTTP or exception text must not disclose prompts into shared plugin health.
                raise RuntimeError("生成工件暂时不可用") from None
        result = await reg.arun_isolated(backend.meta.id, render, timeout_seconds=None)
        if skip and not row["remote_id"]:
            return None
        if not result.ok or result.result is None:
            raise ValueError("生成工件暂时不可用；已有回执按原任务核对")
        png, meta = result.result
        return self._finish(row, png, meta, variant, ref_sha)

    def _finish(self, row, png, meta, variant, ref_sha, *, canvas_id=None):
        if not isinstance(png, bytes) or not 0 < len(png) <= 8 * 1024 * 1024:
            raise ValueError("无有效 PNG")
        with Image.open(BytesIO(png), formats=("PNG",)) as im:
            width, height = im.size
            if im.n_frames != 1 or max(width,height) > 2048:
                raise ValueError("工件尺寸或格式无效")
            im.load()
        aid = uuid4().hex
        with budget(self.images, len(png), purpose="会话原创图片"), self.store.db as db:
            db.execute("INSERT INTO operation_image_artifacts(artifact_id,scope,job_id,sha256,content,model,"
                       "revision,variant,reference_sha256,width,height,adapters_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (aid, row["scope"], row["job_id"], hashlib.sha256(png).hexdigest(), png, meta["model"],
                        meta["revision"], variant, ref_sha, width, height, dump(meta.get("adapters_used", []))))
            db.execute("UPDATE operation_image_jobs SET status='ready',artifact_id=?,finished_at=?,"
                       "endpoint=COALESCE(?,endpoint) WHERE job_id=?",
                       (aid, time.time(), "drawing:" + canvas_id if canvas_id else None, row["job_id"]))
        return aid

    async def recover(self, row):
        """After restart, poll a known job only; never submit or assume delivery."""
        lock_key = json.loads(row["scope"])["source_id"]
        async with self._lock(lock_key):
            current = self.store.one("SELECT * FROM operation_image_jobs WHERE job_id=?", (row["job_id"],))
            if current["status"] == "running" and current["remote_id"]:
                await self._resume(current)

    async def _resume(self, row):
        reg = self._registry()
        plugin_id = str(row["endpoint"]).removeprefix("plugin:")
        if not reg or not reg.is_enabled(plugin_id):
            raise ValueError("原工件的后端未启用，不能核对原回执")
        backend = reg.get(plugin_id)
        b = ImageBrief.model_validate_json(row["brief"])
        ref = self.store.one("SELECT sha256 FROM operation_image_references WHERE job_id=? AND variant=?",
                             (row["job_id"], b.variant))
        await self._model(row, backend, ImageGenerationRequest(prompt=b.prompt), ref["sha256"] if ref else "", b.variant)
