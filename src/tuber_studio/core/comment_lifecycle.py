"""Durable native withdrawal facts, independent of historical observations or write receipts."""
import time
from contextlib import nullcontext


def has_withdrawals(store):
    return store.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='comment_withdrawals'") is not None


def withdrawn_comments(store, account, resource, root):
    if not (store and account and resource and root) or not has_withdrawals(store):
        return set()
    return {row["comment_id"] for row in store.all(
        "SELECT comment_id FROM comment_withdrawals WHERE account_id=? AND resource=? AND root_id=?",
        (str(account), resource, str(root)),
    )}


def remember_withdrawal(store, account, resource, root, comment_id):
    # Exact native IDs are verified by the calling domain/transport. Never
    # modify the historical receipt or re-enable an already consumed send.
    with store._lock:
        with nullcontext() if store.db.in_transaction else store.db:
            store.db.execute(
                "CREATE TABLE IF NOT EXISTS comment_withdrawals("
                "account_id TEXT NOT NULL,resource TEXT NOT NULL,root_id TEXT NOT NULL,"
                "comment_id TEXT NOT NULL,observed_at REAL NOT NULL,"
                "PRIMARY KEY(account_id,resource,root_id,comment_id))"
            )
            store.db.execute(
                "INSERT OR IGNORE INTO comment_withdrawals VALUES(?,?,?,?,?)",
                (str(account), resource, root, comment_id, time.time()),
            )
    return True


def withdrawal_keys(store, account=None):
    if not has_withdrawals(store):
        return set()
    where = " WHERE account_id=?" if account else ""
    return {(row["account_id"], row["resource"], row["root_id"], row["comment_id"]) for row in store.all(
        "SELECT account_id,resource,root_id,comment_id FROM comment_withdrawals" + where,
        (str(account),) if account else (),
    )}


def withdrawn_in(keys, account, resource, root, comment_id):
    root = str(root or comment_id or "")
    if root == "0":
        root = str(comment_id or "")
    return ((str(account), resource, root, root) in keys
            or (str(account), resource, root, str(comment_id or "")) in keys)


def comment_withdrawn(store, account, resource, root, comment_id):
    root = str(root or comment_id or "")
    if root == "0":
        root = str(comment_id or "")
    withdrawn = withdrawn_comments(store, account, resource, root)
    return root in withdrawn or str(comment_id or "") in withdrawn
