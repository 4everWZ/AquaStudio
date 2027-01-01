"""Dates of completed domain activity and authorized prior contact, without private excerpts."""

from datetime import datetime

from ...core.models import content_hash
from ...core.time import _parse_unix_ts, format_relative_elapsed, safe_zone

LONG_GAP_SECONDS = 86400


def owner_history_preference(store, owner_id, character_id, enabled=None):
    key = "owner_chat_history:" + content_hash([owner_id, character_id])
    value = store.get(key, {"history_enabled": True, "history_revision": 0})
    if enabled is not None and value["history_enabled"] != enabled:
        value = {"history_enabled": enabled, "history_revision": value["history_revision"] + 1}
        store.set(key, value)
    return value


def owner_conversation_key(owner_id, character_id):
    return f"operator_conversation:{owner_id}:{character_id}"


def long_gap(timestamp, *, now, timezone="Asia/Taipei"):
    previous, current = _parse_unix_ts(timestamp), _parse_unix_ts(now)
    if previous is None or current is None or current - previous < LONG_GAP_SECONDS:
        return ""
    return format_relative_elapsed(previous, now=current, tz_name=timezone, include_hm=False)


def _activity_queries(store, public_only):
    # Both the time clock and return events use the same verified public activity evidence.
    if store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='browsing_rounds'"):
        yield (
            "SELECT updated_at AS at FROM browsing_rounds WHERE account_id=? AND character_id=? "
            "AND character_version=? AND updated_at<=? AND preview=0 AND status IN ('completed','partial') "
            "AND COALESCE(source_pipeline,'discovery')!='manual' AND json_valid(config) AND json_valid(metrics) "
            "AND COALESCE(json_extract(config,'$.full_video'),0)=0 "
            "AND (COALESCE(json_extract(metrics,'$.viewed'),0)>0 OR COALESCE(json_extract(metrics,'$.prepared'),0)>0)"
            + (" AND source_pipeline='discovery'" if public_only else "")
        )
    if store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dynamic_posts'"):
        yield (
            "SELECT published_at AS at FROM dynamic_posts WHERE account_id=? AND character_id=? "
            "AND character_version=? AND published_at<=? AND manual=0 AND status='published' "
            "AND json_valid(receipt) AND COALESCE(CAST(json_extract(receipt,'$.dynamic_id') AS TEXT),'')!=''"
        )
    if store.one("SELECT 1 FROM sqlite_master WHERE type='view' AND name='operation_write_attempts'"):
        yield (
            "SELECT started_at AS at FROM operation_write_attempts WHERE account_id=? AND character_id=? "
            "AND character_version=? AND started_at<=? AND automatic=1 AND resolved_status='published'"
            + (" AND channel IN ('comments','dynamics','browsing','video_publish','articles','article_publish')" if public_only else "")
        )


def latest_autonomous_activity(store, character, account_id, now, *, public_only=False):
    """Observe only completed rounds with recorded work or receipt-backed autonomous writes."""
    scope = (account_id, character["id"], character["version"], now)
    timestamps = [
        _parse_unix_ts(store.one("SELECT MAX(at) AS at FROM (" + sql + ")", scope)["at"])
        for sql in _activity_queries(store, public_only)
    ]
    return max((ts for ts in timestamps if ts is not None), default=None)


def autonomous_return_sources(store, character, account_id, now, *, timezone, bound_ids=()):
    """Derive the most recent verified >24h work interruption from the durable receipts.

    Carry it across windows until its first actual editorial consideration. Bound
    drafts retain source resolution afterwards; no private chat or presumed schedule
    activity is used to infer return.
    """
    if not account_id:
        return []
    queries = list(_activity_queries(store, True))
    if not queries:
        return []
    scope = (account_id, character["id"], character["version"], now)
    rows = store.all(
        "WITH activity AS (" + " UNION ".join(queries) + "), timeline AS ("
        "SELECT at,LAG(at) OVER (ORDER BY at) AS before FROM activity WHERE at IS NOT NULL AND at>0) "
        "SELECT at,before FROM timeline WHERE at-before>=? ORDER BY at DESC",
        (*(scope * len(queries)), LONG_GAP_SECONDS),
    )
    zone, _ = safe_zone(timezone)
    results = []
    bound = set(bound_ids)
    for index, row in enumerate(rows):
        before, returned = row["before"], row["at"]
        identity = "autonomy-return:" + content_hash([account_id, character["id"], character["version"], before, returned])[:32]
        if identity not in bound and (index != 0 or store.get("considered:" + identity)):
            continue
        elapsed = format_relative_elapsed(before, now=returned, tz_name=timezone, include_hm=False)
        local = datetime.fromtimestamp(returned, zone)
        results.append({
            "id": identity, "type": "autonomy_return", "fictional": False, "observed_at": returned,
            "text": f"{local:%Y-%m-%d} 重新出现了有实际记录的自主活动，距此前上一次实际自主活动约 {elapsed}。可以回想这次久别或选择不说；这不是今天刚发生的保证，也不能推断私聊或实际居住状态。",
        })
    return results


def record_return_considered(db, source_id, decision_id):
    # Persist only when an actual editorial decision received the event, not
    # when a quota/closed window prevented evaluation. Bound drafts still resolve.
    if source_id.startswith(("autonomy-return:", "public-life:")):
        db.execute("INSERT OR IGNORE INTO kv(key,value) VALUES(?,?)",
                   ("considered:" + source_id, str(int(decision_id))))


def previous_owner_contact(store, memory, scope, now, *, exclude_request_id=None):
    """Find the last prior contact; the turn being delivered is not its own predecessor."""
    identity = (scope.account_id, scope.character_id, scope.character_version)
    if scope.principal != memory.private_owner or not memory.preference(identity)["enabled"]:
        return None
    preference = owner_history_preference(store, scope.principal, scope.character_id)
    if not preference["history_enabled"] or not store.one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operator_chat_turns'"
    ):
        return None
    conversation = store.get(owner_conversation_key(scope.principal, scope.character_id), scope.character_id)
    row = store.one(
        "SELECT request_id,created_at FROM operator_chat_turns WHERE character_id=? AND character_version=? "
        "AND json_extract(result,'$.account_id')=? AND json_extract(result,'$.owner_source')=? "
        "AND COALESCE(json_extract(result,'$.conversation_id'),character_id)=? "
        "AND json_extract(result,'$.private')=1 AND json_type(result,'$.call_origin') IS NULL "
        "AND length(trim(message))>0 AND COALESCE(json_extract(result,'$.assistant_only'),0)=0 AND created_at<=? "
        "AND (? IS NULL OR request_id<>?) ORDER BY created_at DESC,request_id DESC LIMIT 1",
        (scope.character_id, scope.character_version, scope.account_id, scope.principal, conversation, now,
         exclude_request_id, exclude_request_id),
    )
    if row and _parse_unix_ts(row["created_at"]) and memory.history_turn_available(identity, "turn:" + row["request_id"], scope.principal):
        return {"request_id": row["request_id"], "at": row["created_at"], "conversation": conversation,
                "history_revision": preference["history_revision"]}
    return None


def workbench_life_binding(runtime, character, account):
    """Private metadata for completed ordinary owner turns, not a public source."""
    memory = runtime.daily_memory
    identity = runtime.tasks.identity
    active = identity.binding()
    if (not account or list(active)[:3] != [account, character["id"], character["version"]]
            or identity.principal != memory.private_owner):
        return None
    scope = runtime.relationships.owner_scope(character, account, memory)
    if not scope or scope.principal != memory.private_owner:
        return None
    preference = owner_history_preference(runtime.store, scope.principal, scope.character_id)
    if not preference["history_enabled"]:
        return None
    return content_hash([list(scope), list(active), preference["history_revision"]])


def workbench_life_pairs(runtime, character, account, since, now):
    """Read timestamps of current, explicitly completed owner turns; never their messages."""
    store, memory = runtime.store, runtime.daily_memory
    binding = workbench_life_binding(runtime, character, account)
    if not binding or not store.one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operator_chat_turns'"
    ):
        return []
    owner = memory.private_owner
    identity = (account, character["id"], character["version"])
    conversation = store.get(owner_conversation_key(owner, character["id"]), character["id"])
    rows = store.all(
        "SELECT request_id,created_at AS incoming_at,json_extract(result,'$.workbench_life_reply.completed_at') AS outgoing_at "
        "FROM operator_chat_turns WHERE character_id=? AND character_version=? "
        "AND json_extract(result,'$.account_id')=? AND json_extract(result,'$.owner_source')=? "
        "AND json_extract(result,'$.conversation_id')=? "
        "AND json_extract(result,'$.workbench_life_reply.binding')=? "
        "AND json_extract(result,'$.execution.status')='completed' "
        "AND created_at>=? AND json_extract(result,'$.workbench_life_reply.completed_at')<=?",
        (character["id"], character["version"], account, owner, conversation, binding, since, now),
    )
    return [row for row in rows if memory.history_turn_available(identity, "turn:" + row["request_id"], owner)]
