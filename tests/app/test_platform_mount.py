"""A broken bundled provider cannot partially register or mask a healthy sibling."""

from types import SimpleNamespace

from tuber_studio.app import plugin_wiring
from tuber_studio.core.plugins import PluginMeta
from tuber_studio.infra.platforms import Package


def test_partial_mount_cannot_leak_or_replace_a_live_channel(monkeypatch):
    def channels(registry, host, parent):
        registry.register(SimpleNamespace(meta=PluginMeta(
            id="incomplete", name="Pending", domain="channel")), parent=parent)
        raise RuntimeError("private diagnostic")

    def broken_articles(host):
        raise ValueError("private diagnostic")

    def register_other(registry, host, parent):
        registry.register(SimpleNamespace(meta=PluginMeta(
            id="other_read", name="Read", domain="channel")), parent=parent)

    real = plugin_wiring.packages()
    monkeypatch.setattr(plugin_wiring, "packages", lambda: (
        Package("incomplete", "Broken", channels),
        Package("alternate", "Other", register_other, articles=broken_articles),
        *real,
    ))
    hub = plugin_wiring.build_runtime_plugin_hub(SimpleNamespace())
    assert not hub.metadata("channel.incomplete")
    assert not hub.metadata("channel.platform_incomplete")
    assert hub.enabled("channel.other_read")
    assert all(hub.enabled(p.parent) for p in real)
    failures = {(h.domain, h.plugin_id): h.last_error for h in hub.list_all_health() if h.status == "degraded"}
    assert failures["channel", "platform_incomplete"] == "RuntimeError"
    assert failures["article_publisher", "alternate"] == "ValueError"


def test_packages_resolve_across_domains_without_filename_order(monkeypatch):
    from tuber_studio.infra import platforms

    def extension(domain, name, *requires):
        def build():
            return SimpleNamespace(meta=PluginMeta(id=name, name=name, domain=domain, requires=list(requires)))
        return name, domain, build

    standalone = (
        extension("observation", "early", "skill.later"),
        extension("observation", "left", "skill.right"),
        extension("skill", "right", "observation.left"),
        extension("skill", "bad_parent", "observation.missing"),
        extension("skill", "later"),
    )
    monkeypatch.setattr(platforms, "_discover", lambda: ((), standalone, ()))
    hub = plugin_wiring.build_runtime_plugin_hub(SimpleNamespace())
    assert hub.enabled("observation.early")
    hub.get_registry("skill").set_enabled("later", False)
    assert not hub.enabled("observation.early")
    failures = {h.plugin_id for h in hub.list_all_health() if h.status == "degraded"}
    assert {"bad_parent", "left", "right"} <= failures
    assert not any(hub.enabled(key) for key in ("skill.bad_parent", "observation.left", "skill.right"))
