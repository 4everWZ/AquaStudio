'''Bounded local, pipe-only video decoding shared by clip review and platform readers.'''

import asyncio
import json
import shutil
from fractions import Fraction

from tuber_studio.core.errors import PlatformReadError

MAX_SHEET_BYTES = 8 * 1024 * 1024
MAX_SHEET_PIXELS = 24 * 1024 * 1024
MAX_FRAME_BYTES = 256 * 1024
MAX_FRAMES_BYTES = 4 * 1024 * 1024


def _integer(value, minimum=1, maximum=100000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise PlatformReadError("invalid_frames", "故事板尺寸、序号或数量无效")
    return value


class FfmpegTiles:
    def __init__(self, *, ffmpeg=None, ffprobe=None, timeout=10):
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.ffprobe = ffprobe or shutil.which("ffprobe")
        self.timeout = timeout
        self.gate = asyncio.Semaphore(1)
        self.processes = set()
        self.operations = set()
        self.closed = False

    @property
    def available(self):
        return bool(self.ffmpeg and self.ffprobe and not self.closed)

    async def _run(self, command, data, maximum):
        operation = asyncio.current_task()
        self.operations.add(operation)
        try:
            return await self._run_process(command, data, maximum)
        finally:
            self.operations.discard(operation)

    async def _run_process(self, command, data, maximum):
        if not self.available:
            raise PlatformReadError("frames_unavailable", "未安装ffmpeg／ffprobe，无法安全裁切故事板")
        async with self.gate:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self.processes.add(process)

            async def read(stream, cap):
                result = bytearray()
                while chunk := await stream.read(65536):
                    result.extend(chunk)
                    if len(result) > cap:
                        raise PlatformReadError("invalid_frames", "故事板解码输出超过大小上限")
                return bytes(result)

            async def write():
                try:
                    process.stdin.write(data)
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    process.stdin.close()

            children = [
                asyncio.create_task(write()),
                asyncio.create_task(read(process.stdout, maximum)),
                asyncio.create_task(read(process.stderr, 65536)),
            ]
            try:
                async with asyncio.timeout(self.timeout):
                    _, output, _ = await asyncio.gather(*children)
                    await process.wait()
                if process.returncode != 0 or not output:
                    raise PlatformReadError("invalid_frames", "故事板解码／裁切失败")
                return output
            except TimeoutError:
                raise PlatformReadError("frames_timeout", "故事板解码／裁切达到期限") from None
            finally:
                if process.returncode is None:
                    process.kill()
                await process.wait()
                for child in children:
                    child.cancel()
                await asyncio.gather(*children, return_exceptions=True)
                self.processes.discard(process)

    async def dimensions(self, image):
        raw = await self._run(
            [
                self.ffprobe or "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe",
                "-f",
                "image2pipe",
                "-i",
                "pipe:0",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,codec_name",
                "-of",
                "json",
            ],
            image,
            65536,
        )
        try:
            streams = json.loads(raw)["streams"]
            if len(streams) != 1 or streams[0].get("codec_name") not in {"mjpeg", "png", "webp"}:
                raise ValueError
            width = _integer(streams[0]["width"], maximum=16384)
            height = _integer(streams[0]["height"], maximum=16384)
            if width * height > MAX_SHEET_PIXELS:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise PlatformReadError("invalid_frames", "故事板不是尺寸受限的JPEG／PNG／WebP拼图") from None
        return width, height

    async def crop(self, image, width, height, x, y):
        width, height = _integer(width, maximum=2048), _integer(height, maximum=2048)
        x, y = _integer(x, minimum=0), _integer(y, minimum=0)
        return await self._run(
            [
                self.ffmpeg or "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-protocol_whitelist",
                "pipe",
                "-f",
                "image2pipe",
                "-i",
                "pipe:0",
                "-vf",
                f"crop={width}:{height}:{x}:{y}:exact=1,format=yuvj444p",
                "-frames:v",
                "1",
                "-an",
                "-map_metadata",
                "-1",
                "-c:v",
                "mjpeg",
                "-q:v",
                "3",
                "-threads",
                "1",
                "-f",
                "image2pipe",
                "pipe:1",
            ],
            image,
            MAX_FRAME_BYTES,
        )

    async def close(self):
        self.closed = True
        operations = [task for task in self.operations if task is not asyncio.current_task()]
        for task in operations:
            task.cancel()
        await asyncio.gather(*operations, return_exceptions=True)
        children = list(self.processes)
        for child in children:
            if child.returncode is None:
                child.kill()
        await asyncio.gather(*(child.wait() for child in children), return_exceptions=True)


async def _timestamps(decoder, media):
    raw = await decoder._run([
        decoder.ffprobe, "-v", "error", "-protocol_whitelist", "pipe", "-f", "mov", "-i", "pipe:0",
        "-select_streams", "v:0", "-show_frames", "-show_streams",
        "-show_entries", "frame=best_effort_timestamp,duration,pkt_duration,key_frame:stream=time_base,codec_name,width,height",
        "-of", "json",
    ], media, 512 * 1024)
    try:
        value = json.loads(raw)
        stream, = value["streams"]
        rate = Fraction(stream["time_base"])
        width, height = stream["width"], stream["height"]
        if (stream["codec_name"] != "h264" or rate <= 0 or type(width) is not int or type(height) is not int
                or width <= 0 or height <= 0 or width * height > MAX_SHEET_PIXELS):
            raise ValueError
        frames = []
        for item in value["frames"]:
            if not frames and item.get("key_frame") != 1:
                raise ValueError
            pts = int(item["best_effort_timestamp"])
            duration = int(item.get("duration", item.get("pkt_duration", 0)))
            if duration < 0 or frames and pts <= frames[-1][0]:
                raise ValueError
            frames.append((pts, duration))
        if not frames:
            raise ValueError
        return frames, rate
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        raise PlatformReadError("stream_frame", "视频帧没有可核验的呈现时间") from None
