"""Canonical interaction labels shared by gallery persistence and retrieval."""

import re

from pydantic import Field, field_validator

from ...core.models import StrictModel


class MemeInteractionLabels(StrictModel):
    action_description: str = Field(default="", max_length=200)
    emotion_progression: str = Field(default="", max_length=200)
    interaction_direction: str = Field(default="", max_length=200)
    relationship_context: str = Field(default="", max_length=200)

    action_group: str = Field(default="", max_length=200)
    meme_reference: str = Field(default="", max_length=200)
    avoid_context: str = Field(default="", max_length=200)
    standalone_response: str = Field(default="", max_length=200)

    @field_validator("standalone_response")
    @classmethod
    def standalone_choice(cls, value):
        if value not in ("", "yes", "no", "unknown"):
            raise ValueError("独立表达填写 yes、no 或 unknown")
        return value

    @field_validator("action_description", "emotion_progression", "interaction_direction", "relationship_context",
                     "action_group", "meme_reference", "avoid_context")
    @classmethod
    def normalize_interaction(cls, value):
        if re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError("互动标签不能包含控制字符")
        return value.strip()


INTERACTION_LABEL_FIELDS = frozenset(MemeInteractionLabels.model_fields)
