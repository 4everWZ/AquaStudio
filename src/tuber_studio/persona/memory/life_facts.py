"""Purpose-limited, anonymous life facts derived from verified private interaction metadata.

This is a public-dynamics-only projection, never part of general public memory.
The content, participant identity, channel, and exact activity time stay private.
"""

from datetime import datetime, timedelta

from ...core.models import content_hash
from ...core.time import safe_zone
from .activity_gaps import record_return_considered, workbench_life_binding, workbench_life_pairs

LATE_CHAT_FIELD = "share_late_chat_fact"
WORKBENCH_LATE_CHAT_FIELD = "share_workbench_late_chat_fact"
LIFE_CONSENT_FIELDS = (LATE_CHAT_FIELD, WORKBENCH_LATE_CHAT_FIELD)


class LifeConsentScopeChanged(ValueError):
    """A previously displayed disclosure setting no longer belongs to the active scope."""


def _consent_key(character, account, *, field=LATE_CHAT_FIELD, owner=""):
    binding = [account, character["id"], character["version"]]
    if field != LATE_CHAT_FIELD:
        binding += [field, owner]
    return "dynamic-life-consent:" + content_hash(binding)


def life_consent(store, character, account, *, field=LATE_CHAT_FIELD, owner=""):
    if not account or (field != LATE_CHAT_FIELD and not owner):
        return {}
    return store.get(_consent_key(character, account, field=field, owner=owner), {}) or {}


def set_life_consent(store, character, account, enabled, now, *, field=LATE_CHAT_FIELD, owner=""):
    if not account or (field != LATE_CHAT_FIELD and not owner):
        if enabled:
            raise ValueError("请先绑定当前动态角色和账号")
        return
    prior = life_consent(store, character, account, field=field, owner=owner)
    if bool(prior.get("enabled")) != enabled:
        store.set(
            _consent_key(character, account, field=field, owner=owner),
            {
                "enabled": enabled,
                "revision": int(prior.get("revision", 0)) + 1,
                "enabled_at": now if enabled else 0,
            },
        )


def _late_nights(pairs, zone):
    """A real conversation must have multiple distinct turns spanning >=20 min,
    not a lone midnight message or a reply the next morning."""
    nights = {}
    for row in pairs:
        start, end = float(row["incoming_at"]), float(row["outgoing_at"])
        if not 0 <= end - start <= 1800:
            continue
        date = datetime.fromtimestamp(end, zone)
        if date.hour < 3:
            day = (date - timedelta(days=1)).date()
        elif date.hour >= 21:
            day = date.date()
        else:
            continue
        nights.setdefault(day, []).append((start, end))
    for day, moments in nights.items():
        cluster = []
        for start, end in sorted(set(moments)):
            if cluster and start - cluster[-1][1] > 5400:
                cluster = []
            cluster.append((start, end))
            clock = datetime.fromtimestamp(end, zone)
            if (
                len(cluster) >= 2
                and end - cluster[0][0] >= 1200
                and (clock.hour < 3 or (clock.hour == 23 and clock.minute >= 30))
            ):
                yield day
                break


def _social_nights(runtime, character, account, consent, now, zone):
    social = getattr(runtime, "social", None)
    if not consent.get("enabled") or not social:
        return
    auth = social.owner_authorization(character)
    if (
        auth.account_id != account
        or auth.character_id != character["id"]
        or auth.character_version != str(character["version"])
    ):
        return
    for grant in auth.channels:
        if not (
            grant.connected
            and grant.enabled
            and grant.permissions.chat
            and grant.owner_uid
            and grant.binding
            and grant.thread_id
        ):
            continue
        try:
            t, a = social.conversation(grant.thread_id)
        except ValueError:
            continue
        guard = social.guard_key(t, a)
        since = max(float(consent["enabled_at"]), float(a.get("granted_at") or 0))
        rows = runtime.store.all(
            "SELECT incoming.at AS incoming_at, outgoing.at AS outgoing_at FROM social_messages outgoing "
            "JOIN social_messages incoming ON incoming.id=outgoing.reply_to AND incoming.thread=outgoing.thread "
            "WHERE outgoing.thread=? AND outgoing.direction='out' AND outgoing.state='verified' "
            "AND outgoing.receipt<>'' AND outgoing.grant=? AND incoming.grant=? "
            "AND json_valid(outgoing.audit) AND json_extract(outgoing.audit,'$.public_life_reply')=1 "
            "AND incoming.direction='in' AND incoming.source_kind='user' AND incoming.sender=? "
            "AND incoming.state='handled' AND incoming.forwarded=0 AND incoming.quote='' AND incoming.voice=0 "
            "AND incoming.at>=? AND outgoing.at<=?",
            (grant.thread_id, guard, guard, grant.owner_uid, since, now),
        )
        yield from _late_nights(rows, zone)


def public_life_day_key(character, account, day_stamp):
    return "considered:public-life-day:" + content_hash([account, character["id"], character["version"], day_stamp])


def record_life_day_considered(db, character, account, day_stamp, decision_id):
    db.execute("INSERT OR IGNORE INTO kv(key,value) VALUES(?,?)",
               (public_life_day_key(character, account, day_stamp), str(int(decision_id))))


def record_considered_life_sources(db, character, account, sources, considered_ids, decision_id):
    """Record exactly the life material actually considered by an editorial decision.

    A schedule closeout persists the already-checked material under its snapshot,
    not as top-level sources. Context events were presented too, while unrelated
    drafts and IDs absent from the trusted source pool do not count.
    """
    considered = set(considered_ids)
    if not considered:
        return
    for source in sources:
        material = ([*source.get("events", ()), *source.get("context_events", ())]
                    if source.get("type") == "operations_closeout" else [source])
        for item in material:
            if item["id"] not in considered:
                continue
            if item.get("type") == "autonomy_return":
                record_return_considered(db, item["id"], decision_id)
            elif item.get("type") == "public_life_event" and item["id"].startswith("public-life:"):
                record_return_considered(db, item["id"], decision_id)
                record_life_day_considered(db, character, account, item["observed_at"], decision_id)


def public_life_facts(runtime, character, account, now, *, timezone, bound_ids=()):
    """Only a coarse next-day event; source-specific grants are rechecked even for bound drafts."""
    zone, _ = safe_zone(timezone)
    today = datetime.fromtimestamp(now, zone).date()
    bound = set(bound_ids)
    old = life_consent(runtime.store, character, account)
    memory = getattr(runtime, "daily_memory", None)
    owner = getattr(memory, "private_owner", "")
    workbench = life_consent(runtime.store, character, account, field=WORKBENCH_LATE_CHAT_FIELD, owner=owner)
    social_days = set(_social_nights(runtime, character, account, old, now, zone))
    workbench_days = set()
    binding = None
    if workbench.get("enabled"):
        binding = workbench_life_binding(runtime, character, account)
        workbench_days = set(_late_nights(workbench_life_pairs(
            runtime, character, account, float(workbench["enabled_at"]), now
        ), zone))
    result = {}
    for day in sorted(social_days | workbench_days):
        if day >= today:
            continue
        scope = [account, character["id"], character["version"]]
        # Preserve the original SocialChannel ID. A distinct Workbench grant
        # must not keep that older source valid after its own revocation.
        ids = {}
        if old.get("revision"):
            ids[LATE_CHAT_FIELD] = "public-life:" + content_hash(
                scope + [old["revision"], str(day)]
            )[:32]
        if workbench.get("revision") and binding:
            ids[WORKBENCH_LATE_CHAT_FIELD] = "public-life:" + content_hash(
                scope + [WORKBENCH_LATE_CHAT_FIELD, owner, binding, workbench["revision"], str(day)]
            )[:32]
        eligible = [ids[field] for field, days in
                    ((LATE_CHAT_FIELD, social_days), (WORKBENCH_LATE_CHAT_FIELD, workbench_days))
                    if day in days]
        chosen = [identity for identity in eligible if identity in bound]
        day_stamp = datetime.combine(day + timedelta(days=1), datetime.min.time(), zone).timestamp()
        if (not chosen and (today - day).days <= 2
                and not runtime.store.get(public_life_day_key(character, account, day_stamp))
                and not any(runtime.store.get("considered:" + identity) for identity in ids.values())):
            chosen = eligible[:1]  # one new reflection opportunity per night
        for identity in chosen:
            result[identity] = {
                "id": identity, "type": "public_life_event", "fictional": False, "observed_at": day_stamp,
                "text": f"{day:%Y-%m-%d} 晚上有过一段持续到很晚的真实双向交谈。可以回想自己的感受；不公开任何交谈内容、主题、对象或身份。",
            }
    return list(result.values())
