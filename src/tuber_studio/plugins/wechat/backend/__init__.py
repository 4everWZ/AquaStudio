"""Register the platform and its independently managed channels."""

import os

from .ilink import WeixinILinkChannel
from .wechaty import WeixinChannel


def register_builtin_weixin_channels(registry, *, parent=None):
    registry.register(WeixinChannel(socket=os.getenv("TUBER_WECHATY_SOCKET")), parent=parent)
    registry.register(WeixinILinkChannel(), parent=parent)


def register():
    from tuber_studio.infra.platforms import Package

    def channels(registry, host, parent):
        register_builtin_weixin_channels(registry, parent=parent)

    return Package("weixin", "微信", channels)
