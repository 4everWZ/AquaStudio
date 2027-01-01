"""Real planner schema, frame assembly, sound analysis, and owner-scoped project artifact tests."""

import json
import math
import struct
import wave
import zipfile
from pathlib import Path

import pytest

from tuber_studio.agent.skills.remotion_motion import beat_grid, detect_transients, near_beat
from tuber_studio.agent.skills.remotion_planner import normalize_cinematic_scene_defaults
from tuber_studio.agent.skills.remotion_video import RemotionVideoSkill
from tuber_studio.core.video_motion import MotionScene


def graph(seconds=1.8):
    return {
        "duration_seconds": seconds,
        "background": "#172635",
        "layers": [
            {"id": "root", "kind": "group", "width": 1, "height": 1},
            {
                "id": "title",
                "kind": "text",
                "parent": "root",
                "text": "A real motion graph",
                "x": 0.1,
                "y": 0.18,
                "width": 0.8,
                "height": 0.25,
                "keyframes": [
                    {"at": 0, "pose": {"opacity": 0, "y": 0.1}},
                    {"at": 0.4, "pose": {"opacity": 1}},
                ],
            },
            {
                "id": "chart",
                "kind": "chart",
                "x": 0.1,
                "y": 0.48,
                "width": 0.8,
                "height": 0.4,
                "data": [{"label": "A", "value": 0}, {"label": "B", "value": -2}, {"label": "C", "value": 6}],
            },
        ],
    }


def scene(id="first", seconds=1.8):
    return {
        "scene_id": id,
        "template": "MotionScene",
        "heading": "actual graph",
        "lines": [],
        "avatar_layout": "hidden",
        "transition": "cut",
        "visual_props": {"motion": graph(seconds)},
    }


def plan(scenes):
    return {
        "title": "Motion proof",
        "summary": "Original engineering motion exercise",
        "tags": ["test"],
        "sources": [{"source_id": "topic", "kind": "operator_topic"}],
        "include_avatar": False,
        "bgm_enabled": False,
        "width": 1280,
        "height": 720,
        "scenes": scenes,
    }


def test_graph_rejects_bad_sources_and_cycles():
    g = graph()
    with pytest.raises(ValueError, match="成环"):
        MotionScene.model_validate(
            g
            | {
                "layers": [
                    {"id": "a", "kind": "group", "parent": "b"},
                    {"id": "b", "kind": "group", "parent": "a"},
                ]
            }
        )
    with pytest.raises(ValueError):
        MotionScene.model_validate(
            g | {"layers": [{"id": "a", "kind": "image", "asset": "https://example.com/file.png"}]}
        )
    with pytest.raises(ValueError, match="递增"):
        MotionScene.model_validate(
            g
            | {
                "layers": [
                    {
                        "id": "a",
                        "kind": "rect",
                        "keyframes": [{"at": 0.7, "pose": {}}, {"at": 0.1, "pose": {}}],
                    }
                ]
            }
        )
    assert "A real motion graph" in MotionScene.model_validate(g).public_texts()
    normalized = normalize_cinematic_scene_defaults(plan([scene(str(i)) for i in range(6)]))
    assert [s["template"] for s in normalized["scenes"]] == ["MotionScene"] * 6


async def test_motion_no_model_real_project_reopen_and_change(runtime, tmp_path):
    skill = RemotionVideoSkill(
        runtime,
        runtime.store,
        renders_root=tmp_path / "renders",
        studio_dir=Path(__file__).resolve().parents[2] / "remotion-studio",
    )
    result = await skill.generate_remotion_project({"plan": plan([scene(), scene("second", 2.1)])})
    job = skill.get_job(result["job_id"])
    directory = skill.renders_root / job["id"]
    props = json.loads((directory / "props.json").read_text())
    timeline = json.loads((directory / "timeline.json").read_text())
    assert props["totalFrames"] == 117 and timeline["total_frames"] == 117
    assert [(x["from"], x["duration"]) for x in timeline["tracks"]["shots"]] == [(0, 54), (54, 63)]
    assert len(timeline["tracks"]["motion_layers"]) == 6
    assert job["manifest"]["intentional_silence"] and not job["manifest"]["cues"]
    with wave.open(str(directory / "public/narration.wav"), "rb") as audio:
        assert audio.getnframes() == 117 * 1600
    archive = skill.export_editable_project(job["id"])
    path, _ = skill.resolve_job_media(job["id"], "editable")
    with zipfile.ZipFile(path) as z:
        assert {
            "src/templates/MotionScene.tsx",
            "public/narration.wav",
            "timeline.json",
            "props.json",
        } <= set(z.namelist())
    assert archive["size_bytes"] == path.stat().st_size
    updated = job["plan"]["scenes"]
    updated[0]["visual_props"]["motion"]["layers"][1]["text"] = "New label"
    edited = skill.update_job_plan(job["id"], {"scenes": updated})
    assert edited["structural_changed"] and edited["affected_scenes"] == ["first"]
    with pytest.raises(ValueError):
        skill.export_editable_project(job["id"])
    reopened = RemotionVideoSkill(
        runtime,
        runtime.store,
        renders_root=tmp_path / "renders",
        studio_dir=Path(__file__).resolve().parents[2] / "remotion-studio",
    )
    assert (
        reopened.get_job(job["id"])["plan"]["scenes"][0]["visual_props"]["motion"]["layers"][1]["text"]
        == "New label"
    )
    await reopened.generate_remotion_project({"job_id": job["id"]})
    assert (
        json.loads((directory / "timeline.json").read_text())["tracks"]["motion_layers"][1]["layer"]["text"]
        == "New label"
    )


def test_real_transient_grid_from_original_pulse_fixture(tmp_path):
    rate = 16000
    path = tmp_path / "attacks.wav"
    # Diagnostic pulse train, not a music recording or reconstruction.
    samples = []
    for i in range(rate * 5):
        t = (i / rate - 0.1) % 0.5
        samples.append(
            int(22000 * math.sin(2 * math.pi * 100 * t) * math.exp(-t * 70))
            if i / rate >= 0.1 and t < 0.06
            else 0
        )
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(struct.pack("<" + str(len(samples)) + "h", *samples))
    grid = beat_grid(detect_transients(path))
    assert grid["qualified"]
    assert abs(grid["bpm"] - 120) < 2
    grid["source_duration_seconds"] = 5
    assert abs(near_beat(grid, 1.14, 0.5, 2) - 1.1) < 0.03


@pytest.mark.skipif(
    __import__("os").environ.get("TUBER_TEST_MOTION_RENDER") != "1",
    reason="actual local Remotion renderer qualification",
)
async def test_real_motion_render_and_portable_artifact(runtime, tmp_path, monkeypatch):
    import base64
    import io
    import subprocess

    from PIL import Image, ImageDraw

    from tuber_studio.agent.skills.remotion_review import file_digest

    root = Path(__file__).resolve().parents[2]
    skill = RemotionVideoSkill(
        runtime, runtime.store, renders_root=tmp_path, studio_dir=root / "remotion-studio"
    )
    # Isolated original pulse fixture, not music; use the real registered audio-pack plugin.
    isolated = tmp_path / "fixture_assets"
    pack = isolated / "assets/bgm/diagnostic_pulses"
    pack.mkdir(parents=True)
    rate = 16000
    values = []
    for i in range(rate * 16):
        t = (i / rate - 0.11) % 0.5
        values.append(
            int(22000 * math.sin(2 * math.pi * 100 * t) * math.exp(-t * 70))
            if i / rate >= 0.11 and t < 0.06
            else 0
        )
    with wave.open(str(pack / "pulses.wav"), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(struct.pack("<" + str(len(values)) + "h", *values))
    (pack / "pack.json").write_text(
        json.dumps({"name": "Original diagnostic pulse fixture", "bgm": "pulses.wav"})
    )
    monkeypatch.setattr(skill, "_assets_root", lambda: isolated)

    def pose(at, **p):
        return {"at": at, "pose": p}

    def text(id, t, x, y, w, h, **extra):
        return {"id": id, "kind": "text", "text": t, "x": x, "y": y, "width": w, "height": h, **extra}

    def rect(id, x, y, w, h, fill, **extra):
        return {"id": id, "kind": "rect", "x": x, "y": y, "width": w, "height": h, "fill": fill, **extra}

    def shot(id, seconds, layers, **extra):
        s = scene(id, seconds)
        s["heading"] = id
        s["visual_props"]["motion"] = {
            "duration_seconds": seconds,
            "background": "#0C1926",
            "layers": layers,
            "align_to_beat": True,
            **extra,
        }
        return s

    intro = shot(
        "Intro",
        3.1,
        [
            rect(
                "stripe",
                0.07,
                0.18,
                0.012,
                0.6,
                "#55E8D4",
                keyframes=[pose(0, scale_y=0.01), pose(0.35, scale_y=1)],
            ),
            text(
                "caption",
                "MOTION / ENGINE",
                0.1,
                0.14,
                0.85,
                0.09,
                align="left",
                font_size=0.025,
                fill="#55E8D4",
            ),
            text(
                "name",
                "AQUA STUDIO",
                0.1,
                0.33,
                0.85,
                0.19,
                align="left",
                font_size=0.12,
                font_weight=800,
                mask="wipe_left",
                keyframes=[pose(0, reveal=0), pose(0.38, reveal=1)],
            ),
            text(
                "idea",
                "One frame clock. Independent layers.",
                0.105,
                0.61,
                0.82,
                0.08,
                align="left",
                font_size=0.04,
                fill="#B3C8D7",
                keyframes=[pose(0, opacity=0, y=0.06), pose(0.36, opacity=1), pose(1, opacity=1)],
            ),
        ],
        sounds=[
            {
                "id": "intro_hit",
                "at": 0.38,
                "sound": "chime",
                "snap_to_beat": True,
                "volume": 0.2,
                "duration_seconds": 0.3,
            }
        ],
    )
    camera = shot(
        "Camera",
        3.1,
        [
            {
                "id": "group",
                "kind": "group",
                "width": 1,
                "height": 1,
                "keyframes": [
                    pose(0, rotate_y=-35, scale_x=0.85, scale_y=0.85),
                    pose(0.52, rotate_y=0, scale_x=1, scale_y=1),
                ],
            },
            rect("surface", 0.1, 0.18, 0.8, 0.62, "#152D41", parent="group", radius=0.035),
            rect("backplate", 0.15, 0.24, 0.7, 0.5, "#254963", parent="group", z=1),
            text(
                "label", "Composed camera + media", 0.17, 0.1, 0.68, 0.12, parent="group", z=2, font_size=0.05
            ),
            text(
                "tag",
                "Scene clock / 30 frames per second",
                0.14,
                0.82,
                0.76,
                0.07,
                font_size=0.036,
                fill="#55E8D4",
            ),
        ],
        camera=[pose(0, scale_x=1.1, scale_y=1.1), pose(0.6, scale_x=1, scale_y=1)],
    )
    data = shot(
        "Data",
        3.1,
        [
            text("title", "DATA LAYER", 0.08, 0.08, 0.84, 0.12, align="left", font_size=0.08),
            {
                "id": "chart",
                "kind": "chart",
                "x": 0.09,
                "y": 0.28,
                "width": 0.82,
                "height": 0.5,
                "font_size": 0.04,
                "data": [
                    {"label": "Zero", "value": 0},
                    {"label": "Negative", "value": -2, "color": "#FA8A62"},
                    {"label": "Positive", "value": 6, "color": "#55E8D4"},
                ],
                "keyframes": [pose(0, reveal=0), pose(0.5, reveal=1)],
            },
        ],
        sounds=[
            {
                "id": "data_hit",
                "at": 0.5,
                "sound": "pop",
                "snap_to_beat": True,
                "volume": 0.2,
                "duration_seconds": 0.25,
            }
        ],
    )
    ending = shot(
        "Outro",
        3.1,
        [
            {
                "id": "path",
                "kind": "path",
                "x": 0.1,
                "y": 0.3,
                "width": 0.28,
                "height": 0.35,
                "points": [{"x": 0, "y": 0.7}, {"x": 0.3, "y": 0.9}, {"x": 0.9, "y": 0.05}],
                "stroke": "#55E8D4",
                "stroke_width": 0.07,
                "keyframes": [pose(0, reveal=0), pose(0.36, reveal=1)],
            },
            text(
                "close",
                "EDIT. PLAY. EXPORT.",
                0.42,
                0.34,
                0.54,
                0.19,
                align="left",
                font_size=0.065,
                font_weight=800,
            ),
            text(
                "line",
                "No external footage. Actual frame graph.",
                0.42,
                0.56,
                0.53,
                0.1,
                align="left",
                font_size=0.03,
                fill="#BCD0DE",
            ),
        ],
    )
    data_plan = plan([intro, camera, data, ending])
    data_plan.update(bgm_enabled=True, audio_pack_id="diagnostic_pulses")
    draft = skill._save_new_draft(data_plan, "explicit_plan")
    jobid = draft["job_id"]
    im = Image.new("RGB", (1000, 600), "#254963")
    draw = ImageDraw.Draw(im)
    for i in range(10):
        draw.rounded_rectangle(
            (65 + i * 19, 82 + i * 16, 900 - i * 20, 480 - i * 13),
            radius=12,
            outline=(70 + i * 8, 190, 180),
            width=3,
        )
    draw.polygon([(200, 380), (500, 100), (800, 380)], fill="#55E8D4")
    draw.ellipse((410, 210, 590, 390), fill="#10253A")
    png = io.BytesIO()
    im.save(png, format="PNG")
    skill.upload_job_image(
        jobid,
        filename="original-geometry.png",
        image_base64=base64.b64encode(png.getvalue()).decode(),
        mime_type="image/png",
    )
    edited = skill.get_job(jobid)["plan"]["scenes"]
    edited[1]["visual_props"]["motion"]["layers"].append(
        {
            "id": "media",
            "kind": "image",
            "parent": "group",
            "x": 0.15,
            "y": 0.24,
            "width": 0.7,
            "height": 0.5,
            "asset": "uploads/original-geometry.png",
            "z": 2,
            "mask": "wipe_up",
            "keyframes": [pose(0, reveal=0), pose(0.55, reveal=1)],
        }
    )
    skill.update_job_plan(jobid, {"scenes": edited})
    await skill.generate_remotion_project({"job_id": jobid})
    directory = skill.renders_root / jobid
    props = json.loads((directory / "props.json").read_text(encoding="utf-8"))
    timeline = json.loads((directory / "timeline.json").read_text(encoding="utf-8"))
    assert (
        len(timeline["rhythm"]["cuts"]) == 4
        and max(x["error_frames"] for x in timeline["rhythm"]["cuts"]) <= 0.5
    )
    assert len(timeline["tracks"]["shots"]) == 4 and len(timeline["tracks"]["motion_layers"]) >= 12
    result = await skill.render_remotion_video({"job_id": jobid, "concurrency": 1, "dry_run": False})
    assert result["ok"], result
    job = skill.get_job(jobid)
    output = Path(job["output_path"])
    assert (
        output.is_file()
        and job["qc_report"]["decoded_frames"] == props["totalFrames"]
        and not job["qc_report"]["silent_audio"]
    )
    assert job["qc_report"]["passed"]
    streams = json.loads(
        subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)])
    )["streams"]
    audio = next(s for s in streams if s["codec_type"] == "audio")
    assert abs(float(audio["duration"]) - props["totalFrames"] / props["fps"]) <= 1 / props["fps"]
    archive = skill.export_editable_project(jobid)
    editable, _ = skill.resolve_job_media(jobid, "editable")
    assert editable.stat().st_size == archive["size_bytes"]
    # Actual pixels: first/middle/final frames decoded by ffmpeg, not placeholders.
    frames = []
    for k, f in enumerate([0, props["totalFrames"] // 2, props["totalFrames"] - 1]):
        path = directory / f"decoded-{k}.png"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(f / 30),
                "-i",
                str(output),
                "-frames:v",
                "1",
                str(path),
            ],
            check=True,
            capture_output=True,
        )
        assert path.is_file()
        frames.append(file_digest(path))
    assert len(set(frames)) == 3
    print(
        "MOTION_REAL_RENDER",
        str(output),
        "frames",
        props["totalFrames"],
        "bytes",
        output.stat().st_size,
        "editable",
        archive["size_bytes"],
        "beats",
        timeline["rhythm"]["bpm"],
        "cuts",
        timeline["rhythm"]["cuts"],
    )


def test_actual_upstream_motion_metadata_is_reference_not_executable():
    from tuber_studio.agent.skills.video_plugins.shotcraft_references import (
        motion_references,
        relevant_motion_references,
    )

    result = motion_references()
    assert len(result["cards"]) == 124 and sum(len(c["styles"]) for c in result["cards"]) == 150
    assert len(result["categories"]) == 10 and result["license"].startswith("Apache-2.0")
    short = relevant_motion_references("deck-deal-flyin")
    assert len(short) <= 12 and short[0]["id"] == "deck-deal-flyin"
    assert all("media" not in s for c in short for s in c["styles"])
