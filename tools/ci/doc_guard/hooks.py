"""Codex hook adapter. Only trusted policy names and a commit id enter the model context."""

import hashlib
import re
import secrets
import time
from dataclasses import asdict

from .checks import POLICY
from .review import Snapshot, cache, confirmed, load, route, save, session_file


def output(event, skills):
    if not skills:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": "按改动匹配技能 "
            + " ".join("$" + s for s in skills)
            + "。按实际任务读取已安装的技能，匹配不授予部署、巡检或发送权限。",
        }
    }


def hook(root, payload):
    event = payload.get("hook_event_name")
    session = payload.get("session_id")
    if event not in {"UserPromptSubmit", "PostToolUse", "Stop"} or not session or payload.get("agent_id"):
        return {}
    folder = cache(root)
    pointer = session_file(folder, session)
    turn = hashlib.sha256(payload["turn_id"].encode()).hexdigest() if payload.get("turn_id") else None
    active = load(pointer)
    task = active.get("task")
    if task and not re.fullmatch(r"[0-9a-f]{20}", task):
        raise ValueError("Invalid active review task.")
    data = load(folder / (task + ".task")) if task else {}
    if event == "UserPromptSubmit":
        for stale in folder.iterdir():
            if stale.suffix not in {".turn", ".task", ".review"}:
                continue
            try:
                if stale.stat().st_mtime < time.time() - 7 * 86400:
                    stale.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
        if not data or data.get("done") or active.get("turn") != turn:
            task = secrets.token_hex(10)
            data = {"start": asdict(Snapshot.capture(root)), "notified": []}
        # The pointer is only advanced by prompts. A concurrent Stop can finish only its own task.
        path = folder / (task + ".task")
        # Only explicit repository paths. Do not classify natural language or persist the prompt.
        prompt = payload.get("prompt", "").replace("\\", "/").replace(root.as_posix() + "/", "")
        mentioned = re.findall(r"[a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+", prompt)
        skills, _ = route([p.removeprefix("./") for p in mentioned if "/" in p or (root / p).is_file()])
        new = sorted(set(skills) - set(data["notified"]))
        save(path, data | {"notified": data["notified"] + new})
        save(pointer, {"task": task, "turn": turn})
        return output(event, new)
    if not data or data.get("done") or active.get("turn") != turn or payload.get("stop_hook_active"):
        return {}
    path = folder / (task + ".task")
    initial = Snapshot(**data["start"])
    final = Snapshot.capture(root)
    skills, _ = route(final.since(root, initial))
    if event == "PostToolUse":
        new = sorted(set(skills) - set(data["notified"]))
        if new:
            save(path, data | {"notified": data["notified"] + new})
        return output(event, new)
    save(path, {"done": True})
    if not skills or confirmed(root, initial, final, task):
        return {}
    return {
        "decision": "block",
        "reason": "本轮有尚未复核的改动。请由主 Agent 按 $"
        + POLICY["review"]["skill"]
        + f" 运行 uv run --locked python -m tools.ci.doc_guard review --base {initial.head} --task {task}，"
        "核对最终差异和验收证据后按输出确认。保留他人修改，无法确认时报告缺口。",
    }
