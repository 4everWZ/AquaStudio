"""Inbox floor and comment leases held while preparing a response."""


def _claims_manager(browsing):
    ops = getattr(browsing, "operations", None)
    return getattr(ops, "claims", None) if ops is not None else None


def _resource_ids_for_event(event, thread=None) -> tuple[str, list[str]]:
    target = (thread or {}).get("target") or {}
    resource_type = str(
        (thread or {}).get("resource_type")
        or target.get("resource_type")
        or event.get("resource_type")
        or ("video" if (event.get("bvid") or target.get("bvid")) else "dynamic")
    )
    candidates = [
        event.get("bvid"),
        event.get("oid"),
        target.get("bvid"),
        target.get("oid"),
    ]
    ids = list(dict.fromkeys(str(v) for v in candidates if v not in (None, "")))
    return resource_type, ids


def _acquire_inbox_claims(browsing, row, event, *, thread=None):
    """Acquire atomic Inbox floor leases + comment claims (preempting any uncommitted Discovery lease)."""
    claims = _claims_manager(browsing)
    if claims is None:
        return []
    account_id = str(row["account_id"])
    character_id = str(row["character_id"])
    target = (thread or {}).get("target") or {}
    source = (thread or {}).get("source") or {}
    comment_id = str(source.get("comment_id") or event.get("comment_id") or target.get("parent") or "")
    root_id = str(target.get("root") or event.get("root") or comment_id)
    if root_id == "0":
        root_id = comment_id
    if not comment_id or not root_id:
        return []
    resource_type, resource_ids = _resource_ids_for_event(event, thread)
    handles = []
    for rid in resource_ids:
        floor = claims.acquire_floor_lease(
            account_id=account_id,
            character_id=character_id,
            resource_type=resource_type,
            resource_id=rid,
            root_id=root_id,
            owner_pipeline="inbox",
            ttl_seconds=240.0,
        )
        if floor["acquired"]:
            handles.append((claims, floor["claim_key"], floor["lease_token"]))
        comment = claims.claim_comment(
            account_id=account_id,
            character_id=character_id,
            resource_type=resource_type,
            resource_id=rid,
            root_id=root_id,
            target_comment_id=comment_id,
            owner_pipeline="inbox",
            ttl_seconds=180.0,
        )
        if comment["acquired"]:
            handles.append((claims, comment["claim_key"], comment["lease_token"]))
        elif floor["acquired"] and comment.get("reason") != "inbox_floor_active":
            _release_inbox_claims(handles)
            return False
    return handles


def _release_inbox_claims(handles) -> None:
    if not handles or handles is False:
        return
    for claims, claim_key, lease_token in reversed(handles):
        claims.release(claim_key, lease_token=lease_token)
