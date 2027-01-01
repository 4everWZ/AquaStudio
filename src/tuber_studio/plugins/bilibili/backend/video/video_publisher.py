"""Creator-center video channel. Credentials stay inside the bound upload."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from .....core.channel_plugins import VisualChannelProfile
from .....core.plugins import PluginHealth, PluginMeta
from .....core.video_publisher import PublicationError, PublicationTarget, VideoSession, VideoSubmission
from .video_upload import (
    VideoSubmissionRejected,
    upload_bilibili_video_web,
    verify_bilibili_video_publication,
    video_receipt_ids,
)


def _parse_biliup_receipt(stdout: str, stderr: str) -> dict[str, Any]:
    combined = f"{stdout}\n{stderr}"
    bv, av = re.search(r"\b(BV[0-9A-Za-z]{10})\b", combined), re.search(r"\b(?:aid|av)[=: ]+([1-9][0-9]{0,19})\b", combined, re.IGNORECASE)
    return {k: v for k, v in (("bvid", bv.group(1) if bv else None), ("aid", av.group(1) if av else None)) if v}


def _scrub_secrets(text: str, credentials: dict[str, Any]) -> str:
    cleaned = str(text or "")
    for key in ("sessdata", "csrf", "bili_jct", "refresh_token"):
        if len(val := str(credentials.get(key) or "").strip()) >= 4:
            cleaned = cleaned.replace(val, "[REDACTED]")
    return cleaned[:400]


class BilibiliVideoPublisher:
    meta = PluginMeta(id="bilibili_video_publish", name="B 站视频投稿", domain="channel", capabilities=["video_publish"])

    def health(self):
        return PluginHealth(plugin_id=self.meta.id, domain="channel", enabled=True, status="ready")

    def visual_profile(self):
        return VisualChannelProfile(
            channel_id=self.meta.id, platform="bilibili", latency_budget="async_ok", max_attachments=0,
            supports_generated_illustration=False, supports_image_with_text=False, allowed_meme_scopes=[],
        )

    def publication_target(self, account, *, runner=None, probe_environment=False):
        credentials = getattr(account, "credentials", None) or {}
        valid = all(str(credentials.get(key) or "").strip() for key in ("sessdata", "csrf"))
        uid = str(credentials.get("uid") or "")
        verified = str(getattr(account, "display_account_id", lambda: "")() or "")
        reason = None
        if not callable(getattr(account, "account_id", None)):
            reason = "平台账号核验服务未就绪"
        elif not valid:
            reason = "缺少有效的 B 站登录 Cookie 凭证，无法执行投稿"
        elif uid and verified and uid != verified:
            reason = "B 站凭据内的 UID 与实际登录账号不一致"
        return PublicationTarget(
            platform="bilibili", account_id=verified or uid, reason=reason,
            environment={
                "ready": not reason, "mode": ("biliup_cli" if callable(runner) else "web_api") if valid else "missing",
                "web_credentials": valid, "cli_installed": bool(shutil.which("biliup")), "account_verified": bool(verified),
            } if probe_environment else {},
            source_prefix="https://www.bilibili.com/video/",
            catalog_url="https://www.bilibili.com/blackboard/activity-list.html",
            declaration_url="https://www.bilibili.com/opus/1208869908996161576",
        )

    def publication_id(self, receipt):
        if isinstance(receipt, dict) and receipt.get("platform", "bilibili") == "bilibili":
            if ids := video_receipt_ids(receipt):
                return str(ids.get("bvid") or ids["aid"])
        return None

    async def verify_video(self, receipt, account_id):
        return await verify_bilibili_video_publication(receipt, account_id)

    async def prepare_video(self, account, *, runner=None):
        async with account.credential_lock:
            if reason := self.publication_target(account, runner=runner).reason:
                raise PublicationError(reason)
            credentials = dict(account.credentials)
            try:
                account_id = str(await account.account_id())
            except Exception as error:
                raise PublicationError("平台账号核验失败") from error
            if credentials.get("uid") and str(credentials["uid"]) != account_id:
                raise PublicationError("B 站凭据内的 UID 与实际登录账号不一致")

        async def submit(video: VideoSubmission):
            @asynccontextmanager
            async def guard():
                async with account.credential_lock:
                    if credentials != account.credentials or account.display_account_id() != account_id:
                        raise ValueError("上传期间账号凭据已变化，请重新确认")
                    async with video.submission_guard():
                        yield

            try:
                return await self._upload_via_biliup(video, credentials, runner, guard)
            except Exception as error:
                message = _scrub_secrets(str(error) or "投稿请求未完成", credentials)
                raise PublicationError(message, rejected=isinstance(error, VideoSubmissionRejected)) from error

        return VideoSession(account_id, submit)

    @staticmethod
    async def _upload_via_biliup(plan: VideoSubmission, credentials, runner, submission_guard):
        output_path, cover_path = plan.output_path, plan.cover_path
        timeout, digest = plan.timeout, plan.digest
        if not callable(runner):
            return await upload_bilibili_video_web(
                title=plan.title, desc=plan.summary[:250], tid=plan.category_tid, tags=list(plan.tags[:10]),
                output_path=output_path, cover_path=cover_path, credentials=credentials, timeout=timeout,
                submission_guard=submission_guard, expected_output_digest=digest,
            )
        values = {name: credentials.get(key) for name, key in (("SESSDATA", "sessdata"), ("bili_jct", "csrf"),
                                                                ("DedeUserID", "uid"))}
        cookies = {"cookie_info": {"cookies": [{"name": n, "value": str(v)} for n, v in values.items() if v]}}
        with tempfile.TemporaryDirectory(prefix="biliup-cookie-") as tmp_dir:
            cookie_file = Path(tmp_dir) / "cookies.json"
            cookie_file.write_text(json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
            with suppress(OSError):
                os.chmod(cookie_file, 0o600)
            cover_args = ["--cover", str(cover_path)] if cover_path else []
            cmd = ["biliup", "--user-cookie", str(cookie_file), "upload", "--submit", "web", "--title", plan.title,
                   "--desc", plan.summary[:250], "--tid", str(plan.category_tid), "--tag", ",".join(plan.tags[:10]),
                   *cover_args, str(output_path)]
            async with submission_guard():
                code, stdout, stderr = await runner(cmd, output_path.parent, timeout)
        if code != 0:
            raise TimeoutError("biliup 未确认提交结果，等待核对原投稿")
        receipt = video_receipt_ids(_parse_biliup_receipt(_scrub_secrets(stdout, credentials), _scrub_secrets(stderr, credentials)))
        return {"platform": "bilibili", "uploader": "biliup_cli", **receipt}
