"""Read-only public activity directory. Free-text tags and account participation are separate contracts."""

import json
from datetime import UTC, date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CATALOG_API = "https://api.bilibili.com/x/activity/page/list"
CATALOG_PAGE = "https://www.bilibili.com/blackboard/activity-list.html"
_BROAD = {"ai", "人工智能", "投稿", "创作", "动画", "视频", "视频制作", "原创", "技术", "科技",
          "游戏", "教程", "开源", "编程", "日常", "活动", "作品", "模型"}


def _rule_link(row):
    for k in ("pc_url", "h5_url"):
        raw = str(row.get(k) or "").strip()
        if raw.startswith("//"):
            raw = "https:" + raw
        if len(raw) > 512 or any(ch.isspace() or ch in "\\\x00" for ch in raw):
            continue
        try:
            url = urlsplit(raw)
        except ValueError:
            continue
        if (url.scheme == "https" and url.netloc in {"www.bilibili.com", "www.biligame.com"}
                and url.path.startswith(("/blackboard/", "/opus/", "/activity/"))):
            return raw
    return ""


def match_leads(rows, labels, now):
    hits = {}
    keywords = [s for s in labels if len(s) > 1 and s.casefold() not in _BROAD]
    for row in rows:
        if not isinstance(row, dict):
            continue
        start, end = row.get("stime"), row.get("etime")
        if not (type(start) is int and type(end) is int and 0 < start <= now.timestamp() <= end < 4102444800):
            continue
        name, link = str(row.get("name") or "")[:120].strip(), _rule_link(row)
        if not name or not link or link in hits:
            continue
        text = (name + " " + str(row.get("desc") or "")[:400]).casefold()
        matched = [kw for kw in keywords if kw.casefold() in text]
        if not matched:
            continue
        hits[link] = dict(name=name, url=link, matched=matched, status="rules_required",
                          listing_from=datetime.fromtimestamp(start, UTC).isoformat(),
                          listing_until=datetime.fromtimestamp(end, UTC).isoformat())
    return sorted(hits.values(), key=lambda r: (-len(r["matched"]), r["listing_until"]))[:6]


@lru_cache(maxsize=1)
def _reviewed_rules():
    return json.loads(Path(__file__).with_name("video_activity_rules.json").read_text(encoding="utf-8"))


def assess_rules(labels, cut, now):
    """A dated editorial source is not live eligibility. Only facts measured on the output can pass."""
    matches = {s.casefold() for s in labels}
    today = now.astimezone(timezone(timedelta(hours=8))).date()
    cards = []
    for rule in _reviewed_rules():
        age = (today - date.fromisoformat(rule["reviewed"])).days
        if (not 0 <= age <= rule["refresh_days"] or rule["opens"] > today.isoformat()
                or (rule["deadline"] and rule["deadline"] < today.isoformat())
                or not matches.intersection(v.casefold() for v in rule["any_labels"])
                or not matches.intersection(v.casefold() for v in rule["product_labels"])):
            continue
        checks = []
        verified = cut.get("passed") is True and not cut.get("dry_run")
        seconds = float(cut.get("probed_duration_seconds") or 0) if verified else 0
        dims = [int(cut.get(k) or 0) if verified else 0 for k in ("width", "height")]
        orientations = {"landscape": ("横屏", dims[0] > dims[1]), "portrait": ("竖屏", dims[1] > dims[0]),
                        "square": ("正方形", dims[0] == dims[1])}
        orientation, compatible = orientations[rule["orientation"]]
        for label, known, result, detail in [
            (f"时长 ≥{rule['min_seconds']} 秒", seconds > 0, seconds >= rule["min_seconds"],
             f"成片实测 {seconds:.1f} 秒"),
            (orientation, min(dims) > 0, compatible, f"成片实测 {dims[0]}×{dims[1]}"),
        ]:
            checks.append(dict(criterion=label, outcome=("pass" if result else "fail") if known else "check",
                               detail=detail if known else "等待实际成片的 FFprobe 结果"))
        checks.append(dict(criterion="征稿截止", outcome="check", detail=rule["deadline_note"]))
        checks.extend(dict(criterion="人工核对", outcome="check", detail=s) for s in rule["checks"])
        cards.append(dict(name=rule["name"], url=rule["url"], reviewed=rule["reviewed"], topic=rule["topic"],
                          decision="incompatible" if any(c["outcome"] == "fail" for c in checks) else "manual_review",
                          checks=checks))
    return cards


async def read_public_activity_catalog(labels, *, cut=None, client=None, now=None):
    now = now or datetime.now(UTC)
    rowlist, state = [], "no_match"

    async def read(http):
        nonlocal state
        for page in range(1, 4):
            try:
                response = await http.get(CATALOG_API, params={"plat": "1,3", "pn": page, "ps": 20})
                response.raise_for_status()
                payload = response.json()
                if type(payload) is not dict or payload.get("code") != 0:
                    raise ValueError("directory unavailable")
                rows = payload["data"]["list"]
                if not isinstance(rows, list):
                    raise TypeError("unsupported listing")
                rowlist.extend(rows[:20])
                if len(rows) < 20:
                    break
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                state = "partial" if rowlist else "unavailable"
                break

    if client is None:
        # Public, fixed destination. No account headers, no redirects, no private scene, account, or tag in the request.
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as http:
            await read(http)
    else:
        await read(client)
    hits = match_leads(rowlist, labels, now)
    return {"status": ("available" if hits and state == "no_match" else state), "checked_at": now.isoformat(),
            "examined": len(rowlist), "leads": hits, "directory": CATALOG_PAGE,
            "rules": assess_rules(labels, cut or {}, now)}
