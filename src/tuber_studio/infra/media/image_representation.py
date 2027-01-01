"""Inspect exact native static WebP, without stripping any animation frames."""
from io import BytesIO

from PIL import Image


def static_webp_dimensions(content: bytes) -> tuple[int, int]:
    try:
        with Image.open(BytesIO(content)) as image:
            if image.format != "WEBP" or getattr(image, "n_frames", 1) != 1:
                raise ValueError("当前媒体路径仅允许静态 WebP")
            return image.size
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("WebP 无法确认静态图像结构") from exc
