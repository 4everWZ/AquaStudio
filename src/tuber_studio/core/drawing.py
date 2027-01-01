"""Bounded agent-authored brush strokes, scoped to a single verified conversation."""
from __future__ import annotations

from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import Field, PrivateAttr, model_validator

from .models import StrictModel
from .plugins import PluginMeta

Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Coord = Annotated[int, Field(strict=True, ge=0, le=1000)]
Point = tuple[Coord, Coord]


class Brush(StrictModel):
    op: Literal["ellipse", "rect", "polygon", "line", "curve", "shape"]
    points: list[Point] = Field(min_length=2, max_length=49)
    color: Color
    width: int = Field(default=4, ge=1, le=80, strict=True)

    @model_validator(mode="after")
    def geometry(self):
        n = len(self.points)
        if self.op in {"rect", "ellipse"}:
            if n != 2 or any(lo >= hi for lo, hi in zip(*self.points)):
                raise ValueError("包围盒须用左上和右下两点")
        if self.op == "polygon" and n < 3:
            raise ValueError("面至少需要三个点")
        if self.op in {"curve", "shape"} and (n < 4 or (n - 1) % 3):
            raise ValueError("贝塞尔路径：起点后每段三个点（两个控制点和终点）")
        return self


class DrawingPlan(StrictModel):
    """Normalized 0–1000 coordinates, painter's order; paths, text, scripts and URLs never execute."""

    width: int = Field(default=512, ge=128, le=1024, strict=True)
    height: int = Field(default=512, ge=128, le=1024, strict=True)
    background: Color
    strokes: list[Brush] = Field(min_length=1, max_length=72)


class CreativePicture(StrictModel):
    """Original illustration, not an asset lookup or an authorization to send."""

    prompt: str = Field(min_length=1, max_length=1600)
    variant: Literal["q", "mature"] = "q"
    kind: Literal["scene", "reaction"] = "scene"
    drawing: DrawingPlan | None = None
    _planning_origin: Literal["model", "procedural"] = PrivateAttr(default="model")
    _planning_reason: str = PrivateAttr(default="")


class CanvasShape(StrictModel):
    kind: Literal["circle","triangle","square","rectangle","heart"]
    color: Color


class SceneComposition(StrictModel):
    """One scene's subject, setting and object. No geometry-array fields."""
    subject: Literal["pair","whale","cat","human"] | None = None
    setting: Literal["night","sunset","sea","park","room","studio"] | None = None
    object: Literal["flower","mug","book","cake"] | None = None
    accent: Color = "#659BCB"

    @model_validator(mode="after")
    def composition(self):
        if not (self.subject or self.setting or self.object):
            raise ValueError("需要明确构图")
        return self


class GeometryComposition(StrictModel):
    """One or two geometric primitives. No scene or subject fields."""
    shapes: list[CanvasShape] = Field(min_length=1,max_length=2)
    arrow: bool=False

    @model_validator(mode="after")
    def composition(self):
        if self.arrow and len(self.shapes)!=2:
            raise ValueError("箭头需明确连接两个图形")
        return self


CanvasComposition=SceneComposition | GeometryComposition


class CreativeCall(StrictModel):
    """Explicit capability selected by the agent in the current turn."""
    tool: Literal["draw_canvas","generate_illustration","draw_strokes"]
    composition: CanvasComposition | None = None
    prompt: str = Field(default="",max_length=1600)
    variant: Literal["q","mature"]="q"
    kind: Literal["scene","reaction"]="scene"

    @model_validator(mode="after")
    def arguments(self):
        if self.tool=="draw_canvas" and self.composition is None:
            raise ValueError("程序画布需要构图参数")
        if self.tool=="generate_illustration" and not self.prompt.strip():
            raise ValueError("图像模型需要场景描绘")
        return self


CREATIVE_TOOL_INFO = {
    "draw_canvas":"快速程序画布：传 composition（场景仅subject/setting/object/accent；几何仅shapes/arrow，不能同时混填），直接渲染简单场景/示意图，无二次模型构图。",
    "generate_illustration":"真实已授权图像后端：传 prompt 的画面描述、variant/kind；可附简单 composition 作为后端未提交时的回退。",
    "draw_strokes":"复杂或自由原创线面画稿：明确选用时才进行有界笔画构图；不支持复杂请求时诚实告知。",
}


def creative_call_schema(tools):
    schema=CreativeCall.model_json_schema()
    definitions=schema.pop("$defs",{})
    def inline(value):
        if isinstance(value,dict):
            if "$ref" in value:
                return inline(definitions[value["$ref"].rsplit("/",1)[-1]])
            return {key:inline(item) for key,item in value.items()}
        if isinstance(value, list):
            return [inline(item) for item in value]
        return value
    schema=inline(schema)
    schema["properties"]["tool"]["enum"]=list(tools)
    schema["description"]="；".join(f"{name}: {tools[name]}" for name in tools)
    return schema


class DrawingScope(StrictModel):
    """Build exclusively from an authenticated inbound event or operator-reviewed draft."""

    account_id: str = Field(min_length=1, max_length=200)
    character_id: str = Field(min_length=1, max_length=100)
    channel: str = Field(min_length=1, max_length=64)
    thread_id: str = Field(min_length=1, max_length=512)
    source_id: str = Field(min_length=1, max_length=512)
    private: bool = Field(strict=True)


@runtime_checkable
class DrawingBackend(Protocol):
    meta: PluginMeta

    def render_drawing(self, plan: DrawingPlan) -> bytes: ...


class NoDrawingJob(Exception):
    """The backend explicitly refused before accepting a job; local drawing is safe."""
