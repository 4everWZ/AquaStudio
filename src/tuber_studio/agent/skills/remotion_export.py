"""Portable, owner-scoped editable project export from the exact generated frame timeline."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

from ...core.models import content_hash
from ...core.validation import linked
from ...infra.media.creative_space.service import budget
from .remotion_assets import resolve_controlled_job_dir
from .remotion_inputs import _media_references, inspect_render_inputs


def checked_timeline(skill, job):
    skill.require_project_available(job)
    skill.verify_project_sources(job)
    if job["status"] in {"script_planned", "rendering", "publishing"}:
        raise ValueError("工程已修改或仍在处理，请先生成当前版本")
    project = resolve_controlled_job_dir(skill.renders_root, job)
    manifest = job["manifest"] or {}
    props_path, timeline_path = project / "props.json", project / "timeline.json"
    for path in (props_path, timeline_path):
        if linked(path) or not path.is_file():
            raise ValueError("缺少当前版可编辑时间轴，请重新生成工程")
    props = json.loads(props_path.read_text(encoding="utf-8"))
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    if not manifest.get("timeline_digest") or content_hash(timeline) != manifest["timeline_digest"]:
        raise ValueError("时间轴已变化，请重新生成工程")
    checks = inspect_render_inputs(project, manifest, props)
    if checks["issues"]:
        raise ValueError("工程不能导出：" + "；".join(checks["issues"]))
    return project, props, timeline


def export_editable(skill, job_id: str) -> dict:
    job = skill.get_job(job_id)
    if not job:
        raise ValueError("找不到指定视频任务")
    project, props, timeline = checked_timeline(skill, job)
    files = {
        "props.json",
        "timeline.json",
        "subtitles.srt",
        "subtitles.vtt",
        "avatar_cues.json",
        "package.json",
        "package-lock.json",
        "remotion.config.ts",
        "tsconfig.json",
    }
    for rel in _media_references(props):
        if rel:
            files.add(f"public/{rel}")
    for folder in ("src", "tools"):
        if (project / folder).is_dir():
            for f in (project / folder).rglob("*"):
                if linked(f):
                    raise ValueError("工程导出不得跟随链接")
                if f.is_file() and f.suffix in {".ts", ".tsx", ".json", ".py", ".md"}:
                    files.add(str(f.relative_to(project)).replace("\\", "/"))
    actual = []
    for rel in sorted(files):
        f = project / rel
        if not f.resolve().is_relative_to(project.resolve()) or linked(f) or not f.is_file():
            raise ValueError("工程导出缺少或越界：" + Path(rel).name)
        actual.append((rel, f))
    for path in (project / "src/index.ts", project / "src/AquaVideo.tsx"):
        if not path.is_file():
            raise ValueError("缺少完整可编辑Remotion源码")
    dest = project / f"editable-{job['project_hash']}.zip"
    if linked(dest):
        raise ValueError("工件路径不可重定向")
    # Binding to the current generated version, with a fresh permission check before publication of the archive.
    temp = dest.with_suffix(".part")
    if linked(temp):
        raise ValueError("工件暂存不可重定向")
    with budget(
        skill.runtime, sum(f.stat().st_size for _, f in actual) + 1024**2, purpose="video:editable_export"
    ):
        try:
            with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                for name, path in actual:
                    archive.write(path, name)
                archive.writestr(
                    "export.json",
                    json.dumps(
                        {
                            "project_hash": job["project_hash"],
                            "timeline_digest": content_hash(timeline),
                            "fps": props["fps"],
                            "width": props["width"],
                            "height": props["height"],
                            "total_frames": props["totalFrames"],
                            "source_scope": "existing_public_video_project",
                        },
                        ensure_ascii=False,
                    ),
                )
            fresh = skill.get_job(job_id)
            if not fresh or fresh.get("project_hash") != job["project_hash"]:
                raise ValueError("导出期间工程版本变化，请重试")
            checked_timeline(skill, fresh)
            os.replace(temp, dest)
        finally:
            if temp.is_file():
                temp.unlink()
    return {
        "ok": True,
        "job_id": job_id,
        "project_hash": job["project_hash"],
        "size_bytes": dest.stat().st_size,
        "url": f"/api/v1/operations/videos/{job_id}/media/editable",
    }
