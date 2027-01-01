"""Current owner-bound companion projection of persistent root tasks and unread attention."""

from ...core.store import dump


def companion_activity(tasks):
    scope = tasks.scope()
    rows = tasks.store.all(
        "SELECT t.id,t.goal,t.revision,t.status,a.updated AS attention,"
        "CASE WHEN t.status='completed' THEN json_extract(t.plan,'$.backend') IS NOT 'responses' END AS verify "
        "FROM agent_tasks t LEFT JOIN creative_attention a ON a.task_id=t.id "
        "WHERE t.scope=? AND NOT EXISTS (SELECT 1 FROM agent_subagents s WHERE s.id=t.id) "
        "AND (t.status IN ('queued','scheduled','running','waiting','awaiting_approval','needs_input','paused') "
        "OR a.task_id IS NOT NULL) "
        "ORDER BY CASE WHEN a.task_id IS NOT NULL THEN 0 ELSE 1 END,t.updated DESC,t.rowid DESC LIMIT 50",
        (dump(scope),),
    )
    current = []
    for row in rows:
        if row.pop("verify") and (task := tasks.current(row["id"])):
            row["status"] = tasks.view(task)["status"]
        row["goal"] = " ".join(row["goal"].split())[:100]
        row["attention"] = row["attention"] is not None
        current.append(row)
    return {"account_id": scope[0], "character_id": scope[1], "character_version": scope[2], "tasks": current}
