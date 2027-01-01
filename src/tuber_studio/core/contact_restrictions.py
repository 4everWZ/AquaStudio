"""Verified contact restrictions at the authenticated transport/peer boundary."""

import time
from contextlib import nullcontext
from typing import Literal

from .errors import PlatformRejected

ContactStop = Literal["blocked", "refused"]


class ContactStopped(ValueError):
    pass


def contact_restriction(store, platform, account, peer, lane):
    if not all((platform, account, peer, lane)):
        return None
    if not store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='contact_restrictions'"):
        return None
    return store.one(
        "SELECT reason FROM contact_restrictions WHERE platform=? AND account_id=? AND peer=? AND lane IN (?, '*')",
        (platform, str(account), str(peer), lane),
    )


def require_contact_allowed(store, platform, account, peer, lane):
    if contact_restriction(store, platform, account, peer, lane):
        raise ContactStopped("该对象已经明确阻断或拒绝联系，不再提交")


def record_contact_stop(store, platform, account, peer, lane, reason: ContactStop):
    if reason not in ("blocked", "refused") or not all((platform, account, peer, lane)):
        return False
    # An explicit relationship block applies across the same verified platform
    # account's routes. A lane-specific refusal does not identify a wider block.
    lane = "*" if reason == "blocked" else lane
    with store._lock:
        with nullcontext() if store.db.in_transaction else store.db:
            store.db.execute(
                "CREATE TABLE IF NOT EXISTS contact_restrictions("
                "platform TEXT NOT NULL,account_id TEXT NOT NULL,peer TEXT NOT NULL,"
                "lane TEXT NOT NULL,reason TEXT NOT NULL,observed_at REAL NOT NULL,"
                "PRIMARY KEY(platform,account_id,peer,lane))"
            )
            store.db.execute(
                "INSERT OR IGNORE INTO contact_restrictions VALUES(?,?,?,?,?,?)",
                (platform, str(account), str(peer), lane, reason, time.time()),
            )
    return True


def explicit_peer_rejection(error: PlatformRejected) -> ContactStop | None:
    """Only precise native refusal statements identify a peer, not broad failure codes."""
    if error.kind in {"login", "rate_limit", "account_restricted", "text_violation", "gif_not_permitted",
                      "image_not_permitted"}:
        return None
    message = error.message.strip().rstrip("。！!").strip()
    if message in {"对方已将你拉黑", "你已被对方拉黑", "你已被对方加入黑名单", "对方已将您拉黑",
                   "你已被对方加入了黑名单", "对方已将你加入黑名单", "已被对方拉黑"}:
        return "blocked"
    if message in {"对方拒收你的消息", "对方拒收您的消息", "对方拒绝接收你的消息",
                   "对方设置了不接收陌生人消息", "对方不接收陌生人消息", "对方拒收消息", "黑名单拒收"}:
        return "refused"
    return None
