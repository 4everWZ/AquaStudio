"""Existing public-comment review diagnostics; never modify or resubmit content."""

from ...core.text import assess_avalon_risk

REVIEW_REASON = "评论本地风险诊断待人工审核，保留原文"
_ACTIVE = "('pending_review','approved','publishing','publish_uncertain','published')"


def same_video_comment_count(store, account, bvid, *, intent_id=None, draft_id=None):
    count = 0
    if account and bvid:
        # Same account and video; keep the original browsing candidate scope.
        count = store.one(
            f"SELECT COUNT(*) AS n FROM browsing_intents WHERE account_id=? AND status IN {_ACTIVE} "
            "AND json_valid(target) AND json_extract(target,'$.bvid')=? AND id<>?",
            (account, bvid, intent_id or ""),
        )["n"]
        count += store.one(
            "SELECT COUNT(*) AS n FROM drafts d JOIN comments c ON c.id=d.comment_id "
            "WHERE d.account_id=? AND c.platform='bilibili' AND c.video_id=? "
            "AND d.status IN ('publishing','publish_uncertain','published') AND d.id<>?",
            (account, bvid, draft_id or -1),
        )["n"]
    return count


def comment_review(store, account, bvid, text, *, kind="reply_public", intent_id=None, draft_id=None):
    count = same_video_comment_count(store, account, bvid, intent_id=intent_id, draft_id=draft_id)
    return assess_avalon_risk(text, kind=kind, same_bv_recent_count=count)


def review_output(check, risk):
    if risk["flagged"]:
        check.setdefault("output", {}).update(needs_review=True, avalon_risk=risk)
    return check
