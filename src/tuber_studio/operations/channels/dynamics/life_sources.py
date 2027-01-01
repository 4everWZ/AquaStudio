"""Shared dynamic topic eligibility: character life first, public reference second."""

from __future__ import annotations


def life_seed(source):
    """A source describes something in the character's life, not merely an object consumed."""
    kind = source.get("type")
    if kind in {
        "calendar_opportunity",
        "fictional_life_event",
        "runtime_event",
        "operator_note",
        "autonomy_return",
        "public_life_event",
        "own_reflection",
        "public_memory",
        "live_spoken_episode",
        "game_milestone",
    }:
        return True
    if kind == "public_incident":
        # Explicitly recorded own incidents, not organized third-party excerpts.
        return str(source.get("id") or "").startswith("incident:")
    if kind == "public_observation":
        return ((source.get("observation_kind") == "own_post_followup"
                 and source.get("account_feedback_verified") is True) or source.get("public_upgrade") is True)
    if kind == "published_reply" or (kind == "closeout_event" and source.get("event_kind") == "public_reply"):
        event = source.get("own_life_event") or {}
        return bool(event.get("kind") == "received_correction" and event.get("prior_receipt")
                    and event.get("source_comment"))
    return False


def life_seeds(sources):
    return [source for source in sources if life_seed(source)]


def publication_surface(data, sources, planning_sources):
    """Prevent converting an external reference into an automatic standalone post.

    A fresh independent intent formed without external material may actively
    look up references during composition. A restored legacy plan cannot
    substitute an outside work for a life event.
    """
    if data.get("action") != "post":
        return data
    chosen = set(data.get("source_ids") or ())
    planned = data.get("editorial_decision") or {}
    plan_ids = set(planned.get("source_ids") or ())
    by_id = {s["id"]: s for s in sources}
    own = {sid for sid in chosen if life_seed(by_id.get(sid, {}))}
    external = chosen - own
    plan_external = {sid for sid in plan_ids if not life_seed(by_id.get(sid, {}))}
    legacy_external = not planned.get("life_first") and any(not life_seed(s) for s in planning_sources)
    if not external and not plan_external and (own or not legacy_external):
        return data | {"life_publication_basis": "own_life" if own else "independent_theme"}
    recalled = {s["id"] for s in data.get("read_sources", ())}
    references = recalled | set(planned.get("reference_ids") or ())
    independent = bool(
        planned.get("decision") == "draft"
        and not plan_ids
        and (planned.get("life_first") or not any(not life_seed(s) for s in planning_sources))
        and external <= references
    )
    if (own and not plan_external and external <= references) or independent:
        return data | {"life_publication_basis": "own_life_with_references" if own else "independent_reference"}
    return {
        **data,
        "action": "wait",
        "reason": "这是外部作品或评论的反应，留在原讨论；没有独立生活选题，暂不发动态",
        "content": "",
        "source_ids": [],
        "points": [],
        "link_source_ids": [],
        "card_source_ids": [],
        "mentions": [],
        "invitations": [],
        "illustration": "none",
        "source_review": None,
    }


def automatic_draft_surface_allowed(row):
    """Final send guard for both new and recovered automatic drafts."""
    sources = row.get("sources") or ()
    if len(sources) == 1 and sources[0].get("type") == "operations_closeout":
        sources = sources[0].get("events") or ()
    basis = (row.get("presentation") or {}).get("life_publication_basis")
    return (
        not sources
        or all(life_seed(s) for s in sources)
        or (basis == "own_life_with_references" and any(life_seed(s) for s in sources))
        or basis == "independent_reference"
    )


def topic_catalog(sources):
    """Keep outside works in the interest shelf, but do not offer their body as an automatic topic."""
    projected = []
    for source in sources:
        if life_seed(source):
            projected.append(source)
        else:
            title = str(
                source.get("title") or (source.get("video") or {}).get("title") or "外部评论或公开参考"
            )
            item = {
                "id": source["id"],
                "type": "reference_shelf",
                "text": f"仅供积累或搁置的外部参考：{title[:84]}",
                "fictional": False,
            }
            # Keep the source age without exposing a body, author or full reference in Stage 1.
            observed = source.get("observed_at")
            if observed is None:
                observed = (source.get("reference") or {}).get("created_at")
            if type(observed) in (int, float) and observed > 0:
                item["observed_at"] = observed
            if source.get("type") in {"watched_video", "video_watch"}:
                item["reference_kind"] = "watched_video"
            projected.append(item)
    return projected


def qualify_editorial_plan(plan, sources):
    """A source-bound outside review is not a dynamic plan. Keep the useful idea if desired."""
    if plan["decision"] == "draft":
        own = {s["id"] for s in life_seeds(sources)}
        selected = set(plan["source_ids"])
        if selected and not selected & own:
            return plan | {
                "decision": "collect",
                "reason": "外部作品的反应适合原讨论或作为以后灵感，不单独发布动态",
                "angle": "",
                "opening_approach": "",
                "reference_ids": [],
                "life_first": True,
            }
        if selected - own:
            plan = plan | {
                "source_ids": [sid for sid in plan["source_ids"] if sid in own],
                "reference_ids": list(
                    dict.fromkeys(
                        [
                            *plan.get("reference_ids", ()),
                            *(sid for sid in plan["source_ids"] if sid not in own),
                        ]
                    )
                ),
            }
    return plan | {"life_first": True}


def drafting_materials(sources, plan):
    """Only after an independent intent, provide references explicitly selected to support it."""
    allowed = set((plan or {}).get("reference_ids") or ())
    return [s for s in sources if life_seed(s) or s["id"] in allowed]
