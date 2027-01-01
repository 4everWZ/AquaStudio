"""Installed only in the disposable plugin acceptance copy."""

from tuber_studio.core.plugins import PluginHealth, PluginMeta


class SchemaProbe:
    meta = PluginMeta(
        id="schema_probe", domain="observation", name="本地表单验证",
        config_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "title": "验证上限", "minimum": 1, "maximum": 20, "default": 4},
            },
        },
    )

    async def collect(self, context):
        self.observed = context.config["limit"]
        return []

    def health(self):
        return PluginHealth(plugin_id=self.meta.id, domain=self.meta.domain, enabled=True, status="ready")


def register():
    return SchemaProbe()
