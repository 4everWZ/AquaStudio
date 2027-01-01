"""Scoped Agent workbench for the existing video domain, not another renderer."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import Field, create_model, model_validator

from ...core.models import StrictModel, content_hash
from .video_plugins.shotcraft_references import relevant_motion_references


class VideoWorkspaceArgs(StrictModel):
    action: Literal["capabilities", "inspect", "edit", "export"]
    job_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    scene_id: str | None = Field(default=None, min_length=1, max_length=80)
    expected_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    patch: dict[str, Any] | None = Field(
        default=None,
        description="现有可编辑脚本字段；指定 scene_id 时只改该镜头的字段。先 inspect 确认当前版本。",
    )
    reference_query: str = Field(
        default="",
        max_length=400,
        description="仅 capabilities 时用于查找动效构思参考，不加载外部代码或媒体。",
    )

    @model_validator(mode="after")
    def action_contract(self):
        if self.action == "capabilities":
            if self.job_id or self.scene_id or self.patch is not None or self.expected_revision:
                raise ValueError("能力查询不带任务、版本或修改")
        elif not self.job_id:
            raise ValueError("需要明确的视频任务 ID")
        if self.action in {"edit", "export"} and not self.expected_revision:
            raise ValueError("先核对当前视频任务版本")
        if self.action == "edit" and not self.patch:
            raise ValueError("未指定修改")
        if self.action != "edit" and self.patch is not None:
            raise ValueError("只有编辑动作可以携带修改")
        if self.action == "export" and self.scene_id:
            raise ValueError("只能导出当前完整工程")
        if self.action != "capabilities" and self.reference_query:
            raise ValueError("构思索引查询须使用 capabilities")
        return self


def create_video_plan_patch(plan_model):
    """The common Web and Agent edit schema, without importing the service owner."""
    names = (
        "title",
        "summary",
        "tags",
        "category_tid",
        "video_mode",
        "duration_preset",
        "fps",
        "width",
        "height",
        "include_avatar",
        "bgm_enabled",
        "audio_pack_id",
        "line_pause_seconds",
        "scene_pause_seconds",
    )
    return create_model(
        "VideoPlanPatch",
        __base__=StrictModel,
        __doc__="Editable fields on a planned VideoScriptPlan prior to publishing.",
        **{name: (plan_model.model_fields[name].rebuild_annotation() | None, None) for name in names},
        scenes=(list[dict[str, Any]] | None, None),
        sources=(list[dict[str, Any]] | None, None),
    )


def workspace_capabilities(skill, query="") -> dict:
    """Proof of registered support and readiness, not evidence of an actual trial."""
    templates = skill._video_hub().list_template_manifests()
    environment = skill.environment_status()
    motion = any(item["id"] == "MotionScene" for item in templates)
    motion = motion and (skill.studio_dir / "src/templates/MotionScene.tsx").is_file()
    render_ready = all(
        environment.get(key, {}).get("ready")
        for key in ("node", "remotion_studio", "browser", "ffmpeg", "ffprobe")
    )
    return {
        "ok": True,
        "action": "capabilities",
        "motion_graph": motion,
        "render_ready": render_ready,
        "tts_ready": bool(environment.get("omni_tts", {}).get("ready")),
        "templates": [{"id": t["id"], "name": t["name"], "description": t["description"]} for t in templates],
        "audio_packs": environment.get("audio_packs", []),
        "motion_references": relevant_motion_references(query) if motion and query else [],
        "editable_export": True,
        "native_draft_helper": (skill.studio_dir / "tools/export_jianying.py").is_file(),
        "native_editor_open_verified": False,
        "publication": "preview_review_only",
    }


def job_revision(job):
    return content_hash([job["id"], job["updated_at"], job["content_hash"], job["plan"]])


def _scoped_job(skill, job_id):
    job = skill.get_job(job_id)
    char = skill._current_character()
    if not job or (job["account_id"], job["character_id"], job["character_version"]) != (
        skill._account_id(),
        char["id"],
        int(char.get("version") or 1),
    ):
        raise ValueError("当前账号与角色没有该视频工程的权限")
    skill.verify_topic_source(job)
    return job


def _scene(job, scene_id):
    return next((s for s in job["plan"]["scenes"] if s["scene_id"] == scene_id), None)


def _job_view(skill, job, scene_id=None):
    job_id = job["id"]
    scenes = job["plan"]["scenes"]
    result = {
        "ok": True,
        "job_id": job_id,
        "status": job["status"],
        "title": job["title"],
        "revision": job_revision(job),
        "project_hash": job.get("project_hash"),
        "scenes": [
            {
                "scene_id": s["scene_id"],
                "heading": s["heading"],
                "template": s["template"],
                "layers": len(((s.get("visual_props") or {}).get("motion") or {}).get("layers", [])),
                "original": bool(s.get("original")),
            }
            for s in scenes
        ],
        "bgm_enabled": job["plan"].get("bgm_enabled"),
        "audio_pack_id": job["plan"].get("audio_pack_id"),
        "uploads": [
            {"name": u["filename"], "path": u["rel_path"], "kind": u.get("kind")}
            for u in skill.list_job_uploads(job)
        ],
        "media": {},
    }
    if scene_id:
        if (scene := _scene(job, scene_id)) is None:
            raise ValueError("当前工程没有指定镜头")
        result["scene"] = scene
    if job["status"] not in {"script_planned", "rendering", "publishing"}:
        for kind in ("timeline", "editable"):
            try:
                skill.resolve_job_media(job_id, kind)
            except (ValueError, FileNotFoundError):
                continue
            result["media"][kind] = f"/api/v1/operations/videos/{job_id}/media/{kind}"
    return result


async def run_workspace(skill, args: VideoWorkspaceArgs, patch_model) -> dict:
    if args.action == "capabilities":
        return workspace_capabilities(skill, args.reference_query)
    job = _scoped_job(skill, args.job_id)
    if args.expected_revision and args.expected_revision != job_revision(job):
        raise ValueError("视频工程已修改，请重新 inspect 再决定")
    if args.action == "inspect":
        return _job_view(skill, job, args.scene_id) | {"action": "inspect"}
    if args.action == "export":
        result = await asyncio.to_thread(skill.export_editable_project, job["id"])
        return result | {
            "action": "export",
            "status": "editable_exported",
            "title": job["title"],
            "media": {"editable": result["url"]},
        }
    if args.scene_id:
        if (scene := _scene(job, args.scene_id)) is None:
            raise ValueError("当前工程没有指定镜头")
        if "scene_id" in args.patch and args.patch["scene_id"] != args.scene_id:
            raise ValueError("不可改写原镜头 ID")
        updated = scene | args.patch
        patch = {"scenes": [updated if s["scene_id"] == args.scene_id else s for s in job["plan"]["scenes"]]}
    else:
        patch = args.patch
    model = patch_model.model_validate(patch)
    validated = model.model_dump(exclude_none=True)
    if "audio_pack_id" in model.model_fields_set:
        validated["audio_pack_id"] = model.audio_pack_id
    result = skill.update_job_plan(job["id"], validated, expected_revision=args.expected_revision)
    return _job_view(skill, result["job"], args.scene_id) | {
        "action": "edit",
        "structural_changed": result["structural_changed"],
        "affected_scenes": result["affected_scenes"],
    }
