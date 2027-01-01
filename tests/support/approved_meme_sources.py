"""Attributed original assets shared by revision and gallery browser tests."""

import hashlib
from pathlib import Path

LICENSE = "https://github.com/lmy414/ai-girl-stickers/issues/32"
BASE = Path(__file__).parents[2] / "assets/whale/memes"
REV = "d1f355f10d641a5760e849440d0913e5f42bbec6"


def authentic(file, index, title, action, emotion, tags, standalone="yes"):
    raw = (BASE / file).read_bytes()
    entry = {
        "id": str(index),
        "path": file,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "source": f"https://github.com/lmy414/ai-girl-stickers/blob/{REV}/dist/submissions/originals/deepseek/issue-32-{index:03}.webp",
        "revision": REV,
        "author": "1cyberlangke1",
        "license": {"name": "CC0 1.0", "url": LICENSE},
        "usage_scope": "interaction_only",
        "title": title,
        "emotions": [emotion],
        "tags": tags,
        "description": action,
        "usage_triggers": tags,
        "meme_style": "chibi_reaction",
        "action_description": action,
        "emotion_progression": "静态表达：" + title,
        "interaction_direction": "图中主体表达给画外对话者",
        "relationship_context": "熟悉的人轻松聊天",
        "action_group": title,
        "meme_reference": "无特定梗",
        "avoid_context": "严肃求助、危机和事实回复",
        "standalone_response": standalone,
    }
    return entry, raw
