'''Shared stored identifiers, evidence filtering and preparation outcomes.'''

import asyncio
import re

VIDEO_ID = re.compile(r"BV[0-9A-Za-z]{10}")
COMMENT_ID = re.compile(r"[1-9][0-9]{0,19}")
UID = re.compile(r"[1-9][0-9]{0,19}")


CREDIT = re.compile(r"^(?:字幕(?:制作|提供|来源|组|by)|(?:翻译|听译|校对|时间轴|轴师|字幕员)[:：\s])", re.I)


def _positive_id(value) -> str:
    value = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError("平台返回的标识无效")
    return value


class PublishCancelled(ValueError):
    """A synchronous final authorization check cancelled a not-yet-sent write."""


class PublishPreparationFailed(ValueError):
    """Image preparation failed before a dynamic creation POST was attempted."""


class PublishPreparationCancelled(asyncio.CancelledError):
    """Cancellation before the final creation request, safe to review again."""


class MessagePreparationCancelled(asyncio.CancelledError):
    """No final message submission occurred; the reviewed draft can be retained."""


class CommentMaterialError(ValueError):
    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


MAX_ATTACHMENTS = 3
MAX_COMMENT_MATERIAL_SECONDS = 30
