"""Local, non-executable brush vocabulary for the shared image backend registry."""
from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageDraw

from ....core.drawing import DrawingPlan
from ....core.plugins import PluginHealth, PluginMeta


class CanvasBackend:
    meta = PluginMeta(
        id="local_canvas", domain="image_backend", name="本地画布", capabilities=["draw_geometry"],
        description="按角色构图中的几何与贝塞尔笔画绘制 PNG，不启动图片模型。",
    )

    def health(self) -> PluginHealth:
        return PluginHealth(plugin_id=self.meta.id, domain="image_backend", enabled=True, status="ready")

    def render_drawing(self, plan: DrawingPlan) -> bytes:
        plan = DrawingPlan.model_validate(plan)
        size = (plan.width * 2, plan.height * 2)
        image = Image.new("RGB", size, plan.background)
        ink = ImageDraw.Draw(image)
        for brush in plan.strokes:
            pts = [(x * (size[0] - 1) / 1000, y * (size[1] - 1) / 1000) for x, y in brush.points]
            color, width = brush.color, max(1, round(brush.width * min(size) / 1000))
            if brush.op == "ellipse":
                ink.ellipse(pts, fill=color)
            elif brush.op == "rect":
                ink.rectangle(pts, fill=color)
            elif brush.op == "polygon":
                ink.polygon(pts, fill=color)
            elif brush.op == "line":
                ink.line(pts, fill=color, width=width, joint="curve")
            else:
                vertices = [pts[0]]
                for start in range(0, len(pts)-1, 3):
                    a, b, c, d = pts[start:start+4]
                    for i in range(1, 25):
                        t, u = i/24, 1-i/24
                        vertices.append(tuple(u**3*a[j]+3*u*u*t*b[j]+3*u*t*t*c[j]+t**3*d[j]
                                              for j in (0, 1)))
                if brush.op == "shape":
                    ink.polygon(vertices, fill=color)
                else:
                    ink.line(vertices, fill=color, width=width, joint="curve")
        out = BytesIO()
        image.resize((plan.width, plan.height), Image.Resampling.LANCZOS).save(out, format="PNG")
        return out.getvalue()
