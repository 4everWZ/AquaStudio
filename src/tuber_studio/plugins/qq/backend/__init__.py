"""Register the platform and its independently managed channels."""

from .official import QQChannel
from .onebot import QQOneBotChannel


def register_builtin_qq_channels(registry, *, parent=None):
    registry.register(QQChannel(), parent=parent)
    registry.register(QQOneBotChannel(), parent=parent)


def register():
    from tuber_studio.infra.platforms import Package

    def channels(registry, host, parent):
        register_builtin_qq_channels(registry, parent=parent)

    return Package("qq", "QQ", channels)
