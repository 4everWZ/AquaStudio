"""Local workspace without an installed creator account provider."""

import asyncio


def unavailable(*args, **kwargs):
    raise ValueError("当前没有可用的创作平台插件")


class LocalAccount:
    injected = False
    adapter = None
    credentials_configured = False
    observed = verified_credential = None
    verified_account_id = ""

    def __init__(self, settings, store, adapter=None):
        self.settings, self.store = settings, store
        self.credentials = {}
        self.changed = asyncio.Event()
        self.credential_changed = asyncio.Event()
        self.credential_lock = asyncio.Lock()

    def status(self):
        return {"state": "not_configured", "profile": None, "configured": {},
                "checked_at": None, "attempted_at": None, "error": None, "warnings": [],
                "verification_stale": True, "renewal": {"state": "idle"}}

    def display_account_id(self):
        return ""

    context_account_id = display_account_id

    async def open(self):
        pass

    async def close(self):
        pass

    async def refresh(self):
        return self.status()

    account_id = configure = create_login = poll_login = cancel_login = staticmethod(unavailable)
    owner_profile = login_image = avatar_image = staticmethod(unavailable)
