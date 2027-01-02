"""Serve the workbench at a deployment's public path and at its direct routes."""

import re
from html import escape

from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException


class WorkbenchFiles(StaticFiles):
    """Serve build-time Brotli variants without changing Vite URLs or private APIs."""

    async def get_response(self, path, scope):
        if not path.endswith((".js", ".css")):
            return await super().get_response(path, scope)
        headers = Headers(scope=scope)
        encodings = headers.get("accept-encoding", "").lower().split(",")
        if "range" not in headers and any(item.strip() == "br" for item in encodings):
            try:
                response = await super().get_response(path + ".br", scope)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
            else:
                response.headers["Content-Encoding"] = "br"
                response.headers["Content-Type"] = "text/javascript" if path.endswith(".js") else "text/css"
                response.headers.add_vary_header("Accept-Encoding")
                return response
        response = await super().get_response(path, scope)
        response.headers.add_vary_header("Accept-Encoding")
        return response


class WebMount:
    def __init__(self, app, prefix):
        if not re.fullmatch(r"/[A-Za-z0-9_-]+", prefix):
            raise ValueError("工坊入口须是单段路径")
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            root = scope.get("root_path", "").rstrip("/") + self.prefix
            path = scope["path"]
            if scope["type"] == "http" and path == root:
                query = scope.get("query_string", b"").decode("latin-1")
                response = RedirectResponse(root + "/" + ("?" + query if query else ""))
                await response(scope, receive, send)
                return
            if path.startswith(root + "/"):
                scope = dict(scope, root_path=root)
        await self.app(scope, receive, send)


def route_path(request):
    path, root = request.url.path, request.scope.get("root_path", "").rstrip("/")
    return path[len(root) :] if path.startswith(root + "/") else path


def web_page(request, content):
    base = escape(request.scope.get("root_path", "").rstrip("/") + "/", quote=True)
    # Legacy global for external consumers. The SPA resolves paths from <base> itself.
    head = f'<head><base href="{base}"><script src="static/studio-path.js" async></script>'
    return HTMLResponse(content.replace("<head>", head, 1), headers={"Cache-Control": "no-cache, must-revalidate"})
