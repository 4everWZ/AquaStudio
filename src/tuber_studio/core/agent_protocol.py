"""AquaStudio Agent Protocol v1. Wire projections carry references, never tool inputs or grants."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from .models import StrictModel

AGENT_PROTOCOL_VERSION = 1


class AgentExecution(StrictModel):
    protocol_version: Literal[1] = AGENT_PROTOCOL_VERSION
    execution_id: str = Field(min_length=1)
    kind: Literal["message", "task", "subagent"]
    status: str = Field(min_length=1)
    revision: int = Field(ge=0)
    parent_id: str | None = None
    parent_revision: int | None = None


class AgentEvent(StrictModel):
    execution: AgentExecution
    sequence: int = Field(ge=1)
    name: str = Field(min_length=1)


class ExecutionStream:
    """Per-response event order. Resume from durable execution state, not a transport counter."""

    def __init__(self, identity: str):
        self.identity = identity
        self.sequence = 0
        self.terminal = False

    def next(self, name: str) -> AgentEvent:
        if self.terminal:
            raise ValueError("execution stream already closed")
        self.sequence += 1
        self.terminal = name in {"done", "error"}
        state = {"done": "completed", "error": "failed"}.get(name, "queued" if self.sequence == 1 else "running")
        return AgentEvent(execution=AgentExecution(kind="message", execution_id=self.identity,
                          revision=1, status=state), name=name, sequence=self.sequence)


class StepReceipt(StrictModel):
    step_id: str
    tool: str
    disposition: Literal["returned", "error", "waiting", "reconcile", "pending"]

    @classmethod
    def project(cls, step):
        checkpoint = step.get("checkpoint") or {}
        if "result" in step:
            state = "error" if (step["result"] or {}).get("error") else "returned"
        elif checkpoint.get("submission_started") or checkpoint.get("status") == "needs_reconciliation":
            state = "reconcile"
        else:
            state = "waiting" if checkpoint else "pending"
        return cls(step_id=step["id"], tool=step["tool"], disposition=state)


class ArtifactReference(StrictModel):
    task_id: str
    revision: int = Field(ge=0)


class TaskProtocolView(StrictModel):
    execution: AgentExecution
    steps: list[StepReceipt]
    artifact: ArtifactReference | None = None


def task_protocol(view, artifact=None):
    """Consume the domain's already-authorized view, including any withdrawal filtering."""
    parent = view.get("parent_task") or {}
    execution = AgentExecution(execution_id=view["id"], kind="subagent" if parent else "task",
                               status=view["status"], revision=view["revision"],
                               parent_id=parent.get("id"), parent_revision=parent.get("revision"))
    receipts = [StepReceipt.project(step) for step in view["steps"]
                if step.get("revision") == view["revision"] and step.get("id")]
    ref = ArtifactReference(task_id=view["id"], revision=artifact["task_revision"]) if artifact else None
    return TaskProtocolView(execution=execution, steps=receipts, artifact=ref).model_dump(mode="json")


@dataclass(frozen=True)
class ToolRequest:
    id: str
    goal: str
    scope: list
    checkpoint: dict | None
    approval: dict | None
    receipts: tuple[dict, ...] = ()
    video_grant: dict | None = None
    research_day: dict | None = None


@dataclass(frozen=True)
class ToolWait:
    checkpoint: dict
    delay: float


@dataclass(frozen=True)
class Tool:
    description: str
    arguments: type[BaseModel]
    run: Callable[[ToolRequest, BaseModel], Awaitable[dict | ToolWait]]
    # Stops can be replayed after interruption. Look up the same domain operation by its step ID.
    stop: Callable[[str, dict], Awaitable[dict | None]] | None = None
    review: Callable[[BaseModel], dict] | None = None
    parallel_read: bool = False
    reusable: bool = False
    own_deadline: bool = False
    responses_only: bool = False
    accepts_goal: Callable[[str, BaseModel], bool] | None = None
    checkpoint_submission: bool = False
    foreground_read: bool = False
    select_approval: Callable[[dict, list[int] | None], tuple[dict, bool]] | None = None
    fixed_only: bool = False
    public_subagent_read: bool = False

    async def invoke(self, request, arguments):
        async with asyncio.timeout(None if self.own_deadline else 20):
            if not isinstance(arguments, self.arguments):
                raise TypeError("tool arguments do not match the registered model")
            result = await self.run(request, arguments)
            if isinstance(result, ToolWait):
                if not isinstance(result.checkpoint, dict) or not math.isfinite(result.delay) or result.delay < 0:
                    raise ValueError("invalid tool checkpoint")
            elif not isinstance(result, dict):
                raise TypeError("tool must return a receipt or checkpoint")
            return result
