"""Task planning contracts shared by the model, tools and durable execution."""

import operator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_STEPS = 8


class TaskDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["tool", "finish", "ask"]
    tool: str = ""
    arguments: dict = Field(default_factory=dict)
    message: str = Field(default="", max_length=12000)


class ReceiptCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    path: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_.]*$", max_length=128)
    operator: Literal["eq", "ne", "gt", "ge", "lt", "le", "exists", "missing"]
    value: str | int | float | bool | None = None

    def evaluate(self, steps):
        result = next((step["result"] for step in reversed(steps)
                       if step["tool"] == self.tool and "result" in step), None)
        if result is None:
            return None
        for key in self.path.split("."):
            if not isinstance(result, dict) or key not in result:
                return True if self.operator == "missing" else False if self.operator == "exists" else None
            result = result[key]
        if self.operator in {"exists", "missing"}:
            return self.operator == "exists"
        if self.operator in {"eq", "ne"}:
            equal = type(result) is type(self.value) and result == self.value
            return equal if self.operator == "eq" else not equal
        if type(result) not in {int, float} or type(self.value) not in {int, float}:
            return None
        return {"gt": operator.gt, "ge": operator.ge, "lt": operator.lt, "le": operator.le}[self.operator](
            result, self.value,
        )


class PlannedStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    condition: ReceiptCondition | None = None


class TaskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[PlannedStep] = Field(max_length=MAX_STEPS)
    question: str = Field(default="", max_length=1000)
