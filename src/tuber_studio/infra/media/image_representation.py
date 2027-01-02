"""Validate native WebP and render bounded display copies of authorized images."""
from io import BytesIO

from PIL import Image, ImageOps, ImageSequence


def static_webp_dimensions(content: bytes) -> tuple[int, int]:
    try:
        with Image.open(BytesIO(content)) as image:
            if image.format != "WEBP" or getattr(image, "n_frames", 1) != 1:
                raise ValueError("当前媒体路径仅允许静态 WebP")
            return image.size
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("WebP 无法确认静态图像结构") from exc


def display_copy(content: bytes, mime: str, edge: int) -> tuple[bytes, str]:
    """Keep original bytes for downloads and for formats we cannot safely reduce."""
    if len(content) <= 4096:
        return content, mime
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            if width * height > 16_000_000 or image.format not in {"PNG", "JPEG", "WEBP", "GIF"}:
                return content, mime
            frames, durations = [], []
            for frame in ImageSequence.Iterator(image):
                if len(frames) >= 48 or width * height * (len(frames) + 1) > 16_000_000:
                    return content, mime
                thumb = ImageOps.exif_transpose(frame).convert("RGBA")
                thumb.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                frames.append(thumb)
                durations.append(frame.info.get("duration", 0))
            options = {}
            if len(frames) > 1:
                if not all(durations) or "loop" not in image.info:
                    return content, mime
                options = dict(save_all=True, append_images=frames[1:], duration=durations, loop=image.info["loop"])
            out = BytesIO()
            frames[0].save(out, "WEBP", quality=85, method=3, **options)
            if out.tell() < len(content):
                return out.getvalue(), "image/webp"
    except (Image.DecompressionBombError, OSError, ValueError, KeyError):
        pass
    return content, mime
