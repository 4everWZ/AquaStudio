"""Built-in MemeSourcePlugin registry assembly entrypoint."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tuber_studio.infra.platforms import packages

from .....core.meme_plugins import MemeSourcePlugin
from .....core.plugins import PluginMeta, PluginRegistry
from .github_tree import GitHubTreeSourcePlugin
from .local_pack import LocalPackSourcePlugin
from .remote_manifest import RemoteManifestSourcePlugin


def register_builtin_meme_source_plugins(
    registry: PluginRegistry[MemeSourcePlugin],
    *,
    browsing_provider: Callable[[], Any] | None = None,
    fetch_bytes: Any = None,
    replace: bool = True,
    bind_parents: bool = False,
) -> list[PluginMeta]:
    """Assemble and register all built-in pull/push MemeSourcePlugin implementations."""
    plugins: tuple[MemeSourcePlugin, ...] = (
        LocalPackSourcePlugin(),
        GitHubTreeSourcePlugin(fetch_bytes=fetch_bytes),
        RemoteManifestSourcePlugin(fetch_bytes=fetch_bytes),
    )
    result = [registry.register(plugin, replace=replace) for plugin in plugins]
    for package in packages():
        if package.meme_sources:
            for source in package.meme_sources(browsing_provider):
                result.append(registry.register(source, replace=replace, parent=package.parent if bind_parents else None))
    return result


__all__ = [
    "GitHubTreeSourcePlugin",
    "LocalPackSourcePlugin",
    "RemoteManifestSourcePlugin",
    "register_builtin_meme_source_plugins",
]
