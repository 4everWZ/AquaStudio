"""Visibility of saved memories whose original audience cannot be established."""

import json
import time

from . import facts
from .daily.visibility import row_withdrawn
from .live_receipts import private_live_memory_ids
from .sources import has_table, memory_transaction

PRIVATE_SESSION_SOURCE = "direct_message"


def _private_saved_rows(store):
    rows = store.all("SELECT id,character_id,created_at FROM memories WHERE source=?", (PRIVATE_SESSION_SOURCE,))
    if has_table(store.db, "grounded_memory"):
        rows.extend(store.all(
            "SELECT m.id,m.character_id,m.created_at FROM memories m JOIN grounded_memory g "
            "ON m.source_key='mig:gm:'||g.id WHERE g.scope GLOB 'dm:*'"
        ))
    return rows


def install_saved_visibility(store):
    """Retain original rows and a durable quarantine marker across edits and restarts.

    Old model writes and dreaming used saved public memory as input without an
    input revision list. In affected roles, isolate those historical outputs
    from the first possible exposure until this migration. Manual memories and
    independent authoritative public receipts remain available.
    """
    with memory_transaction(store.db):
        store.db.execute("CREATE TABLE IF NOT EXISTS saved_memory_quarantine("
                         "memory_id TEXT PRIMARY KEY, reason TEXT NOT NULL, recorded_at REAL NOT NULL, "
                         "character_id TEXT NOT NULL, source_created_at REAL NOT NULL)")
        cutoff = store.get("saved_memory_privacy_migration_at")
        if cutoff is None:
            cutoff = time.time()
            store.db.execute("INSERT INTO kv(key,value) VALUES(?,?)", ("saved_memory_privacy_migration_at", str(cutoff)))
        for root in _private_saved_rows(store):
            store.db.execute("INSERT OR IGNORE INTO saved_memory_quarantine VALUES(?,?,?,?,?)",
                             (root["id"], "private_session_source", cutoff, root["character_id"], root["created_at"]))
        for root in store.all("SELECT character_id, MIN(source_created_at) AS created_at "
                              "FROM saved_memory_quarantine WHERE reason='private_session_source' GROUP BY character_id"):
            store.db.execute(
                "INSERT OR IGNORE INTO saved_memory_quarantine "
                "SELECT id,'unverified_private_session_dependency',?,character_id,created_at FROM memories "
                "WHERE scope='public' AND (?='' OR character_id IN (? ,'')) "
                "AND updated_at BETWEEN ? AND ? "
                "AND source IN ('dreaming','video_browsing','comment_reply','dynamic_post','dynamic_memory_proposal')",
                (cutoff, root["character_id"], root["character_id"], root["created_at"], cutoff),
            )


def quarantined_saved_ids(store):
    """A private source imported from an old backup is restricted even before migration."""
    excluded = {row["id"] for row in _private_saved_rows(store)} if has_table(store.db, "memories") else set()
    if has_table(store.db, "saved_memory_quarantine"):
        excluded.update(row["memory_id"] for row in store.all("SELECT memory_id FROM saved_memory_quarantine"))
    return excluded


def unavailable_legacy_highlights(store, scope, *, account_id=None, native_only=False):
    excluded = set()
    if has_table(store.db, "daily_highlights") and has_table(store.db, "memories"):
        # This migration copied text but retained the original daily row ID.
        # Derive visibility from the source rather than mutating the copy.
        for row in store.all(
            "SELECT h.*,m.id AS saved_id FROM memories m JOIN daily_highlights h "
            "ON m.source_key='mig:dh:'||h.id WHERE m.source='legacy_daily_highlights' AND m.scope=?",
            (scope,),
        ):
            try:
                proof = json.loads(row.get("source_evidence") or "{}")
            except (TypeError, ValueError):
                proof = {}
            proof = proof if isinstance(proof, dict) else {}
            bound = proof.get("operation_account_id")
            if ((not native_only and bound and account_id and str(bound) != str(account_id))
                    or row_withdrawn(store, account_id, row, proof)):
                excluded.add(row["saved_id"])
    return excluded


def native_withdrawn_saved_ids(store, scope, *, account_id=None):
    return facts.native_withdrawn_ids(store) | unavailable_legacy_highlights(
        store, scope, account_id=account_id, native_only=True,
    )


def unavailable_saved_ids(store, scope, *, account_id=None):
    excluded = (quarantined_saved_ids(store) | facts.unavailable(store)
                | unavailable_legacy_highlights(store, scope, account_id=account_id))
    if scope == "public":
        excluded.update(private_live_memory_ids(store))
    return excluded


def public_saved_source_current(store, memory_id, character_id, text, *, account_id=None):
    """Revalidate a concrete dependency without exposing quarantined content."""
    if memory_id in unavailable_saved_ids(store, "public", account_id=account_id):
        return False
    row = store.one("SELECT content FROM memories WHERE id=? AND scope='public' AND active=1 "
                    "AND (character_id=? OR character_id='')", (memory_id, character_id))
    return bool(row and row["content"] == text)


def legacy_private_exposure(store, character_id, observed_at):
    cutoff = store.get("saved_memory_privacy_migration_at")
    if cutoff is None or observed_at > cutoff:
        return False
    if not has_table(store.db, "saved_memory_quarantine"):
        return False
    return bool(store.one("SELECT 1 FROM saved_memory_quarantine WHERE reason='private_session_source' "
                          "AND character_id IN ('',?) AND source_created_at<=? LIMIT 1", (character_id, observed_at)))
