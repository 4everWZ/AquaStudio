import pytest

from tuber_studio.core.agent_protocol import ExecutionStream, Tool, ToolRequest, ToolWait, task_protocol
from tuber_studio.core.models import StrictModel


def test_order_and_parent_bound_receipts():
    stream = ExecutionStream("one")
    assert [stream.next(name).sequence for name in ("stage", "delta", "tool_activity", "done")] == [1, 2, 3, 4]
    with pytest.raises(ValueError):
        stream.next("done")
    view = task_protocol({"parent_task": {"id": "parent", "revision": 1}, "status": "waiting",
                          "id": "child", "revision": 2, "steps": [
                              {"id": "old", "revision": 1, "result": {"secret": True}},
                              {"id": "new", "revision": 2, "tool": "send", "checkpoint": {"submission_started": True}},
                          ]})
    assert view["execution"]["parent_id"] == "parent"
    assert view["steps"] == [{"step_id": "new", "tool": "send", "disposition": "reconcile"}]
    assert "secret" not in str(view)


async def test_contract_rejects_bad_checkpoint_and_invalid_receipts():
    class Args(StrictModel):
        pass

    request = ToolRequest("one", "read", [], None, None)
    for value in (None, "done", ToolWait({}, -1), ToolWait({}, float("nan"))):
        async def run(*_, result=value):
            return result
        with pytest.raises((TypeError, ValueError)):
            await Tool("read", Args, run).invoke(request, Args())
