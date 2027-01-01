"""Compile the actual audio/visual graph into one immutable editable frame timeline."""

from __future__ import annotations

import array
import math
import statistics
import sys
import wave
from pathlib import Path

from ...core.validation import linked
from .remotion_review import file_digest


def bound_motion_assets(plan, entries, public_dir: Path) -> dict:
    """Only registered job-local public uploads enter the renderer."""
    by_path = {e["rel_path"]: e for e in entries}
    out = {}
    for scene in plan.scenes:
        motion = scene.visual_props.motion
        for name, kind in (motion.assets() if motion else {}).items():
            entry, path = by_path.get(name), public_dir / name
            if (
                not entry
                or entry["kind"] != kind
                or linked(path)
                or not path.is_file()
                or not path.resolve().is_relative_to(public_dir.resolve())
            ):
                raise ValueError("动效媒体未登记为当前任务的对应类型公开素材")
            out[name] = {"kind": kind, "sha256": file_digest(path)}
    return out


def detect_transients(path: Path) -> list[dict]:
    """Measure actual PCM attack times in seconds; don't infer a beat grid from a filename."""
    with wave.open(str(path), "rb") as src:
        channels, sr, width = src.getnchannels(), src.getframerate(), src.getsampwidth()
        if width != 2 or sr < 8000:
            raise ValueError("节拍同步需要实际16-bit PCM音轨")
        step = max(1, round(sr * 0.01))
        energies = []
        while raw := src.readframes(step):
            values = array.array("h", raw)
            if sys.byteorder != "little":
                values.byteswap()
            mono = [sum(values[i : i + channels]) / channels for i in range(0, len(values), channels)]
            energies.append(math.sqrt(sum(x * x for x in mono) / max(1, len(mono))))
    flux = [max(0, x - (energies[i - 1] if i else 0)) for i, x in enumerate(energies)]
    if not flux or max(flux) <= 0:
        return []
    threshold = max(max(flux) * 0.10, statistics.median(flux) * 4)
    output = []
    for i, attack in enumerate(flux):
        if attack < threshold or attack != max(flux[max(0, i - 2) : i + 3]):
            continue
        item = {"seconds": round(i * step / sr, 5), "strength": round(attack / max(flux), 4)}
        if output and item["seconds"] - output[-1]["seconds"] < 0.12:
            if item["strength"] > output[-1]["strength"]:
                output[-1] = item
        else:
            output.append(item)
    return output


def beat_grid(attacks: list[dict]) -> dict:
    """Qualify a regular grid with measured attack residuals; irregular material retains hits only."""
    times = [a["seconds"] for a in attacks]
    if len(times) < 4:
        return {"qualified": False, "bpm": None, "offset_seconds": None, "residual_ms": None, "hits": attacks}
    gaps = [b - a for a, b in zip(times, times[1:]) if 0.22 <= b - a <= 1.2]
    if not gaps:
        return {"qualified": False, "bpm": None, "offset_seconds": None, "residual_ms": None, "hits": attacks}
    period = statistics.median(gaps)
    phase = times[0]
    pairs = [(round((t - phase) / period), t) for t in times]
    nmean = statistics.mean(n for n, _ in pairs)
    tmean = statistics.mean(t for _, t in pairs)
    den = sum((n - nmean) ** 2 for n, _ in pairs)
    if den:
        period = sum((n - nmean) * (t - tmean) for n, t in pairs) / den
        phase = tmean - nmean * period
    errors = [abs(t - (phase + n * period)) for n, t in pairs]
    coverage = sum(e <= 0.045 for e in errors) / len(errors)
    qualified = 0.22 <= period <= 1.2 and coverage >= 0.8 and max(errors) <= 0.095
    return {
        "qualified": qualified,
        "bpm": round(60 / period, 4) if period > 0 else None,
        "offset_seconds": round(phase, 5),
        "residual_ms": round(max(errors) * 1000, 2),
        "period_seconds": period,
        "hits": attacks,
    }


def sound_and_track_plan(props: dict, public_dir: Path, *, rhythm=None, beat_cuts=()) -> dict:
    """Absolute clip-frame projection from the same scene and cue data consumed by Remotion."""
    fps, total = props["fps"], props["totalFrames"]
    scenes, cues = props["scenes"], props["cues"]
    motion_present = any((s.get("visual_props") or {}).get("motion") for s in scenes)
    use_beats = any(
        (s.get("visual_props") or {}).get("motion", {}).get("align_to_beat")
        or any(
            c.get("snap_to_beat")
            for c in ((s.get("visual_props") or {}).get("motion") or {}).get("sounds", [])
        )
        for s in scenes
        if (s.get("visual_props") or {}).get("motion")
    )
    if use_beats and rhythm is None:
        if not props.get("bgmFile") or not props.get("bgmEnabled"):
            raise ValueError("卡点动效明确需要有效BGM")
        source = public_dir / props["bgmFile"]
        rhythm = measure_rhythm(source)
        rhythm["source"] = props["bgmFile"]
    if rhythm is not None:
        rhythm = dict(rhythm) | {"cuts": list(beat_cuts)}
    tracks = {
        "shots": [],
        "motion_layers": [],
        "captions": [],
        "narration": [],
        "music": [],
        "sfx": [],
        "transitions": [],
    }
    explicit = []
    files = props.get("sfxFiles", {})
    for scene in scenes:
        start, length = scene["start_frame"], scene["duration_frames"]
        tracks["shots"].append(
            {
                "id": scene["scene_id"],
                "from": start,
                "duration": length,
                "template": scene["template"],
                "original": scene.get("original"),
                "heading": scene["heading"],
            }
        )
        if scene.get("transition") and scene["transition"] != "cut":
            tracks["transitions"].append(
                {"id": scene["scene_id"], "from": start, "kind": scene["transition"]}
            )
        motion = (scene.get("visual_props") or {}).get("motion") or {}
        for layer in motion.get("layers", []):
            local_from = min(length - 1, round(layer["start"] * length))
            end = max(local_from + 1, min(length, round(layer["end"] * length)))
            tracks["motion_layers"].append(
                {
                    "id": f"{scene['scene_id']}:{layer['id']}",
                    "scene_id": scene["scene_id"],
                    "from": start + local_from,
                    "duration": end - local_from,
                    "layer": layer,
                }
            )
        for sound in motion.get("sounds", []):
            source = files.get(sound["sound"])
            if not source:
                raise ValueError("动效请求的音效未生成或未登记")
            anchor = min(start + length - 1, start + round(sound["at"] * length))
            if sound["snap_to_beat"]:
                if not rhythm:
                    raise ValueError("缺少已核节拍网格")
                anchor = round(near_beat(rhythm, anchor / fps, start / fps, (start + length - 1) / fps) * fps)
            duration = max(1, min(round(sound["duration_seconds"] * fps), start + length - anchor))
            item = {
                "id": f"{scene['scene_id']}:{sound['id']}",
                "from": anchor,
                "duration": duration,
                "src": source,
                "volume": sound["volume"],
                "snap_to_beat": sound["snap_to_beat"],
            }
            explicit.append(item)
            tracks["sfx"].append(item)
    for c in cues:
        clip = {"id": c["line_id"], "from": c["start_frame"], "duration": c["duration_frames"]}
        tracks["captions"].append({**clip, "text": c["text"]})
        if c.get("audio_file"):
            tracks["narration"].append({**clip, "src": c["audio_file"], "text": c["text"]})
        if src := files.get(c.get("sfx")):
            tracks["sfx"].append(
                {**clip, "duration": max(1, min(90, c["duration_frames"])), "src": src, "volume": 0.32}
            )
    if props.get("bgmEnabled") and props.get("bgmFile"):
        tracks["music"].append(
            {"id": "bgm", "from": 0, "duration": total, "src": props["bgmFile"], "gain": "speech_envelope"}
        )
    # Transition SFX are compiled from the original composition's selection rules; preserve their layer identity.
    for i, s in enumerate(scenes):
        if i == 0 or s.get("original") or s.get("transition") == "cut":
            continue
        src = (
            (files.get("chapter_hit") if s["template"] == "ChapterBumper" else None)
            or files.get(s.get("transition"))
            or files.get("transition")
            or files.get("whoosh")
            or (props.get("transitionSfxFile") if props.get("bgmEnabled") else None)
        )
        if src:
            tracks["sfx"].append(
                {
                    "id": f"{s['scene_id']}:transition",
                    "from": s["start_frame"],
                    "duration": s["duration_frames"],
                    "src": src,
                    "volume": 0.26,
                }
            )
    timeline = {
        "version": 1,
        "fps": fps,
        "width": props["width"],
        "height": props["height"],
        "total_frames": total,
        "tracks": tracks,
        "rhythm": rhythm,
        "master_audio": props.get("audioFile"),
    }
    return {"timeline": timeline, "motion_sfx": explicit, "has_motion": motion_present}


def measure_rhythm(source: Path) -> dict:
    result = beat_grid(detect_transients(source))
    if not result["qualified"]:
        raise ValueError("当前BGM没有可验证的稳定节拍网格；请更换音轨或取消强节拍对齐")
    with wave.open(str(source), "rb") as wav:
        result["source_duration_seconds"] = wav.getnframes() / wav.getframerate()
    result["source_sha256"] = file_digest(source)
    return result


def near_beat(rhythm: dict, requested: float, lower: float, upper: float) -> float:
    """Use the source's real loop length and phase. Refuse when no in-range beat exists."""
    d, origin, period = rhythm["source_duration_seconds"], rhythm["offset_seconds"], rhythm["period_seconds"]
    candidates = []
    for cycle in range(max(0, int(lower / d) - 1), int(upper / d) + 2):
        base = cycle * d + origin
        n = round((requested - base) / period)
        for k in (n - 1, n, n + 1):
            sec = base + k * period
            if lower <= sec <= upper and 0 <= sec - cycle * d < d:
                candidates.append(sec)
    if not candidates:
        raise ValueError("指定动效时段内没有实际节拍")
    return min(candidates, key=lambda t: abs(t - requested))


def retime_silent_cuts(scenes, cues, avatar_cues, pcm_chunks, spec, fps, rhythm):
    """Move only silence; preserve original or narrated source frames and relative cues."""
    from .remotion_pcm import _silence_pcm_for_frames

    if not rhythm:
        return pcm_chunks, sum(s["duration_frames"] for s in scenes), []
    # Mixed/silent timelines are normalized to an integer PCM samples-per-frame at 48 kHz.
    bpf = spec[0] * spec[1] * (spec[2] // fps)
    if spec[2] % fps:
        raise ValueError("节拍重排需要整数音频采样帧")
    old_pcm = b"".join(pcm_chunks)
    chunks = []
    cuts = []
    cursor = 0
    for scene in scenes:
        old_start, old_len = scene["start_frame"], scene["duration_frames"]
        motion = (scene.get("visual_props") or {}).get("motion") or {}
        lines = [c for c in cues if c.get("scene_id") == scene["scene_id"]]
        delta = cursor - old_start
        for c in lines:
            c["start_frame"] += delta
            c["start_seconds"] = round(c["start_frame"] / fps, 4)
            c["end_seconds"] = round((c["start_frame"] + c["duration_frames"]) / fps, 4)
        lineids = {c["line_id"] for c in lines}
        for c in avatar_cues:
            if c["line_id"] in lineids:
                c["start_frame"] += delta
        length = old_len
        if motion.get("align_to_beat") and not lines and not scene.get("original"):
            requested = (cursor + old_len) / fps
            beat = near_beat(
                rhythm,
                requested,
                max((cursor + max(1, round(0.5 * fps))) / fps, requested - rhythm["period_seconds"] * 0.55),
                requested + rhythm["period_seconds"] * 0.55,
            )
            length = max(1, round(beat * fps) - cursor)
            cuts.append(
                {
                    "scene_id": scene["scene_id"],
                    "requested_seconds": requested,
                    "source_beat_seconds": beat,
                    "end_frame": cursor + length,
                    "error_frames": round(abs((cursor + length) - beat * fps), 4),
                }
            )
            chunks.append(_silence_pcm_for_frames(spec, length, fps))
        else:
            chunks.append(old_pcm[old_start * bpf : (old_start + old_len) * bpf])
        scene["start_frame"], scene["duration_frames"] = cursor, length
        cursor += length
    return chunks, cursor, cuts
