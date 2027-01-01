"""Build an editable release brief from the actual public cut. No model, account or publishing adapter needed."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field

from ...core.campaigns import ActivityDiscovery
from ...core.models import StrictModel

Audience = Literal["creators", "developers", "general"]
# These limits are the intersection supported by the Studio web and CLI upload adapters.
SUMMARY_LIMIT = 250


class PackagingOptions(StrictModel):
    audience: Audience = "creators"
    discover_activities: bool = False


class PackagingToolArgs(PackagingOptions):
    job_id: str = Field(min_length=1, max_length=80)


class SavePackagingArgs(StrictModel):
    job_id: str = Field(min_length=1, max_length=80)
    expected_version: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=SUMMARY_LIMIT)
    tags: list[str] = Field(min_length=1, max_length=10)


class SuggestedTag(StrictModel):
    label: str
    evidence: str


class CopyOption(StrictModel):
    angle: str
    title: str
    summary: str
    evidence: list[str]


class PackagingBrief(StrictModel):
    version: str
    audience: Audience
    options: list[CopyOption]
    tags: list[SuggestedTag]
    excluded: list[str]
    activities: ActivityDiscovery
    notes: list[str]
    declaration_url: str = ""


# Short terms without independent evidence in the cut should not consume a tag slot.
_FACETS = (
    ("AI Agent", ("AI Agent", "AI 助手", "智能体")),
    ("视频制作", ("剪辑", "制片", "分镜", "视频制作")),
    ("虚拟主播", ("虚拟主播", "虚拟直播", "VTuber", "Live2D")),
    ("语音合成", ("TTS", "合成配音", "文字转语音", "语音合成", "配音先按句生成", "合成旁白", "合出每段旁白")),
    ("开源项目", ("开源", "open source")),
    ("动画", ("动画",)), ("数字人", ("数字人",)), ("人工智能", ("人工智能", "AI")),
)
_TECH = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9.+-]{2,17}(?![A-Za-z0-9_])")
_STOP = {"http", "https", "json", "none", "true", "false", "the", "and", "are", "for", "this", "that",
         "with", "but", "all", "your", "you", "from", "video", "part"}
_AUDIENCES = {
    "creators": ("创作者", ("视频制作", "虚拟主播", "语音合成")),
    "developers": ("开发者", ("开源项目", "AI Agent")),
    "general": ("第一次看的观众", ()),
}


def _text(value):
    return " ".join(str(value or "").split())


def _excerpt(value, maximum):
    return value if len(value) <= maximum else value[:maximum - 1].rstrip("，、：； ") + "…"


def _mentions(text, term):
    if term.isascii():
        return bool(re.search(r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])", text, re.I))
    return term.casefold() in text.casefold()


def _screen_text(scene):
    # Only audience-facing labels; a file name, hidden prompt or source author is not a topic.
    props = scene.get("visual_props") or {}
    items = [props.get("subtitle"), props.get("stat_callout"), *props.get("bullets", []),
             *props.get("spotlight_points", [])]
    for key, fields in (("diagram_nodes", ("label", "sublabel")), ("diagram_edges", ("label",)),
                        ("chart_items", ("label",)), ("ui_focus_regions", ("label",)),
                        ("code_steps", ("title",)), ("before_after", ("label", "before", "after"))):
        for item in props.get(key, []):
            items.extend(item.get(field) for field in fields)
    return " ".join(_text(item) for item in items if item)


def _chapter_picks(detailed, entries, audience):
    if len(detailed) <= 3:
        return detailed
    phrases = {"developers": ("代码", "接口", "网关", "队列", "时钟", "回执", "状态", "缓存"),
               "creators": ("分镜", "切口", "配音", "剪辑", "原声", "字幕", "剪到", "画面"),
               "general": ("实物", "举个例子", "怎么", "为什么", "第一次", "看一眼", "试试", "小数点")}[audience]
    words = dict(entries)
    picks = []
    for i in range(3):
        group = detailed[i * len(detailed) // 3 : (i + 1) * len(detailed) // 3]
        picks.append(max(group, key=lambda x: sum(3 * (p in x[0]) + (p in words[x[1]]) for p in phrases)))
    return picks


def build_brief(plan, *, audience: Audience, version: str, activities=None, target=None) -> PackagingBrief:
    scenes = plan["scenes"]
    body = []
    for scene in scenes:
        lines = [_text(line["text"]) for line in scene["lines"]]
        body.append((scene["scene_id"], _text(scene["heading"]), _text(scene.get("chapter_title")), lines))
    entries = [(sid, " ".join([heading, chapter, *lines, _screen_text(scene)]))
               for (sid, heading, chapter, lines), scene in zip(body, scenes, strict=True)]
    tags = {}
    def add(label, terms):
        label = _text(label)
        if not label or len(label) > 20 or label.startswith("#") or re.search(r"[,，\n]", label) or label.casefold() in tags:
            return
        hit = next((sid for sid, text in entries if any(_mentions(text, t) for t in terms if t)), None)
        if hit:
            tags[label.casefold()] = SuggestedTag(label=label, evidence=hit)

    for tag in plan["tags"]:
        add(tag, (tag,))
    for label, terms in _FACETS:
        add(label, terms)
    for scene in scenes:
        for line in scene["lines"]:
            for word in line.get("emphasis", []):
                add(word, (word,))
    parts = {word.casefold() for tag in tags.values() if " " in tag.label for word in tag.label.split()}
    for _, words in entries:
        for word in _TECH.findall(words):
            if word.casefold() not in _STOP | parts and (word.isupper() or any(c.isupper() for c in word)
                                                        or any(c.isdigit() for c in word)):
                add(word, (word,))
    priority = {v.casefold() for v in _AUDIENCES[audience][1]}
    ordered = sorted(tags.values(), key=lambda t: t.label.casefold() not in priority)[:8]
    chosen = {x.label.casefold() for x in ordered}
    excluded = [t for t in dict.fromkeys(plan["tags"]) if t.casefold() not in chosen]
    headings = [(sid, _text(re.sub(r"^\d{1,2}\s*[/｜|.、]\s*", "", heading)))
                for sid, heading, _, _ in body]
    distinct = list(dict((h, sid) for sid, h in reversed(headings) if h).items())[::-1]
    titles = [heading for heading, _ in distinct]
    detailed = [(h, sid) for h, sid in distinct if h != plan["title"]] or distinct
    picked = _chapter_picks(detailed, entries, audience)
    chapter = " → ".join(_excerpt(h, 35) for h, _ in picked)
    question = next(((s, m.group(0)) for s, _, _, lines in body for line in lines
                     for m in [re.search(r"(?:^|(?<=[。！!]))[^。！？!?]{3,48}[？?]", line)] if m), None)
    public_summary = _text(plan["summary"])
    title = _text(plan["title"])
    # Keep source links whole and at the end, so an interesting hook never slices a URL in half.
    urls = list(dict.fromkeys(re.findall(r"https?://[^\s<>，。！？；、）)]+", public_summary)))
    links = "\n".join(urls)
    plain_summary = public_summary
    for url in urls:
        plain_summary = plain_summary.replace(url, "")

    def summary(lead, follow):
        parts = []
        for part in (_text(lead), follow):
            for url in urls:
                part = part.replace(url, "")
            if part.strip():
                parts.append(part.strip())
        text = "\n\n".join(parts)
        if not links:
            return _excerpt(text, SUMMARY_LIMIT)
        room = SUMMARY_LIMIT - len(links) - 2
        return _excerpt(text, room) + "\n\n" + links if room >= 30 else _excerpt(text, SUMMARY_LIMIT)

    anchor = picked[0][0]
    path = " → ".join(_excerpt(h, 21) for h, _ in (picked[:1] if len(picked) == 1 else [picked[0], picked[-1]]))
    options = [CopyOption(angle="原题直达", title=title, summary=(plan["summary"] if len(plan["summary"]) <= SUMMARY_LIMIT
                                                           else summary(public_summary, "本期看点：" + chapter)),
                          evidence=[s for _, s in picked])]
    if question:
        sid, hook = question
        hook_title = _excerpt(hook + ("｜" + _excerpt(anchor, 22) if hook != anchor else ""), 80)
        detail = "片中依次讲到：" + chapter
        options.append(CopyOption(angle="从一个问题切入", title=hook_title,
                                  summary=summary(hook, _excerpt(plain_summary, 78) + "\n" + detail),
                                  evidence=list(dict.fromkeys([sid, *[s for _, s in picked]]))))
    audience_label = _AUDIENCES[audience][0]
    feature = _excerpt(path or (titles[0] if titles else title), 64)
    options.append(CopyOption(angle="沿演示展开", title=_excerpt(f"{feature}｜{audience_label}导览", 80),
                              summary=summary("视频里的顺序：" + chapter, _excerpt(plain_summary, 115)),
                              evidence=[s for _, s in picked]))
    if not question and len(detailed) > 1:
        last, sid = detailed[-1]
        options.append(CopyOption(angle="从结果倒看", title=_excerpt(f"走到「{_excerpt(last, 32)}」，中间经历了什么？", 80),
                                  summary=summary(public_summary, "从「" + anchor + "」讲到「" + last + "」。"),
                                  evidence=[picked[0][1], sid]))
    notes = [
        "普通标签只描述片中主题。活动另在官方投稿页选择；检查征稿截止、分区、指定话题、素材和账号资格。",
        "投稿页单独选择创作声明；使用合成配音或生成画面时请核对「含有AI生成内容」。",
    ]
    if len(links) + 32 > SUMMARY_LIMIT:
        notes.append("原简介的来源链接超过可用空间。提交前请逐一核对必要链接及署名；候选不会截断 URL。")
    if len(public_summary) > SUMMARY_LIMIT:
        notes.append("当前原简介超过工坊投稿适配器的 250 字；请分配篇幅，保留必须的来源链接或署名。")
    if not ordered:
        notes.append("未识别出有分镜依据的标签。请先补充主题标签和对应片段。")
    return PackagingBrief(version=version, audience=audience, options=options, tags=ordered,
                          excluded=excluded, declaration_url=target.declaration_url if target else "",
                          activities=activities or ActivityDiscovery(
                              status="not_requested", directory=target.catalog_url if target else "",
                          ),
                          notes=notes)
