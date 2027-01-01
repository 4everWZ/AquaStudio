"""Project verified account-comment observations into scoped creative evidence."""

from tuber_studio.infra.platforms import creator
from tuber_studio.infra.platforms.records import VIDEO_ID

from ....core.comment_lifecycle import comment_withdrawn
from ....core.models import content_hash
from ....core.video_creation import Topic
from ....persona.memory.account_feedback import workshop_video_title


def feedback_key(bvid, text):
    # Retain the existing creative-topic identity so manual feedback snapshots
    # and subsequent verified inbox observations do not create another pitch.
    return "response:" + content_hash([bvid, text])[:24]


def _has_timeline(store):
    return all(store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))
               for name in ("browsing_comment_timeline", "browsing_comment_observations"))


def _rows(store, scope, now=None, *, binding=None):
    if not scope.account_id or not _has_timeline(store):
        return []
    clauses, args = [], [scope.account_id, scope.character_id]
    if now is not None:
        clauses.append("o.observed_at<=?")
        args.append(now)
    if binding:
        clauses.extend(("t.resource=?", "t.root_id=?", "t.comment_id=?"))
        args.extend(binding[k] for k in ("resource", "root_id", "comment_id"))
    where = "".join(" AND " + c for c in clauses)
    rows = store.all(
        "SELECT t.resource,t.root_id,t.comment_id,t.author_uid,t.text,MAX(o.observed_at) AS observed_at "
        "FROM browsing_comment_timeline t JOIN browsing_comment_observations o "
        "USING(account_id,character_id,resource,root_id,comment_id) "
        "WHERE t.account_id=? AND t.character_id=? AND t.resource_author_uid=t.account_id "
        "AND t.author_uid<>t.account_id AND o.via='own_comment' "
        "AND t.resource GLOB 'BV??????????'" + where +
        " GROUP BY t.resource,t.root_id,t.comment_id,t.author_uid,t.text "
        "ORDER BY observed_at DESC,t.resource,t.comment_id" + ("" if binding else " LIMIT 100"),
        tuple(args),
    )
    return [row for row in rows if not comment_withdrawn(store, scope.account_id, row["resource"],
                                                       row["root_id"], row["comment_id"])]


def _work_title(store, scope, bvid):
    # Public artifact identity survives persona-card revisions. A same-account
    # work without this receipt is still an account publication, not proof
    # that the character autonomously produced it.
    return workshop_video_title(store, scope.account_id, scope.character_id, bvid)


def _topic(store, scope, row):
    bvid, comment_id = row["resource"], row["comment_id"]
    text = " ".join((row["text"] or "").split())
    link = creator().public_discussion_url(bvid=bvid, comment_id=comment_id)
    if not text or not VIDEO_ID.fullmatch(bvid) or not link or "#reply" not in link:
        return None
    title = _work_title(store, scope, bvid)
    label = f"工坊投稿《{title}》" if title else "账号投稿（未绑定工坊制片回执）"
    return Topic(
        id=feedback_key(bvid, text),
        kind="feedback",
        public_kind="public_comment",
        topic=text[:140],
        source_label=f"{label} · {link}",
        evidence=f"{label}的公开评论「{text[:1200]}」",
        reason="观众原楼反馈；有具体问题或改进价值才适合制作后续作品，普通互动留在原楼。",
        created_at=row["observed_at"],
        feedback_binding={k: row[k] for k in ("resource", "root_id", "comment_id", "author_uid")}
                         | {"text": text, "label": label, "url": link},
    )


def observed_feedback(store, scope, now):
    result = {}
    for row in _rows(store, scope, now):
        if topic := _topic(store, scope, row):
            result.setdefault(topic.id, topic)
    return result


def assert_feedback_source(store, scope, topic_id, binding):
    rows = _rows(store, scope, binding=binding)
    item = _topic(store, scope, rows[0]) if rows else None
    if not item or item.id != topic_id or item.feedback_binding != binding:
        raise ValueError("观众留言原楼、作者或作品归属已变化，请重新选题")
