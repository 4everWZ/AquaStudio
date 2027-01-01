"""Bilibili sightings observation plugin consuming narrow read-only operations.facade helpers."""

from __future__ import annotations

import time
from typing import Any

from tuber_studio.core.models import content_hash
from tuber_studio.core.observations import ObservationContext, ObservationItem
from tuber_studio.core.plugins import PluginHealth, PluginMeta

_LIMITS = {
    "watched_limit": {"title": "每轮观看摘录数", "type": "integer", "minimum": 1, "maximum": 50, "default": 8},
    "followup_limit": {"title": "每轮评论跟进数", "type": "integer", "minimum": 1, "maximum": 50, "default": 12},
}


class BilibiliSightingsPlugin:
    """Collects watched-video highlights and receipt-backed own-post comment followups."""

    meta = PluginMeta(
        id="bilibili_sightings",
        domain="observation",
        name="B 站观看与互动跟进",
        description="从真实观看进度与已核实回执动态/视频评论中提取日报素材与待跟进观众互动。",
        default_enabled=True,
        capabilities=["watched_video_highlight", "own_post_followup"],
        config_schema={"type": "object", "properties": _LIMITS, "additionalProperties": False},
        origin="builtin",
    )

    def __init__(
        self,
        *,
        ledger: Any = None,
        policy, watched, followups, project,
        store: Any = None,
        browsing_provider: Any = None,
    ) -> None:
        self._store = store if store is not None else getattr(ledger, "store", None)
        self._policy, self._watched, self._followups, self._project = policy, watched, followups, project
        self._browsing_provider = browsing_provider
        self._last_error: str | None = None

    def _resolve_browsing(self) -> Any:
        return self._browsing_provider() if callable(self._browsing_provider) else self._browsing_provider

    async def collect(self, ctx: ObservationContext) -> list[ObservationItem]:
        policy = self._policy(self._store)
        if not policy.enabled:
            return []
        browsing = self._resolve_browsing()
        db_store = self._store or getattr(getattr(browsing, "browsing", browsing), "store", None)
        if db_store is None and browsing is None:
            return []

        items: list[ObservationItem] = []
        watched = self._watched(
            browsing,
            db_store,
            account_id=ctx.account_id,
            character_id=ctx.character_id,
            limit=int(ctx.config.get("watched_limit", _LIMITS["watched_limit"]["default"])),
        )
        for row in watched:
            bvid = str(row["bvid"])
            title_raw = str(row.get("title") or bvid).strip()
            owner = str(row.get("owner") or "").strip()
            summary = str(row.get("summary") or title_raw).strip()
            owner_part = f"（UP 主：{owner}）" if owner else ""
            plain_fact = f"看完了 B 站视频《{title_raw}》{owner_part}：{summary}"[:600]
            dedup_key = f"watched_video_highlight:{bvid}"
            occurred_at = float(row.get("updated_at") or ctx.now_ts)
            items.append(
                ObservationItem(
                    id=f"bili_watch:{content_hash([ctx.character_id, ctx.account_id, bvid])[:24]}",
                    source_plugin_id=self.meta.id,
                    kind="watched_video_highlight",
                    scope="public",
                    fictional=False,
                    title=f"看过《{title_raw}》"[:120],
                    plain_fact=plain_fact,
                    evidence={
                        "bvid": bvid,
                        "url": str(row.get("url") or f"https://www.bilibili.com/video/{bvid}"),
                        "owner": owner,
                        "read_state": str(row.get("read_state") or "watched"),
                    },
                    self_relevance=0.76 if row.get("read_state") == "complete" else 0.68,
                    novelty=0.70,
                    surface_policy="digest_only",
                    dedup_key=dedup_key,
                    occurred_at=occurred_at,
                    observed_at=ctx.now_ts,
                    character_id=ctx.character_id,
                    account_id=ctx.account_id,
                    tags=list(row.get("tags") or [])[:8],
                )
            )

        if policy.own_post_followup_enabled:
            followups = self._followups(
                browsing,
                db_store,
                account_id=ctx.account_id,
                character_id=ctx.character_id,
                limit=int(ctx.config.get("followup_limit", _LIMITS["followup_limit"]["default"])),
            )
            for row in followups:
                comment_id = str(row["comment_id"])
                author_name = str(row.get("author_name") or "观众").strip()
                verbatim = str(row.get("text") or "").strip()
                source_url = str(row.get("source_url") or "").strip()
                dynamic_id = row.get("dynamic_id")
                bvid = row.get("bvid")
                target_label = "动态" if dynamic_id else "视频"
                evidence: dict[str, Any] = {
                    "comment_id": comment_id,
                    "source_url": source_url,
                    "author_name": author_name,
                    "author_uid": row.get("author_uid"),
                    "root_id": row.get("root_id"),
                    "verbatim_excerpt": verbatim[:300],
                    "preferred_visual_hint": "chibi_reaction",
                }
                if dynamic_id:
                    evidence["dynamic_id"] = str(dynamic_id)
                elif bvid:
                    evidence["bvid"] = str(bvid)
                projection = self._project(db_store, {"kind": "own_post_followup", "scope": "public",
                    "fictional": False, "account_id": ctx.account_id, "character_id": ctx.character_id,
                    "evidence": evidence, "surface_policy": "proactive_eligible"})
                if not projection["evidence"]["account_feedback_verified"]:
                    continue
                evidence, plain_fact = projection["evidence"], projection["plain_fact"]
                target_id = str(dynamic_id or bvid or row.get("resource") or "")
                dedup_key = f"own_post_followup:{target_id}:{comment_id}"
                occurred_at = float(row.get("created_at") or ctx.now_ts)
                items.append(
                    ObservationItem(
                        id=f"bili_followup:{content_hash([ctx.character_id, ctx.account_id, dedup_key])[:24]}",
                        source_plugin_id=self.meta.id,
                        kind="own_post_followup",
                        scope="public",
                        fictional=False,
                        title=f"收到「{author_name}」在{target_label}下的新评论"[:120],
                        plain_fact=plain_fact,
                        evidence=evidence,
                        self_relevance=0.84,
                        novelty=0.85,
                        surface_policy="proactive_eligible",
                        dedup_key=dedup_key,
                        occurred_at=occurred_at,
                        observed_at=ctx.now_ts,
                        character_id=ctx.character_id,
                        account_id=ctx.account_id,
                        tags=["own_post_followup", target_label],
                    )
                )

        self._last_error = None
        return items

    def health(self) -> PluginHealth:
        return PluginHealth(
            plugin_id=self.meta.id,
            domain="observation",
            enabled=True,
            status="degraded" if self._last_error else "ready",
            reason="collect_warning" if self._last_error else "",
            last_error=self._last_error,
            checked_at=time.time(),
        )
