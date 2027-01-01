"""Qualify receipt-bound experiences, not ordinary published comments."""

from tuber_studio.infra.platforms.records import COMMENT_ID

from ...core.identity import operation_author_origin
from ...persona.interaction_ledger import bound_public_proposal


def correction_event(store, account, character, row, target, receipt):
    """A reader corrected our own prior verified speech and we actually responded.

    The semantic correction signal is bound to the delivered body; the source
    parent and its publication prove whose prior speech was being corrected.
    Unknown historical provenance is not promoted by guessing from the text.
    """
    if (operation_author_origin(row.get("source_pipeline"), row.get("auto_authorized")) != "autonomous"
            or receipt.get("code", 0) != 0
            or not COMMENT_ID.fullmatch(str(receipt.get("rpid") or ""))):
        return {}
    signals = bound_public_proposal(
        store, target.get("interaction_id"), row["text"], account=account, character=character,
    )
    if not signals or not signals.correction:
        return {}
    discussion = target.get("source_discussion") or {}
    source, parent = discussion.get("source") or {}, discussion.get("parent") or {}
    prior = str(parent.get("comment_id") or "")
    if (not COMMENT_ID.fullmatch(prior) or not source.get("author_uid")
            or str(source.get("author_uid")) in {str(account), ""}
            or str(source.get("author_uid")) != str(target.get("recipient"))
            or not source.get("text") or source["text"] != target.get("source_text")
            or str(source.get("comment_id")) != str(target.get("parent"))
            or str(source.get("parent_comment_id")) != prior
            or str(parent.get("author_uid")) != str(account)
            or not parent.get("text")):
        return {}
    root = str(target.get("root") or target.get("root_id") or "")
    resource = str(target.get("bvid") or target.get("dynamic_id") or target.get("oid") or "")
    if not root or not resource:
        return {}
    verified = store.one(
        """SELECT id FROM browsing_intents
        WHERE account_id=? AND character_id=? AND character_version=? AND status='published'
        AND source_pipeline IN ('discovery','inbox') AND auto_authorized=1
        AND json_valid(receipt) AND COALESCE(json_extract(receipt,'$.code'),0)=0
        AND CAST(COALESCE(json_extract(receipt,'$.rpid'),json_extract(receipt,'$.comment_id')) AS TEXT)=?
        AND text=? AND json_valid(target)
        AND CAST(COALESCE(json_extract(target,'$.bvid'),json_extract(target,'$.dynamic_id'),json_extract(target,'$.oid')) AS TEXT)=?
        AND ((kind='top_level' AND ?=?) OR
             (kind='reply_public' AND CAST(COALESCE(json_extract(target,'$.root'),json_extract(target,'$.root_id')) AS TEXT)=?))
        """, (account, character, row["character_version"], prior, parent["text"], resource, prior, root, root),
    )
    if not verified:
        return {}
    return {"own_life_event": {"kind": "received_correction", "prior_receipt": prior,
                              "source_comment": str(source["comment_id"])}}
