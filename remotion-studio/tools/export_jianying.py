"""Export the portable Aqua project to a staged, editable JianYing draft.

Run only after authentic project export; this local tool never publishes or
installs into an editor's configured draft folder. Requires pyJianYingDraft==0.3.1,
FFmpeg/FFprobe and the project's locked Remotion dependencies.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import wave
from pathlib import Path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def child(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"missing or out-of-project media: {relative}")
    return path


def frame_us(frame, fps):
    return (frame * 1_000_000 + fps // 2) // fps


def range_us(start, length, fps):
    return frame_us(start, fps), frame_us(start + length, fps) - frame_us(start, fps)


def probe(path):
    return json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
        )
    )


def render_plate(project, props, output, cli_root, browser):
    path = output.parent / "plate-props.json"
    path.write_text(json.dumps(props | {"plate": True}, ensure_ascii=False), encoding="utf-8")
    cli = child(cli_root, "node_modules/@remotion/cli/remotion-cli.js")
    cmd = [
        "node",
        str(cli),
        "render",
        str(project / "src/index.ts"),
        "AquaVideo",
        str(output),
        f"--props={path}",
        f"--public-dir={project / 'public'}",
        "--muted",
        "--concurrency=2",
    ]
    if browser:
        cmd.append(f"--browser-executable={browser}")
    subprocess.run(cmd, cwd=project, check=True)
    info = probe(output)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    if (int(video["width"]), int(video["height"]), int(video.get("nb_frames", -1))) != (
        props["width"],
        props["height"],
        props["totalFrames"],
    ):
        raise ValueError("visual plate has unexpected dimensions or frame count")
    if any(s["codec_type"] == "audio" for s in info["streams"]):
        raise ValueError("visual plate unexpectedly contains audio")


def bgm_gain(props, frame):
    scene = next(
        (s for s in props["scenes"] if s["start_frame"] <= frame < s["start_frame"] + s["duration_frames"]),
        {},
    )
    if scene.get("original"):
        return 0.0
    envelope = props.get("audioEnvelope") or []
    if envelope:
        values = [min(1, max(0, v)) for v in envelope[max(0, frame - 4) : frame + 5] if math.isfinite(v)]
        smoothed = sum(values) / len(values) if values else 0
        return round(0.22 - min(1, max(0, (smoothed - 0.05) / 0.25)) * 0.15, 3)
    speaking = any(c["start_frame"] <= frame < c["start_frame"] + c["duration_frames"] for c in props["cues"])
    return 0.07 if speaking else 0.22


def music_bus(path, source, props):
    """The same frame-clock BGM gain, with a separate editable audio bus.

    Normalize to 48k PCM and loop by audio samples, not by cumulative rounded
    frame lengths. Preserve the source separately in the portable project.
    """
    import numpy as np

    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(source), "-f", "s16le", "-ar", "48000", "-ac", "2", "-"]
    )
    samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)
    if not len(samples):
        raise ValueError("empty music source")
    fps = int(props["fps"])
    with wave.open(str(path), "wb") as writer:
        writer.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        for f in range(int(props["totalFrames"])):
            a, b = round(f * 48000 / fps), round((f + 1) * 48000 / fps)
            frames = samples[np.arange(a, b) % len(samples)]
            writer.writeframesraw(
                np.clip(np.rint(frames * bgm_gain(props, f)), -32768, 32767).astype("<i2").tobytes()
            )


def validate_project(project, props, timeline):
    if (timeline["fps"], timeline["width"], timeline["height"], timeline["total_frames"]) != (
        props["fps"],
        props["width"],
        props["height"],
        props["totalFrames"],
    ):
        raise ValueError("timeline and props do not describe the same version")
    cursor = 0
    shots = timeline["tracks"]["shots"]
    if len(shots) != len(props["scenes"]):
        raise ValueError("unmatched shot track")
    for shot, scene in zip(shots, props["scenes"], strict=True):
        if (shot["id"], shot["from"], shot["duration"]) != (
            scene["scene_id"],
            scene["start_frame"],
            scene["duration_frames"],
        ) or shot["from"] != cursor:
            raise ValueError("shot timeline has gaps, overlap or version mismatch")
        cursor += shot["duration"]
    if cursor != props["totalFrames"]:
        raise ValueError("timeline does not cover full project")
    meta = project / "export.json"
    if meta.is_file():
        exported = read_json(meta)
        if any(
            exported[k] != timeline[t]
            for k, t in [
                ("fps", "fps"),
                ("width", "width"),
                ("height", "height"),
                ("total_frames", "total_frames"),
            ]
        ):
            raise ValueError("export receipt and timeline mismatch")


def export(project, output, *, cli_root=None, browser=None):
    project, output = project.resolve(), output.resolve()
    if output.exists():
        raise ValueError("choose a new staging output directory, never overwrite an existing draft")
    props, timeline = read_json(project / "props.json"), read_json(project / "timeline.json")
    validate_project(project, props, timeline)
    output.mkdir(parents=True)
    assets = output / "assets"
    assets.mkdir()
    plate = assets / "visual-plate.mp4"
    render_plate(project, props, plate, (cli_root or project).resolve(), browser)
    return assemble_draft(project, output, props, timeline, plate)


def assemble_draft(project, output, props, timeline, plate):
    """Assemble only from a plate already rendered and verified by render_plate."""
    import pyJianYingDraft as draft

    assets = output / "assets"
    fps, tracks = timeline["fps"], timeline["tracks"]
    folder = draft.DraftFolder(str(output))
    script = folder.create_draft(
        "Aqua-Video", timeline["width"], timeline["height"], fps, maintrack_adsorb=False
    )
    script.append_track(draft.TrackSpec(draft.TrackType.video, "Shots"))
    script.append_track(draft.TrackSpec(draft.TrackType.text, "Captions"))
    script.append_track(draft.TrackSpec(draft.TrackType.audio, "Narration"))
    script.append_track(draft.TrackSpec(draft.TrackType.audio, "Original sound"))
    video = draft.VideoMaterial(str(plate))
    master_path = child(project / "public", timeline["master_audio"])
    master = assets / "master-narration-and-original.wav"
    shutil.copyfile(master_path, master)
    master_material = draft.AudioMaterial(str(master))
    for shot in tracks["shots"]:
        start, length = range_us(shot["from"], shot["duration"], fps)
        span = draft.Timerange(start, length)
        script.add_segment(
            draft.VideoSegment(video, span, source_timerange=draft.Timerange(start, length), volume=0),
            "Shots",
        )
        script.add_segment(
            draft.AudioSegment(master_material, span, source_timerange=draft.Timerange(start, length)),
            "Original sound" if shot.get("original") else "Narration",
        )
    for caption in tracks["captions"]:
        start, length = range_us(caption["from"], caption["duration"], fps)
        if length > 0:
            script.add_segment(draft.TextSegment(caption["text"], draft.Timerange(start, length)), "Captions")
    if tracks["music"]:
        if len(tracks["music"]) != 1:
            raise ValueError("unsupported music-bus configuration")
        music = assets / "music-bus.wav"
        music_bus(music, child(project / "public", tracks["music"][0]["src"]), props)
        script.append_track(draft.TrackSpec(draft.TrackType.audio, "Music"))
        script.add_segment(
            draft.AudioSegment(
                draft.AudioMaterial(str(music)), draft.Timerange(0, frame_us(timeline["total_frames"], fps))
            ),
            "Music",
        )
    # Overlapping cues occupy separate audio lanes. Duration is clipped to the
    # actual audio source, just as the player cannot extend a one-shot sound.
    lanes = []
    sfx_assets = {}
    for cue in sorted(tracks["sfx"], key=lambda c: (c["from"], c["id"])):
        source = child(project / "public", cue["src"])
        if source not in sfx_assets:
            local = assets / f"sfx-{len(sfx_assets):04d}{source.suffix.lower()}"
            shutil.copyfile(source, local)
            sfx_assets[source] = draft.AudioMaterial(str(local))
        material = sfx_assets[source]
        start, length = range_us(cue["from"], cue["duration"], fps)
        length = min(length, material.duration)
        if length <= 0:
            continue
        lane = next((i for i, end in enumerate(lanes) if end <= start), len(lanes))
        if lane == len(lanes):
            lanes.append(0)
            script.append_track(draft.TrackSpec(draft.TrackType.audio, f"SFX {lane + 1}"))
        lanes[lane] = start + length
        script.add_segment(
            draft.AudioSegment(
                material,
                draft.Timerange(start, length),
                source_timerange=draft.Timerange(0, length),
                volume=cue["volume"],
            ),
            f"SFX {lane + 1}",
        )
    script.save()
    (output / "timeline.json").write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # Raw project sources including layer animation and media are never inferred
    # from the native draft. The editor draft cuts the exact visual plate.
    (output / "receipt.json").write_text(
        json.dumps(
            {
                "fps": fps,
                "frames": timeline["total_frames"],
                "shots": len(tracks["shots"]),
                "captions": len(tracks["captions"]),
                "sfx_lanes": len(lanes),
                "native_editor_open_verified": False,
                "visual_plate": str(plate.relative_to(output)),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return output / "Aqua-Video"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--cli-root",
        type=Path,
        help="existing installation matching the exported Remotion lock; default project itself",
    )
    parser.add_argument("--browser-executable")
    args = parser.parse_args()
    print(export(args.project, args.output, cli_root=args.cli_root, browser=args.browser_executable))
