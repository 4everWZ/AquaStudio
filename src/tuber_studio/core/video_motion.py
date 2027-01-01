"""Typed frame-driven motion graph; no model-authored executable code or external URLs."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .models import StrictModel

Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Coord = Annotated[float, Field(ge=-4, le=4, allow_inf_nan=False)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")]
LayerId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")]
Asset = Annotated[str, Field(pattern=r"^uploads/[a-zA-Z0-9._-]{1,80}$")]


class MotionPose(StrictModel):
    """Coordinates use proportions of the enclosing composition, time uses proportions of a clip."""

    x: Coord = 0.0
    y: Coord = 0.0
    scale_x: float = Field(default=1, ge=0.01, le=12)
    scale_y: float = Field(default=1, ge=0.01, le=12)
    rotate: float = Field(default=0, ge=-1440, le=1440)
    rotate_x: float = Field(default=0, ge=-360, le=360)
    rotate_y: float = Field(default=0, ge=-360, le=360)
    depth: Coord = 0
    opacity: Unit = 1
    reveal: Unit = 1
    blur: float = Field(default=0, ge=0, le=64)
    brightness: float = Field(default=1, ge=0, le=3)
    value: float = Field(default=0, ge=-1e9, le=1e9)


class MotionKeyframe(StrictModel):
    at: Unit
    pose: MotionPose
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out", "spring", "hold"] = "ease_in_out"


def _ordered(frames: list[MotionKeyframe]) -> None:
    if any(a.at >= b.at for a, b in zip(frames, frames[1:])):
        raise ValueError("动效关键帧时点必须严格递增")


class MotionPoint(StrictModel):
    x: Coord
    y: Coord


class MotionDatum(StrictModel):
    label: str = Field(min_length=1, max_length=60)
    value: float = Field(ge=-1e9, le=1e9)
    color: Color = "#38BDF8"


class MotionLayer(StrictModel):
    id: LayerId
    parent: LayerId | None = None
    label: str = Field(default="", max_length=80)
    kind: Literal[
        "group", "text", "counter", "rect", "ellipse", "path", "image", "video", "chart", "text_mask"
    ]
    start: Unit = 0
    end: Unit = 1
    z: int = Field(default=0, ge=-1000, le=1000)
    x: Coord = 0
    y: Coord = 0
    width: float = Field(default=1, gt=0, le=4)
    height: float = Field(default=1, gt=0, le=4)
    fill: Color = "#FFFFFF"
    stroke: Color = "#00000000"
    stroke_width: Unit = 0
    radius: Unit = 0
    text: str = Field(default="", max_length=1500)
    font_size: float = Field(default=0.06, gt=0, le=1)
    font_weight: Literal[400, 500, 600, 700, 800, 900] = 600
    align: Literal["left", "center", "right"] = "center"
    mask: Literal["none", "wipe_left", "wipe_right", "wipe_up", "circle", "typewriter"] = "none"
    blend: Literal["normal", "screen", "multiply", "overlay", "lighten"] = "normal"
    points: list[MotionPoint] = Field(default_factory=list, max_length=128)
    closed: bool = False
    data: list[MotionDatum] = Field(default_factory=list, max_length=16)
    asset: Asset | None = None
    fit: Literal["contain", "cover", "fill"] = "contain"
    media_in_seconds: float = Field(default=0, ge=0, le=600)
    playback_rate: float = Field(default=1, ge=0.25, le=4)
    keyframes: list[MotionKeyframe] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def _validate_kind(self):
        if self.start >= self.end:
            raise ValueError("动效层结束必须晚于开始")
        _ordered(self.keyframes)
        if self.kind in {"text", "counter", "text_mask"} and not self.text:
            raise ValueError("文字、数字或遮罩层需要明确文本")
        if self.kind in {"image", "video", "text_mask"}:
            if not self.asset or ".." in self.asset:
                raise ValueError("媒体层必须绑定当前视频任务已上传素材")
        elif self.asset:
            raise ValueError("非媒体层不能引用文件")
        if self.kind == "path" and len(self.points) < 2:
            raise ValueError("矢量路径至少两个点")
        if self.kind == "chart" and not self.data:
            raise ValueError("图表层没有真实数据")
        return self


class MotionCue(StrictModel):
    id: LayerId
    at: Unit
    sound: Literal["pop", "whoosh", "chime", "chapter_hit", "transition"]
    volume: Unit = 0.32
    duration_seconds: float = Field(default=0.5, gt=0, le=15)
    snap_to_beat: bool = False


class MotionScene(StrictModel):
    """A composable scene, not a fixed shot recipe. A spoken scene uses at least this duration."""

    duration_seconds: float = Field(
        ge=0.5, le=120, description="镜头目标时长（秒），有口播时不会裁掉真实台词"
    )
    background: Color = "#101820"
    camera: list[MotionKeyframe] = Field(default_factory=list, max_length=64)
    layers: list[MotionLayer] = Field(min_length=1, max_length=96)
    sounds: list[MotionCue] = Field(default_factory=list, max_length=48)
    align_to_beat: bool = False
    recipe_reference: str = Field(
        default="", max_length=100, description="可选动效构思出处，不加载代码或素材"
    )

    @model_validator(mode="after")
    def _validate_graph(self):
        _ordered(self.camera)
        ids = {layer.id: layer for layer in self.layers}
        if len(ids) != len(self.layers) or len({s.id for s in self.sounds}) != len(self.sounds):
            raise ValueError("动效层或音效 ID 不能重复")
        for layer in self.layers:
            seen = {layer.id}
            parent = layer.parent
            while parent is not None:
                if parent in seen or parent not in ids or ids[parent].kind != "group":
                    raise ValueError("动效分组关系无效或成环")
                seen.add(parent)
                parent = ids[parent].parent
        return self

    def public_texts(self) -> list[str]:
        return [
            self.recipe_reference,
            *(
                value
                for layer in self.layers
                for value in (layer.label, layer.text, *(d.label for d in layer.data))
                if value
            ),
        ]

    def assets(self) -> dict[str, str]:
        refs = {}
        for layer in self.layers:
            if layer.asset:
                kind = "video" if layer.kind == "video" else "image"
                if layer.asset in refs and refs[layer.asset] != kind:
                    raise ValueError("同一动效素材不能同时当静图和视频")
                refs[layer.asset] = kind
        return refs
