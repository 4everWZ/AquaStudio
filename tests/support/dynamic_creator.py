"""Override the dynamic transport at the consumer without mutating the cached platform package."""

from dataclasses import replace


def patch_creator(monkeypatch, module, **methods):
    services = replace(module.creator(), **methods)
    monkeypatch.setattr(module, "creator", lambda: services)
