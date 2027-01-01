"""Read-backed public account feedback; account ownership is not creative authorship."""

from __future__ import annotations

import json
import sqlite3

from tuber_studio.infra.platforms import creator
from tuber_studio.infra.platforms.records import COMMENT_ID, VIDEO_ID

from ...core.comment_lifecycle import comment_withdrawn
from ...core.models import content_hash


def _rows(store, sql, args):
    try:
        return store.all(sql, args)
    except sqlite3.OperationalError as error:
        if "no such table" in str(error) or "no such column" in str(error):
            return []  # Historical stores can predate one of the source ledgers.
        raise


def workshop_video_title(store, account_id, character_id, bvid):
    rows = _rows(store, "SELECT title FROM remotion_video_jobs WHERE account_id=? AND character_id=? "
                 "AND status='published' AND platform_state='public_visible' "
                 "AND json_extract(receipt_json,'$.bvid')=? ORDER BY updated_at DESC LIMIT 1",
                 (account_id, character_id, bvid))
    return str(rows[0]["title"])[:64] if rows and rows[0]["title"] else ""


def current_feedback_scope(item, account_id, character_id):
    """A role-bound account interaction cannot inherit a missing current context."""
    return item.get("kind") != "own_post_followup" or bool(
        account_id and character_id and item.get("account_id") == account_id
        and item.get("character_id") == character_id
    )


def _target(evidence):
    dynamic = str(evidence.get("dynamic_id") or "")
    bvid = str(evidence.get("bvid") or "")
    if COMMENT_ID.fullmatch(dynamic) and not bvid:
        return f"dynamic:{dynamic}"
    if VIDEO_ID.fullmatch(bvid) and not dynamic:
        return bvid
    return ""


def _same_comment(row, evidence, account_id):
    author = str(row.get("author_uid") or "")
    excerpt = evidence.get("verbatim_excerpt")
    text = str(row.get("text") or "").strip()
    return bool(
        author and author != account_id and isinstance(excerpt, str) and text[:300] == excerpt
        and (not evidence.get("author_uid") or str(evidence["author_uid"]) == author)
        and (not evidence.get("root_id") or str(evidence["root_id"]) == str(row.get("root_id") or ""))
    )


def _event_feedback(store, account_id, character_id, resource, comment_id):
    for row in _rows(store, "SELECT id,payload FROM browsing_events WHERE account_id=? "
                     "AND kind='own_comment' AND source_key=?", (account_id, comment_id)):
        try:
            p = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if not isinstance(p, dict):
            continue
        kind, oid = ("dynamic" if resource.startswith("dynamic:") else "video"), str(p.get("oid") or "")
        expected_id = "own:" + content_hash([account_id, kind, oid, comment_id])
        if (p.get("event_id") == row["id"] == expected_id and p.get("kind") == "own_comment"
                and str(p.get("account_id") or "") == account_id and p.get("resource_type") == kind
                and str(p.get("observed_character_id") or "") == character_id
                and COMMENT_ID.fullmatch(oid) and _target(p) == resource
                and str(p.get("comment_id") or "") == comment_id):
            yield {"author_uid": p.get("sender_uid"), "author_name": p.get("sender_name"),
                   "root_id": p.get("root"), "text": p.get("source_text")}


def verify_account_feedback(store, account_id, character_id, evidence):
    """Re-resolve exact current account/role/comment; never infer that the role created the work."""
    resource, cid = _target(evidence), str(evidence.get("comment_id") or "")
    if not account_id or not character_id or not resource or not COMMENT_ID.fullmatch(cid):
        return None
    dynamic = resource.startswith("dynamic:")
    receipt = dynamic and bool(_rows(
        store, "SELECT id FROM dynamic_posts WHERE account_id=? AND character_id=? AND status='published' "
        "AND CAST(json_extract(receipt,'$.dynamic_id') AS TEXT)=? LIMIT 1",
        (account_id, character_id, resource.removeprefix("dynamic:")),
    ))
    rows = _rows(store, "SELECT author_uid,author_name,root_id,text,resource_author_uid "
                 "FROM browsing_comment_timeline WHERE account_id=? AND character_id=? AND resource=? AND comment_id=?",
                 (account_id, character_id, resource, cid))
    # A conflicting current resource owner beats an old/ambiguous receipt or inbox event.
    if any(row.get("resource_author_uid") and row["resource_author_uid"] != account_id for row in rows):
        return None
    matches = [row for row in rows if _same_comment(row, evidence, account_id)]
    if len(matches) == 1 and (receipt or matches[0].get("resource_author_uid") == account_id):
        match = matches[0]
    elif rows:
        return None  # Current exact source changed or lacks proof of the account's ownership.
    else:
        match = next((row for row in _event_feedback(store, account_id, character_id, resource, cid)
                      if _same_comment(row, evidence, account_id)), None)
        if not match:
            return None
    if comment_withdrawn(store, account_id, resource, match.get("root_id"), cid):
        return None
    # A workshop publication receipt establishes recorded provenance, not autonomous authorship.
    studio = receipt or (not dynamic and bool(workshop_video_title(store, account_id, character_id, resource)))
    return {"account_feedback_verified": True, "publication_origin": "workshop_recorded" if studio else "account_publication",
            "author_uid": str(match["author_uid"]), "author_name": str(match.get("author_name") or "观众"),
            "root_id": str(match.get("root_id") or cid), "source_url": creator().comment_href(resource, cid)}


def project_account_feedback(store, row):
    """Render a read projection only. Original observation and historical publication are untouched."""
    if row.get("kind") != "own_post_followup" or row.get("scope") != "public" or row.get("fictional"):
        return row
    evidence = dict(row.get("evidence") or {})
    binding = verify_account_feedback(store, row.get("account_id"), row.get("character_id"), evidence)
    evidence.update(binding or {"account_feedback_verified": False, "publication_origin": "unknown"})
    resource = _target(evidence)
    target = "动态" if resource.startswith("dynamic:") else "视频" if resource else "公开内容"
    name = str(evidence.get("author_name") or "观众")[:64]
    excerpt = str(evidence.get("verbatim_excerpt") or "（图片/表情评论）")[:220]
    # Build the fact from evidence, not first-person creative claims in stored prose.
    source_url = creator().comment_href(resource, evidence.get("comment_id")) if resource and COMMENT_ID.fullmatch(str(evidence.get("comment_id") or "")) else None
    if not source_url or not isinstance(evidence.get("verbatim_excerpt"), str):
        fact = "历史观众反馈记录，未能核实具体原楼。"
        evidence.pop("source_url", None)
    else:
        prefix = "" if binding else "历史记录提到："
        owner = ("工坊发布的" if binding["publication_origin"] == "workshop_recorded" else "账号") if binding else "公开"
        fact = f"{prefix}观众「{name}」在{owner}{target}下评论：「{excerpt}」（{source_url}）"
        evidence["source_url"] = source_url
    return row | {"plain_fact": fact[:600], "evidence": evidence,
                  "surface_policy": row["surface_policy"] if binding else "digest_only"}
