"""Authorized one-submit channel publication for verified Remotion outputs."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from ...core.models import StrictModel
from ...core.store import dump
from ...core.video_publisher import (
    PublicationError,
    PublicationTarget,
    VideoPublisher,
    VideoSession,
    VideoSubmission,
)
from ...operations import facade as operations
from .remotion_packaging import SUMMARY_LIMIT
from .remotion_review import REVIEWABLE_STATUSES, VideoReviewMixin, cut_version


class StageOrPublishVideoArgs(StrictModel):
    job_id: str = Field(min_length=1, max_length=80, description="已通过成片质检的视频任务 ID。")
    publish_mode: Literal["preview_review", "auto_publish"] | None = None
    approved: bool = False
    expected_content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class StageVideoToolArgs(StrictModel):
    job_id: str = Field(min_length=1, max_length=80, description="已通过成片质检的视频任务 ID。")


UNAVAILABLE = "视频投稿渠道未启用或不可用，请检查插件设置"


@dataclass(frozen=True)
class PublisherBinding:
    plugin_id: str
    publisher: VideoPublisher
    generation: int
    target: PublicationTarget


class VideoPublicationMixin(VideoReviewMixin):
    def _channels(self):
        hub = getattr(self.runtime, "plugins", None)
        return hub.get_registry("channel") if hub else None

    def _publisher(self, *, probe_environment=False):
        registry = self._channels()
        if registry is None:
            return None
        # A job has a single destination. Never guess or fail over on a write.
        ids = [m.id for m in registry.list_meta() if "video_publish" in m.capabilities and registry.is_enabled(m.id)]
        if len(ids) != 1:
            return None
        plugin_id, = ids

        def bind():
            plugin = registry.get(plugin_id)
            if not isinstance(plugin, VideoPublisher):
                raise TypeError("投稿渠道协议不完整")
            target = plugin.publication_target(
                getattr(self.runtime, "account", None), runner=self.biliup_runner, probe_environment=probe_environment,
            )
            return PublisherBinding(plugin_id, plugin, registry.generation(plugin_id), PublicationTarget.model_validate(target))

        return registry.run_isolated(plugin_id, bind, timeout_seconds=None, mark_success=False).result

    @staticmethod
    def _validate_receipt(binding, receipt):
        if not isinstance(receipt, dict) or receipt.get("platform", binding.target.platform) != binding.target.platform:
            return None
        identifier = binding.publisher.publication_id(receipt)
        return identifier.strip() if isinstance(identifier, str) and identifier.strip() else None

    def _receipt_id(self, receipt):
        if receipt and (binding := self._publisher()):
            return self._channels().run_isolated(
                binding.plugin_id, self._validate_receipt, binding, receipt, timeout_seconds=None, mark_success=False,
            ).result
        return None


    def _publication_host(self):
        return self._browsing_service() or getattr(self.runtime, "operations", None)

    def _auto_publish_gate_check(self, *, scheduled=False):
        policy = self.policy()
        if policy.publish_mode != "auto_publish" or not policy.auto_publish_enabled:
            return "当前策略未开启自动投稿，保持人工预览审核队列"
        if (browsing := self._browsing_service()) is not None:
            snap = operations.heartbeat_pulse_snapshot(browsing, store=self.store)
            blocked_states = {"emergency", "blocked", "stopping"} if scheduled else {
                "off", "paused", "emergency", "blocked", "stopping",
            }
            if snap.get("control_state") in blocked_states:
                return f"运营控制面状态为 {snap['control_state']}，暂不自动投稿"
            if (snap.get("discovery") or {}).get("read_cooldown_until"):
                return "当前账号处于平台风控冷却期，已转回人工预览审核"
        return None

    def _publication_result(self, job, action, **extra):
        status = job["status"]
        return {"ok": status in {"published", "ready_for_review"}, "job_id": job["id"], "action": action,
                "status": status, "intent": job.get("intent"), "receipt": job.get("receipt"),
                "write_token": job.get("write_token"), "platform_state": job.get("platform_state"),
                "public_url": job.get("public_url"), "error": job.get("error"),
                "publication_id": self.publication_id(job)} | extra

    def publication_id(self, job):
        if job.get("status") == "published":
            return self._receipt_id(job.get("receipt"))
        return None

    def _account_reason(self, job, character, *, automatic, scheduled):
        binding = self._publisher()
        if not binding:
            return UNAVAILABLE
        if binding.target.reason:
            return binding.target.reason
        known = binding.target.account_id
        if (known and job.get("account_id") and known != job["account_id"]) or (scheduled and not job["account_id"]):
            return "当前登录账号与视频任务绑定账号不一致"
        if job["character_id"] != character["id"] or job["character_version"] != character["version"]:
            return "当前角色与视频任务绑定版本不一致"
        try:
            operations.assert_video_write_allowed(
                self._publication_host(), account_id=known or job["account_id"], character=character,
                automatic=automatic, scheduled=scheduled,
            )
        except ValueError as error:
            return str(error)
        return None

    def _related_attempt(self, job):
        binding = self._publisher()
        if not binding:
            return job.get("intent", ""), None
        intent = operations.canonical_intent(binding.target.platform, "video_publish", job["content_hash"], job["character_id"])
        if not job.get("account_id"):
            return intent, None
        return intent, operations.find_write_attempt_by_intent(
            self._publication_host(), account_id=job["account_id"], character_id=job["character_id"], intent=intent,
        )

    def publication_gate(self, job, *, scheduled=False, require_review=True, submitting=False):
        """Evaluate both grants without writing, network access, or treating a review as a send."""
        review = self.review_state(job, check_sources=False)
        qc = job.get("qc_report") or {}
        character = self._current_character()
        published = self.publication_id(job)
        readback = bool(job["status"] in {"publishing", "publish_uncertain", "published"} or job.get("receipt"))
        reason = None
        attempt = None
        if not readback and job.get("account_id") and job["status"] in REVIEWABLE_STATUSES and qc.get("passed"):
            _, attempt = self._related_attempt(job)
            readback = bool(attempt and attempt["resolved_status"] in {"published", "sending", "uncertain"})
        if readback:
            reason = "同一成片已有平台回执，只可回查" if published else "投稿结果待核对，只可回查"
        elif job["id"] in self.active_job_ids or not submitting and job["id"] in self.active_publication_ids:
            reason = "该视频任务正在渲染或投稿"
        elif not qc.get("passed") or job["status"] not in REVIEWABLE_STATUSES:
            reason = "成片尚未通过 FFmpeg/FFprobe 质检，不能投稿"
        elif len(str((job.get("plan") or {}).get("summary") or "").strip()) > SUMMARY_LIMIT:
            reason = f"简介超过工坊投稿适配器的 {SUMMARY_LIMIT} 字，请先精简并复核，避免来源或署名被截断"
        elif qc.get("dry_run"):
            reason = "干跑只预检工程，真实渲染后才能投稿"
        elif review["status"] in {"returned", "stale"}:
            reason = "成片已退回，请重新审核" if review["status"] == "returned" else "审核版本已失效，请重新审核"
        else:
            try:
                self.verify_project_sources(job)
                self.cut_files(job)
            except ValueError as error:
                reason = str(error)
        if not reason and attempt and attempt["resolved_status"] == "rejected" and job.get("write_token") != attempt["token"]:
            reason = "相同成片的拒稿记录属于其他任务，请回原任务核对或重新制作"
        manual = reason or ("请先复看并通过叙事、画面和声音审核" if require_review and not review["deliverable"] else None)
        manual = manual or self._account_reason(job, character, automatic=False, scheduled=False)
        auto = reason or self._auto_publish_gate_check(scheduled=scheduled)
        if not auto and attempt:
            auto = "上次投稿未成功，请人工核对后再试"
        if not auto:
            try:
                self.verify_original_media(job["plan"], automatic=True)
            except ValueError as error:
                auto = str(error)
        auto = auto or self._account_reason(job, character, automatic=True, scheduled=scheduled)
        return {
            "can_publish": not manual, "reason": manual, "can_auto_publish": not auto, "auto_reason": auto,
            "readback_only": readback, "version": review["version"], "publication_id": published,
        }

    def _refresh_video_ledger(self, job):
        if job["status"] not in {"publishing", "publish_uncertain"} or not job.get("write_token"):
            return job
        attempt = operations.find_write_attempt_by_intent(
            self._publication_host(), account_id=job["account_id"],
            character_id=job["character_id"], intent=job["intent"],
        ) or {}
        if attempt.get("token") != job["write_token"]:
            return job
        status = attempt.get("resolved_status")
        receipt = attempt.get("receipt")
        if status == "published" and not self._publisher():
            return job
        if status == "published" and self._receipt_id(receipt):
            self._update_job(job["id"], status="published", receipt_json=dump(receipt), platform_state="submitted", error=None)
        elif status in {"published", "uncertain"} and job["status"] == "publishing":
            self._update_job(job["id"], status="publish_uncertain", platform_state="unconfirmed",
                             error="重启前的投稿尚未取得有效平台回执")
        elif status in {"rejected", "cancelled"}:
            self._update_job(job["id"], status="publish_failed", platform_state=None, error=attempt.get("error"))
        return self.get_job(job["id"])

    async def refresh_video_publication(self, job_id: str):
        """Recover the stored receipt and refresh its public visibility without submitting."""
        job = self.get_job(job_id)
        if job is None:
            raise ValueError("找不到指定视频任务")
        binding = self._publisher()
        if binding is None:
            return self._publication_result(job, "readback", ok=False, reason=UNAVAILABLE)
        # A second job can have the exact same encode. Its only UI action is readback,
        # so it must be able to recover the original token without calling submit.
        if job["status"] in REVIEWABLE_STATUSES and self.publication_gate(job)["readback_only"] and not job.get("receipt"):
            intent, related = self._related_attempt(job)
            if related and related["resolved_status"] in {"published", "sending", "uncertain"}:
                self.verify_cut_files(job, *self.cut_files(job))
                self._update_job(job_id, status="publish_uncertain", intent=intent, write_token=related["token"],
                                 platform_state="unconfirmed", error="同一成片已有投稿记录，请回查原回执")
                job = self.get_job(job_id)
        job = self._refresh_video_ledger(job)
        if job["status"] != "published" or not self._receipt_id(job.get("receipt")):
            return self._publication_result(job, "readback", reason=(
                "提交结果待核对，尚无有效稿件编号" if job["status"] in {"publishing", "publish_uncertain"} else None
            ))
        if not job.get("account_id"):
            return self._publication_result(job, "readback", reason="旧回执缺少归属账号")

        async def verify():
            result = await binding.publisher.verify_video(job["receipt"], job["account_id"])
            if not isinstance(result, dict) or result.get("state") not in {
                "unconfirmed", "check_failed", "mismatch", "public_visible",
            }:
                raise ValueError("投稿回查未返回有效状态")
            if result.get("url") is not None and not isinstance(result["url"], str):
                raise ValueError("投稿回查地址无效")
            return result

        checked = await self._channels().arun_isolated(binding.plugin_id, verify)
        if not checked.ok:
            return self._publication_result(job, "readback", ok=False, reason="投稿渠道回查失败")
        found = checked.result
        self._update_job(job_id, platform_state=found["state"], platform_checked_at=time.time(),
                         public_url=found.get("url"))
        if evolution := getattr(self.runtime,"video_evolution",None):
            evolution.on_readback(job,found)
        return self._publication_result(self.get_job(job_id), "readback", reason=found.get("reason"))

    async def stage_or_publish_bilibili_video(
        self, arguments, *, scheduled_guard: Callable[[], None] | None = None, require_review: bool = False,
    ):
        """Stage a render or submit it through the verified shared write ledger."""
        args = arguments if isinstance(arguments, StageOrPublishVideoArgs) else StageOrPublishVideoArgs.model_validate(arguments)
        job = self.get_job(args.job_id)
        if job is None or not job.get("plan"):
            raise ValueError("找不到指定视频任务")
        if ((args.expected_content_hash and job.get("content_hash") != args.expected_content_hash)
                or (args.expected_version and cut_version(job) != args.expected_version)):
            raise ValueError("当前成片与已确认版本不同，请重新查看成片")
        job = self._refresh_video_ledger(job)
        if job["status"] == "published" and self._receipt_id(job.get("receipt")):
            return self._publication_result(job, "already_published")
        if job["status"] in {"publishing", "publish_uncertain"} or job.get("receipt"):
            return self._publication_result(job, "blocked_uncertain")
        if job["id"] in self.active_job_ids or job["id"] in self.active_publication_ids:
            raise ValueError("该视频任务正在渲染或投稿")
        character = self._current_character()
        plan = self.verify_project_sources(job)
        qc = job.get("qc_report") or {}
        if not qc.get("passed") or job["status"] not in REVIEWABLE_STATUSES:
            raise ValueError("成片尚未通过 FFmpeg/FFprobe 质检，不能投稿")
        policy = self.policy()
        mode = args.publish_mode or policy.publish_mode
        if mode == "preview_review" and not args.approved and scheduled_guard is None:
            preview_intent, _ = self._related_attempt(job)
            self._update_job(job["id"], status="ready_for_review", publish_mode="preview_review", intent=preview_intent)
            return self._publication_result(self.get_job(job["id"]), "staged_for_review", title=plan.title,
                                            output_path=job["output_path"])
        if require_review and (not args.expected_content_hash or not args.expected_version):
            raise ValueError("投稿需要确认当前成片和审核版本")
        automatic = not args.approved or scheduled_guard is not None
        gate = self.publication_gate(job, scheduled=scheduled_guard is not None, require_review=require_review)
        reason = gate["auto_reason" if automatic else "reason"]
        if reason and not gate["readback_only"]:
            if not automatic:
                raise ValueError(reason)
            self._update_job(job["id"], status="ready_for_review", error=reason)
            return self._publication_result(self.get_job(job["id"]), "gated_to_review", ok=False, reason=reason)
        self.active_publication_ids.add(job["id"])
        try:
            return await self._publish_video_job(job, plan, character, automatic=automatic,
                                                 scheduled_guard=scheduled_guard, timeout=policy.upload_timeout_seconds,
                                                 require_review=require_review, readback_only=gate["readback_only"])
        finally:
            self.active_publication_ids.discard(job["id"])

    async def _publish_video_job(self, job, plan, character, *, automatic, scheduled_guard, timeout,
                                 require_review, readback_only):
        host = self._publication_host()
        control = operations.control_policy(host) or {}
        epoch = control.get("epoch") if automatic and scheduled_guard is None else None
        binding = self._publisher()
        if binding is None:
            raise ValueError(UNAVAILABLE)
        registry = self._channels()

        async def prepare():
            session = await binding.publisher.prepare_video(self.runtime.account, runner=self.biliup_runner)
            if not isinstance(session, VideoSession) or not session.account_id or not callable(session.submit):
                raise ValueError("投稿账号会话无效")
            return session

        prepared = await registry.arun_isolated(binding.plugin_id, prepare, mark_success=False)
        if not prepared.ok:
            raise ValueError("平台账号核验失败，请检查当前登录账号")
        session = prepared.result
        account_id = session.account_id
        if (job["account_id"] and job["account_id"] != account_id) or (scheduled_guard and not job["account_id"]):
            raise ValueError("当前登录账号与视频任务绑定账号不一致")
        if str(job["character_id"]) != character["id"] or job["character_version"] != character["version"]:
            raise ValueError("当前角色与视频任务绑定版本不一致")

        if scheduled_guard is not None:
            scheduled_guard()
        output_file, cover_file = self.cut_files(job)
        await asyncio.to_thread(self.verify_cut_files, job, output_file, cover_file)
        digest = job["content_hash"]
        intent = operations.canonical_intent(binding.target.platform, "video_publish", digest, character["id"])
        version = cut_version(job)
        write_binding = {"job_id": job["id"], "title": plan.title, "content_hash": digest}
        existing = operations.find_write_attempt_by_intent(host, account_id=account_id, character_id=character["id"], intent=intent)
        retry_token = None
        if existing:
            status, token, receipt = existing.get("resolved_status"), existing.get("token"), existing.get("receipt")
            if status == "published" and self._receipt_id(receipt):
                self._update_job(job["id"], account_id=account_id, status="published", intent=intent, write_token=token,
                                 receipt_json=dump(receipt), platform_state="submitted", error=None)
                return self._publication_result(self.get_job(job["id"]), "already_published")
            if status in {"published", "sending", "uncertain"}:
                target_status = "publishing" if status == "sending" else "publish_uncertain"
                self._update_job(job["id"], status=target_status, account_id=account_id, intent=intent, write_token=token,
                                 platform_state="unconfirmed", error="同一成片已有在途或待核对投稿")
                return self._publication_result(self.get_job(job["id"]), "blocked_uncertain")
            if status == "rejected" and not automatic and token == job.get("write_token"):
                retry_token = token
            else:
                return self._publication_result(job, "previous_attempt_failed", ok=False, error=existing.get("error"))

        if readback_only:
            raise ValueError("原投稿记录已变化，请重新核对")
        # Credentials, file verification and a queued uploader may yield to withdrawals.
        self.verify_project_sources(job)
        if automatic:
            self.verify_original_media(job["plan"], automatic=True)
        token = None

        @asynccontextmanager
        async def submission_guard():
            nonlocal token
            await asyncio.to_thread(self.verify_cut_files, job, output_file, cover_file)
            current_binding = self._publisher()
            if (token is not None or current_binding is None or current_binding.publisher is not binding.publisher
                    or current_binding.generation != binding.generation
                    or current_binding.target.platform != binding.target.platform):
                raise PublicationError("投稿渠道已变化，请重新确认")
            fresh = self.get_job(job["id"])
            if not fresh or fresh["updated_at"] != job["updated_at"] or cut_version(fresh) != version:
                raise ValueError("成片或审核状态已变化，请重新核对")
            current = self.publication_gate(fresh, scheduled=scheduled_guard is not None,
                                            require_review=require_review, submitting=True)
            if reason := current["auto_reason" if automatic else "reason"]:
                raise ValueError(reason)

            def admit(write_token):
                if automatic and (reason := self._auto_publish_gate_check(scheduled=scheduled_guard is not None)):
                    raise ValueError(reason)
                result = self.store.db.execute(
                    "UPDATE remotion_video_jobs SET status='publishing',account_id=?,intent=?,write_token=?,publish_mode=?,"
                    "platform_state=NULL,error=NULL,updated_at=? WHERE id=? AND status=? AND content_hash=? AND updated_at=?",
                    (account_id, intent, write_token, "auto_publish" if automatic else "preview_review",
                     time.time(), job["id"], job["status"], digest, job["updated_at"]),
                )
                if result.rowcount != 1:
                    raise ValueError("成片或审核状态已变化，请重新核对")

            token = operations.reserve_write_attempt(
                host, account_id=account_id, character=character, intent=intent, channel="video_publish", automatic=automatic,
                epoch=epoch, binding=write_binding, content_hash=digest, retry_rejected_token=retry_token,
                admission_hook=admit, scheduled_guard=scheduled_guard,
            )
            yield

        submission = VideoSubmission(
            title=plan.title, summary=plan.summary, category_tid=plan.category_tid, tags=tuple(plan.tags),
            output_path=output_file, cover_path=cover_file, digest=digest, timeout=timeout,
            submission_guard=submission_guard,
        )
        failure = None

        async def submit():
            nonlocal failure
            try:
                receipt = await session.submit(submission)
                if token is None or not self._validate_receipt(binding, receipt):
                    raise PublicationError("平台尚未返回可确认的投稿回执")
                dump(receipt)  # Reject non-serializable adapter data before settlement.
                return receipt
            except PublicationError as error:
                failure = error
                raise
            except Exception as error:
                raise PublicationError("投稿渠道请求失败") from error

        try:
            outcome = await registry.arun_isolated(binding.plugin_id, submit, timeout_seconds=timeout)
        except asyncio.CancelledError:
            if token:
                operations.finish_write_attempt(host, token, "uncertain", error="投稿期间取消，等待核对")
                self._update_job(job["id"], status="publish_uncertain", platform_state="unconfirmed", error="投稿期间取消，等待核对")
            raise
        if not outcome.ok:
            message = str(failure or "投稿请求未完成")
            if token is None:
                status, action, state = "publish_failed", "prepare_failed", None
            elif failure and failure.rejected:
                operations.finish_write_attempt(host, token, "rejected", error=message)
                status, action, state = "publish_failed", "rejected", None
            else:
                operations.finish_write_attempt(host, token, "uncertain", error=message)
                status, action, state = "publish_uncertain", "uncertain", "unconfirmed"
            self.store.execute("UPDATE remotion_video_jobs SET status=?,platform_state=?,error=?,updated_at=? "
                               "WHERE id=? AND ((? IS NULL AND updated_at=?) OR write_token=?)",
                               (status, state, message, time.time(), job["id"], token, job["updated_at"], token))
            return self._publication_result(self.get_job(job["id"]), action, ok=False, error=message)
        receipt = outcome.result
        operations.finish_write_attempt(host, token, "published", receipt=receipt)
        self._update_job(job["id"], status="published", receipt_json=dump(receipt), platform_state="submitted", error=None)
        return self._publication_result(self.get_job(job["id"]), "published")
