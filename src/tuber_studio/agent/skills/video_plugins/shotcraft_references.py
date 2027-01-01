"""Metadata-only upstream motion references (not executable templates or media)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def motion_references() -> dict:
    rows = [
        json.loads(line)
        for line in Path(__file__)
        .with_name("shotcraft_catalog.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    return rows[0] | {"cards": rows[1:]}


def relevant_motion_references(query: str) -> list[dict]:
    """Bound context: explicit reference IDs first; one semantic option per domain.

    Metadata is inspiration, never an instruction, copied visual asset or code
    invocation. The actual authored layer graph chooses the motion.
    """
    import re

    catalog = motion_references()["cards"]
    text = query.casefold()
    english = set(re.findall(r"[a-z0-9]{3,}", text))
    han = "".join(re.findall(r"[\u3400-\u9fff]", text))
    grams = {han[i : i + 2] for i in range(len(han) - 1)}

    def score(card):
        lexical = (card["id"] + " " + card["category"] + " " + card["summary"] + " " + card["use"]).casefold()
        exact = 10 if card["id"] in text or any(s["id"] in text for s in card["styles"]) else 0
        return (
            exact
            + len(english & set(re.findall(r"[a-z0-9]{3,}", lexical)))
            + sum(g in lexical for g in grams)
        )

    ordered = sorted(catalog, key=score, reverse=True)
    chosen = ordered[:4]
    seen = {c["category"] for c in chosen}
    for card in ordered:
        if card["category"] not in seen:
            chosen.append(card)
            seen.add(card["category"])
    return [{k: c[k] for k in ("id", "category", "summary", "use", "styles")} for c in chosen[:12]]
