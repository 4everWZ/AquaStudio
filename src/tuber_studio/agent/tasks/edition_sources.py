"""Exact owner-visible edition references for private task work and derived results."""

from uuid import UUID

from pydantic import Field

from ...core.comment_lifecycle import comment_withdrawn
from ...core.models import StrictModel, content_hash
from ...core.store import dump
from ...persona.memory.activity_gaps import owner_history_preference


class EditionReference(StrictModel):
    task_id: UUID
    task_revision: int = Field(ge=1, strict=True)
    edition: int = Field(ge=1, strict=True)


def visible_edition(tasks, task_id, coordinate, *, historical=False):
    """Read only this exact edition under the existing owner/role and source contract."""
    if not tasks.header(task_id):
        return None
    edition = tasks.store.one(
        "SELECT * FROM creative_editions WHERE task_id=? AND task_revision=? AND edition=?",
        (task_id, coordinate["task_revision"], coordinate["edition"]),
    )
    if edition and tasks.edition_recallable(task_id, edition["task_revision"], historical=historical):
        return edition
    return None


def bind_edition_reference(tasks, reference):
    if not tasks.identity:
        return None
    preference = owner_history_preference(tasks.store, *tasks.identity.reader())
    if not preference["history_enabled"]:
        return None
    coordinate = reference.model_dump(mode="json")
    edition = visible_edition(tasks, coordinate["task_id"], coordinate)
    if not edition:
        return None
    return coordinate | {"body_hash": content_hash(edition["body"]), "history_revision": preference["history_revision"]}


def read_edition_reference(tasks, binding, *, historical=False):
    """A historical read preference change cannot silently revive this earlier grant."""
    if not tasks.identity:
        return None
    preference = owner_history_preference(tasks.store, *tasks.identity.reader())
    if not preference["history_enabled"] or preference["history_revision"] != binding["history_revision"]:
        return None
    edition = visible_edition(tasks, binding["task_id"], binding, historical=historical)
    return edition if edition and content_hash(edition["body"]) == binding["body_hash"] else None


def _comment_origin(task):
    plan = task.get("plan")
    grant = plan.get("event_grant") if isinstance(plan, dict) else None
    receipt = (grant or {}).get("receipt") or {}
    if not grant or grant.get("kind") != "comment" or receipt.get("account_id") != task["scope"][0]:
        return None
    fields = ("account_id", "resource", "root_id", "comment_id")
    return {key: receipt[key] for key in fields} if all(receipt.get(key) for key in fields) else None


def withdrawn_comment_edition(tasks, task_id, revision):
    origin = tasks.store.get(f"edition_comment_origin:{task_id}:{revision}")
    if origin is None:
        # Older results: use only a retained exact same-version grant, never infer
        # the comment from body text, a URL, another revision or a different account.
        possible = tasks.store.one(
            "SELECT 1 FROM agent_tasks WHERE id=? AND revision=? AND status='completed' "
            "AND (json_extract(plan,'$.event_grant.kind')='comment' OR json_extract(plan,'$._task_archive')=1)",
            (task_id, revision),
        )
        if possible and (task := tasks.current(task_id)) and task["revision"] == revision:
            origin = _comment_origin(task)
    return bool(origin and comment_withdrawn(tasks.store, origin["account_id"], origin["resource"],
                                             origin["root_id"], origin["comment_id"]))


def edition_sources_available(tasks, task_id, revision, *, historical=False):
    if not historical and withdrawn_comment_edition(tasks, task_id, revision):
        return False
    recall = tasks.store.get(f"edition_recall_sources:{task_id}:{revision}")
    if recall:
        if not tasks.validate_recall_read:
            return False
        try:
            tasks.validate_recall_read(recall)
        except ValueError:
            return False
    binding = tasks.store.get(f"edition_event_reference:{task_id}:{revision}")
    return not binding or bool(read_edition_reference(tasks, binding, historical=historical))


def record_edition_sources(database, task, steps):
    recalled = [s["result"] for s in steps if s["tool"] == "recall_memory"
                and (s.get("result") or {}).get("recall_scope")]
    if recalled:
        refs = recalled[-1] | {"items": [item for result in recalled for item in result["items"]]}
        database.execute("INSERT OR IGNORE INTO kv VALUES(?,?)",
                         (f"edition_recall_sources:{task['id']}:{task['revision']}", dump(refs)))
    if origin := _comment_origin(task):
        database.execute("INSERT OR IGNORE INTO kv VALUES(?,?)",
                         (f"edition_comment_origin:{task['id']}:{task['revision']}", dump(origin)))
    plan = task.get("plan")
    binding = (plan.get("event_grant") or {}).get("prior_artifact") if isinstance(plan, dict) else None
    if binding:
        database.execute("INSERT OR IGNORE INTO kv VALUES(?,?)",
                         (f"edition_event_reference:{task['id']}:{task['revision']}", dump(binding)))
