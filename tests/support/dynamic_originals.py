"""Isolated dynamic drafts with real encoded image bytes."""

import io
import json
import time
from uuid import uuid4

from PIL import Image, ImageDraw


def picture(format="PNG", color="navy"):
    image = Image.new("RGB", (120, 140), color)
    ImageDraw.Draw(image).ellipse((15, 30, 85, 110), fill="orange")
    out = io.BytesIO()
    image.save(out, format=format)
    return out.getvalue()


def draft(rt, text="今天在家画画", account="100"):
    source = [{"id": uuid4().hex, "type": "operator_topic", "text": text}]
    sources = json.dumps(source)
    key = rt.store.execute("INSERT INTO dynamic_decisions(sources) VALUES(?)", (sources,)).lastrowid
    return rt.store.execute(
        "INSERT INTO dynamic_posts(decision_id,account_id,character_id,character_version,status,"
        "content,manual,sources,updated_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (key, account, rt.character["id"], rt.character["version"], "pending_review",
         text, 1, sources, time.time(), time.time()),
    ).lastrowid
