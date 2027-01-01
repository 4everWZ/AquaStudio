"""Synthetic authenticated QQ/iLink transport messages shared by media tests."""
import base64
import json

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

QQ_SESSION = {"app_id": "test", "secret": "fixture-secret"}
QQ_STAMP = "1725442341"

def qq_dispatch(attachment, *, group=False, kind=None, message_type=0, text=""):
    payload = {
        "op": 0,
        "t": kind or ("GROUP_AT_MESSAGE_CREATE" if group else "C2C_MESSAGE_CREATE"),
        "d": {
            "id": "wire",
            "group_openid": "room",
            "author": {"member_openid": "member"} if group else {"user_openid": "peer"},
            "content": text,
            "timestamp": "2026-07-21T10:00:00+08:00",
            "message_type": message_type,
            "attachments": [attachment],
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode()
    seed = (QQ_SESSION["secret"].encode() * 32)[:32]
    signature = Ed25519PrivateKey.from_private_bytes(seed).sign(QQ_STAMP.encode() + body).hex()
    return {
        "X-Bot-Appid": QQ_SESSION["app_id"],
        "X-Signature-Timestamp": QQ_STAMP,
        "X-Signature-Ed25519": signature,
    }, body


WX_SESSION = {"base": "https://ilinkai.weixin.qq.com", "bot_id": "bot", "user_id": "peer", "token": "bot-token"}
WX_KEY = b"a" * 16
WX_PARAM = "signed+query/?="
WX_URL = "https://novac2c.cdn.weixin.qq.com/c2c/download?encrypted_query_param=signed%2Bquery%2F%3F%3D"


def wx_encrypt(content):
    padder = padding.PKCS7(128).padder()
    encryptor = Cipher(algorithms.AES(WX_KEY), modes.ECB()).encryptor()
    return encryptor.update(padder.update(content) + padder.finalize()) + encryptor.finalize()


def wx_media(**overrides):
    return {
        "encrypt_query_param": WX_PARAM,
        "aes_key": base64.b64encode(WX_KEY.hex().encode()).decode(),
        **overrides,
    }
