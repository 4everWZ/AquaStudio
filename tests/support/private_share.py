"""Frozen public model candidate; no actual private conversation or external recipient."""
from tuber_studio.core.models import InteractionSignals

SOURCE = "我画了半年帧动画，今天终于做出一段看起来有重量感的落地动画，之前一直飘。"
CANDIDATE = (
    "半年才磨出这一段，恭喜。飘这事十有八九不是画得不像，是节奏给得太平均："
    "触地帧前后快慢一样，落下去和弹回来一样长，眼睛就不认重量。"
    "可以试试落地前一两帧收紧、触地那一下压到底、回弹拖慢半拍，"
    "再让头发和衣服晚一两帧跟上，重量感基本就立住了。"
)
SHORT = "半年没白熬，恭喜！"
OBSERVATION = "这类成果的成就感就在于终于能用运动轨迹让一张平面的画显出重量。"
SIGNALS = InteractionSignals(
    novelty=True, correction=False, emotion_changed=True, question=False, pending=False,
    resolved=True, relevant=True, desire=0.4, topic="帧动画落地动画的重量感",
    acknowledgement=True, contribution="肯定并从节奏差与次要动作补充",
    evidence=SOURCE.rstrip("。"),
)


def install_review(monkeypatch, provider, verdict):
    calls = []

    async def review(messages, schema, *, max_tokens):
        calls.append(messages)
        assert max_tokens == 256
        if verdict == "unavailable":
            raise TimeoutError("private test sentinel")
        return {"verdict": verdict}

    monkeypatch.setattr(provider, "config", {"base_url": "http://127.0.0.1:8000"}, raising=False)
    monkeypatch.setattr(provider, "generate_json", review)
    monkeypatch.setattr(provider, "generation_metered", True, raising=False)
    return calls
