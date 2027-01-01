"""Recorded vector composition for private picture delivery acceptance; never contains rendered image bytes."""

import json
from pathlib import Path


class LocalComposition:
    """Recorded brush plan replaces only the text model, not image generation, receipts or image bytes."""
    config = {"base_url":"http://127.0.0.1:12345/v1"}

    def __init__(self):
        self.requests = []

    async def generate_json(self, messages, schema, *, max_tokens, enable_thinking=None):
        assert max_tokens == 4000 and enable_thinking is False
        self.requests.append(json.loads(messages[-1]["content"])["request"])
        fixture = Path(__file__).parents[1] / "fixtures" / "drawing" / "evening-inlet.json"
        return json.loads(fixture.read_text(encoding="utf-8"))
