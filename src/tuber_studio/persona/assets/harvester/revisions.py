"""Track complete upstream snapshots and withdraw only exact source-bound assets."""

from __future__ import annotations

import json
import re

from ..meme_labels import INTERACTION_LABEL_FIELDS
from ..meme_policy import has_license
from .dispatch import candidate_data


def qualified_source(sub, candidate):
    """A downloaded item cannot widen an owner-approved source's actual license."""
    return (
        sub["auto_approve"]
        and has_license(sub["license_name"])
        and bool(candidate.author)
        and candidate.extra.get("author_declared") is True
        and bool(candidate.license_url)
        and candidate.license_name.strip().casefold() == sub["license_name"].strip().casefold()
        and bool(sub["license_url"])
        and candidate.license_url == sub["license_url"]
        and (not sub["source_author"] or candidate.author.strip() == sub["source_author"].strip())
        and bool(
            re.fullmatch(r"[a-fA-F0-9]{64}", str(candidate.extra.get("declared_sha256") or ""))
            or re.fullmatch(r"[a-fA-F0-9]{40}", str(candidate.extra.get("declared_git_blob_sha") or ""))
        )
    )


def complete_labels(labels):
    return bool(
        labels.tags
        and labels.description
        and labels.usage_triggers
        and all(getattr(labels, field) for field in INTERACTION_LABEL_FIELDS)
    )


def member(store, source_id, key):
    return store.one("SELECT * FROM meme_source_items WHERE source_id=? AND item_key=?", (source_id, key))


def bind_result(harvester, source_id, evidence, outcome, asset_id=""):
    if not source_id or not evidence.source_item:
        return
    harvester.store.execute(
        "UPDATE meme_source_items SET outcome=?,asset_id=CASE WHEN ?<>'' THEN ? ELSE asset_id END "
        "WHERE source_id=? AND item_key=? AND revision=?",
        (outcome, asset_id, asset_id, source_id, evidence.source_item, evidence.source_revision),
    )


def apply_snapshot(harvester, source_id, snapshot, *, candidates=(), sub=None):
    """Only a complete validated snapshot can withdraw members. No global source regrant."""
    store = harvester.store
    if any(not key or not value or len(key) > 2048 or len(value) > 200 for key, value in snapshot.items()):
        raise ValueError("来源逐项修订记录无效")
    old = {
        row["item_key"]: row
        for row in store.all("SELECT * FROM meme_source_items WHERE source_id=?", (source_id,))
    }
    withdrawn = set(old) - set(snapshot)
    changed = {key for key in old.keys() & snapshot.keys() if old[key]["revision"] != snapshot[key]}
    proposed = {c.extra.get("source_item"): c for c in candidates}
    retained = set()
    for key in changed:
        asset_id = old[key]["asset_id"]
        candidate = proposed.get(key)
        if not asset_id or candidate is None:
            continue
        recorded = harvester.catalog.source_revision_record(asset_id, source_id)
        if not recorded:
            continue
        # Metadata/label revisions do not revoke a still-identical, explicitly
        # admitted original. Any actual bytes/author/license withdrawal does.
        incoming = candidate_data(candidate)
        original = json.loads(recorded["source"])
        if (
            candidate.extra.get("declared_sha256") == recorded["sha256"]
            and json.loads(recorded["license"]) == incoming["license"]
            and original.get("author") == incoming["source"]["author"]
            and original.get("author_id", "") == incoming["source"]["author_id"]
            and not (
                incoming["usage_scope"] == "interaction_only" and recorded["usage_scope"] == "all_channels"
            )
            and (not sub or not sub["auto_approve"] or qualified_source(sub, candidate))
        ):
            retained.add(key)
    stale = withdrawn | (changed - retained)
    assets = {old[key]["asset_id"] for key in stale if old[key]["asset_id"]}
    queue_blobs = []
    with store._lock, store.db:
        revoked = harvester.catalog.revoke_source(source_id, asset_ids=assets) if assets else 0
        # Obsolete async candidates cannot reappear from stale cached bytes.
        for row in store.all(
            "SELECT queue_id,cached_blob,options FROM meme_harvest_queue WHERE subscription_id=?",
            (source_id,),
        ):
            evidence = json.loads(row["options"] or "{}").get("evidence", {})
            if evidence.get("source_item") in stale:
                queue_blobs.append(row["cached_blob"])
                store.db.execute("DELETE FROM meme_harvest_queue WHERE queue_id=?", (row["queue_id"],))
        for row in store.all(
            "SELECT item_id,evidence FROM meme_inbox WHERE subscription_id=? AND status='pending'",
            (source_id,),
        ):
            if json.loads(row["evidence"] or "{}").get("source_item") in stale:
                store.db.execute(
                    "UPDATE meme_inbox SET status='withdrawn',review_reason='来源修订已变化或撤回，不可再核准' WHERE item_id=?",
                    (row["item_id"],),
                )
        for key in stale:
            store.db.execute(
                "DELETE FROM meme_source_items WHERE source_id=? AND item_key=?", (source_id, key)
            )
        for key in retained:
            store.db.execute(
                "UPDATE meme_source_items SET revision=? WHERE source_id=? AND item_key=?",
                (snapshot[key], source_id, key),
            )
        for key, revision in snapshot.items():
            if key not in old or key in stale:
                store.db.execute(
                    "INSERT INTO meme_source_items(source_id,item_key,revision) VALUES(?,?,?)",
                    (source_id, key, revision),
                )
    for blob in queue_blobs:
        harvester._remove_pending_blob(blob)
    return {
        "added": len(set(snapshot) - set(old)),
        "changed": len(changed),
        "withdrawn": len(withdrawn),
        "revoked_assets": revoked,
    }


def summarize_source_revisions(sources):
    """Project the same measured revision receipt for API and Agent callers."""
    delta_keys = ("added", "changed", "withdrawn", "revoked_assets")
    deltas = [s["revision_delta"] for s in sources if s.get("revision_delta")]
    result = {}
    if deltas:
        result["revision_delta"] = {key: sum(d.get(key, 0) for d in deltas) for key in delta_keys}
    if any("permission_unverified" in s for s in sources):
        result["permission_unverified"] = sum(s.get("permission_unverified", 0) for s in sources)
    return result
