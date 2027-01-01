"""Current visibility of saved public comment provenance.

Historical rows and receipts remain intact. Project only against native facts
bound to the reading account and exact work/root/comment identifiers.
"""
from __future__ import annotations

import json
import re

from ....core.comment_lifecycle import withdrawal_keys, withdrawn_in
from .models import _PUBLIC_MEMORY_SOURCE, contains_memory_credential


def comment_reference_withdrawn(store, account, resource, comment, root=None, *, keys=None):
    if not resource or not comment or not str(comment).isdigit():
        return False
    comment = str(comment)
    account = str(account or "")
    keys = withdrawal_keys(store, account) if keys is None else keys
    if not keys:
        return False
    if root and str(root) != "0":
        root = str(root)
        if account:
            return withdrawn_in(keys, account, resource, root, comment)
        # Unscoped historical data cannot establish which account saw the
        # withdrawal. Withhold a current quotation if an exact fact exists;
        # never record a withdrawal or affect another explicitly scoped reader.
        return any(r == resource and floor == root and native in (root, comment)
                   for _, r, floor, native in keys)
    # Older snapshots have only a native permalink. An exact native ID can
    # match its receipt; ancestor removal requires a uniquely known floor.
    if any((not account or a == account) and r == resource and native == comment
           for a, r, _, native in keys):
        return True
    if not store.one("SELECT 1 FROM sqlite_master WHERE name='browsing_comment_timeline'"):
        return False
    rows = store.all(
        "SELECT DISTINCT account_id,root_id FROM browsing_comment_timeline WHERE resource=? AND comment_id=? "
        "AND (?='' OR account_id=?)", (resource, comment, account, account)
    )
    if len(rows) != 1:
        return False
    return withdrawn_in(keys, rows[0]["account_id"], resource, rows[0]["root_id"], comment)


def permalink_withdrawn(store, account, href, *, anchor=None, keys=None):
    match = _PUBLIC_MEMORY_SOURCE.fullmatch(href or "")
    if not match or not match["comment"]:
        return False
    resource = match["bvid"] or f"dynamic:{match['dynamic']}"
    anchor = anchor or {}
    if anchor and anchor.get("resource") != resource:
        return False
    return comment_reference_withdrawn(store, account, resource, match["comment"],
                                       anchor.get("root_id"), keys=keys)


def incident_ref_withdrawn(store, account, ref, *, keys=None):
    match = _PUBLIC_MEMORY_SOURCE.fullmatch(ref.get("url") or "")
    if not match or match["bvid"] != ref.get("bvid") or match["comment"] != ref.get("comment_id"):
        return False
    return comment_reference_withdrawn(store, account, ref["bvid"], ref["comment_id"],
                                       ref.get("thread_id"), keys=keys)


def active_incident_refs(store, account, refs, *, keys=None):
    keys = withdrawal_keys(store, account) if keys is None else keys
    return [ref for ref in refs if isinstance(ref, dict)
            and _PUBLIC_MEMORY_SOURCE.fullmatch(ref.get("url") or "")
            and ref.get("quote") and not contains_memory_credential(ref["quote"])
            and not incident_ref_withdrawn(store, account, ref, keys=keys)]


def row_withdrawn(store, account, row, proof=None, *, keys=None):
    """Whether this particular saved wording has a verified withdrawn source."""
    if proof is None:
        try:
            proof = json.loads(row.get("source_evidence") or "{}")
        except (TypeError, ValueError):
            proof = {}
    proof = proof if isinstance(proof, dict) else {}
    bound = proof.get("operation_account_id")
    if account and bound and str(account) != str(bound):
        return False
    account = str(bound or account or "")
    keys = withdrawal_keys(store, account) if keys is None else keys
    if not keys:
        return False
    if row.get("category") == "public_incident":
        try:
            refs = json.loads(row.get("public_sources") or "[]")
        except (TypeError, ValueError):
            return False
        return any(incident_ref_withdrawn(store, account, ref, keys=keys)
                   for ref in refs if isinstance(ref, dict))
    if proof.get("memory_kind") == "experience":
        source = proof.get("memory_source") or {}
        anchor = source.get("thread") or {}
        # The first approved quotation is the current note; later grouped
        # references may be distinct historical comments in the same floor.
        for ref in source.get("references", []):
            if not isinstance(ref, dict) or ref.get("text") != row.get("quote"):
                continue
            match = _PUBLIC_MEMORY_SOURCE.fullmatch(ref.get("href") or "")
            if not match or (anchor.get("comment_id") and match["comment"] != str(anchor["comment_id"])):
                continue
            return permalink_withdrawn(store, account, ref.get("href"), anchor=anchor, keys=keys)
        return False
    match = re.fullmatch(r"video:(BV[0-9A-Za-z]{10}):comment:([1-9][0-9]{0,19})",
                         row.get("source_ref") or "")
    return bool(match and comment_reference_withdrawn(store, account, *match.groups(), keys=keys))
