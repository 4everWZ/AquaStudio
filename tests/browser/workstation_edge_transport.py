"""Run inside the existing workstation image with --network none, no data/secrets mounts.

Actual Nginx, temporary trusted TLS certificate, Core, Chromium and SQLite. No inference
or external account. Compare the prior H1 listener to the sole changed H2 listener.
"""

import asyncio
import http.client
import os
import socket
import ssl
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, WebSocket
from playwright.sync_api import expect, sync_playwright

from deploy.omni.workstation_edge import render_config
from tests.support.fake_bilibili import ControlledPlatform
from tuber_studio.app import create_app, factory
from tuber_studio.app import runtime as runtime_module
from tuber_studio.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
WEB = Path("/opt/tuber/src/tuber_studio/web_dist")
PREFIX = "/studio-test"
ORIGIN = "https://127.0.0.1:8443" + PREFIX
TOKEN = "isolated-edge-transport"
CERT = Path("/etc/studio/ip.crt")
KEY = Path("/etc/studio/ip.key")
STREAMS = ("/api/v1/control/events", "/api/v1/agent/chat/events", "/api/v1/agent/private-call/events")
HOME_COMMAND = "请把家园布置的琥珀台灯改成「床头柜」"


class NoInference:
    """The deterministic owner commands cannot require an inference call."""
    supports_memory_organization = False
    supports_video_research = False
    last_tokens = server_tokens = None
    profile_error = "isolated transport: no model"
    is_sleeping = None

    async def close(self):
        pass

    async def health(self):
        return {"available": False, "detail": "isolated transport: no model"}

    async def count_tokens(self, messages):
        return sum(len(str(m)) for m in messages)

    async def prefill(self, messages):
        return False

    async def generate(self, *args, **kwargs):
        raise AssertionError("transport qualification must not call an inference provider")

    generate_json = generate
    generate_operation = generate
    summarize = generate


async def start_server(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False,
                                           log_level="error", timeout_graceful_shutdown=2, ws="wsproto"))
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("isolated server failed before serving")
            await asyncio.sleep(.02)
    return server, task


def tls_context(protocols):
    context = ssl.create_default_context(cafile=str(CERT))
    context.set_alpn_protocols(protocols)
    return context


def alpn(protocols):
    with socket.create_connection(("127.0.0.1", 8443), timeout=3) as sock:
        with tls_context(protocols).wrap_socket(sock, server_hostname="127.0.0.1") as secured:
            return secured.selected_alpn_protocol()


def h1_health():
    connection = http.client.HTTPSConnection("127.0.0.1", 8443,
                                             context=tls_context(["http/1.1"]), timeout=3)
    try:
        connection.connect()
        assert connection.sock.selected_alpn_protocol() == "http/1.1"
        connection.request("GET", PREFIX + "/healthz")
        response = connection.getresponse()
        assert response.status == 200 and response.version == 11
        response.read()
        return response.status
    finally:
        connection.close()


def wait_nginx(process):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("isolated Nginx exited")
        try:
            h1_health()
            return
        except OSError:
            time.sleep(.05)
    raise TimeoutError("isolated TLS edge never became healthy")


def browser_json(page, path, method="GET", body=None):
    result = page.evaluate("""async ({path, method, body}) => {
        const response=await fetch(path,{method,credentials:'same-origin',
          ...(body===null?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
        return {status:response.status,body:await response.json()};
    }""", {"path": PREFIX + path, "method": method, "body": body})
    assert 200 <= result["status"] < 300, result["status"]
    return result["body"]


def observe_stream(page, path, name):
    page.evaluate("""({path,name})=>{
        window.edgeProbe??={}; window.edgeProbe[name]=[];
        void (async()=>{const response=await fetch(path,{credentials:'same-origin'});
          if (!response.ok) throw Error('SSE status '+response.status);
          const reader=response.body.getReader(),decoder=new TextDecoder(); let pending='';
          while(true){const {done,value}=await reader.read(); if(done)break;
            pending+=decoder.decode(value,{stream:true}); let cut;
            while((cut=pending.indexOf('\\n\\n'))>=0){
              const frame=pending.slice(0,cut); pending=pending.slice(cut+2);
              if(frame.startsWith('event:'))window.edgeProbe[name].push(frame);
            }
          }
        })();
    }""", {"path": PREFIX + path, "name": name})
    page.wait_for_function("name=>window.edgeProbe[name].some(x=>x.startsWith('event: ready'))", arg=name)


def websocket_echo(page, path):
    return page.evaluate("""path=>new Promise((resolve,reject)=>{
      const socket=new WebSocket(location.origin.replace('https:','wss:')+path);
      const timeout=setTimeout(()=>{socket.close();reject(Error('websocket timeout'))},5000);
      socket.onopen=()=>socket.send('probe'); socket.onerror=()=>reject(Error('websocket failed'));
      socket.onmessage=event=>{clearTimeout(timeout); resolve(event.data); socket.close()};
    })""", PREFIX + path)


def check_browser(mode):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path="/usr/bin/chromium", args=[
            "--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking",
        ])
        try:
            context = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 1000})
            context.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith(ORIGIN + "/") else route.abort())
            seen = Counter()
            response_protocols = Counter()

            def page(name):
                p = context.new_page()
                session = context.new_cdp_session(p)
                session.send("Network.enable")

                def received(event):
                    r = event["response"]
                    path = urlsplit(r["url"]).path.removeprefix(PREFIX)
                    response_protocols[(name, path, r.get("protocol"), r["status"])] += 1
                    if path in STREAMS:
                        seen[(name, path, r.get("protocol"))] += 1

                session.on("Network.responseReceived", received)
                return p

            chat = page("A")
            chat.goto(ORIGIN + "/")
            chat.locator("#token").fill(TOKEN)
            chat.locator("#login-form button").click()
            chat.locator("#operator-chat-input").wait_for()
            home = page("B")
            home.goto(ORIGIN + "/#personalization")
            panel = home.get_by_role("region", name="互动家园", exact=True)
            panel.get_by_role("button", name="互动家园", exact=True).click()
            slot = panel.get_by_label("摆放位置")
            if mode == "h2":
                expect(slot).to_have_value("window")
            chat.bring_to_front()
            chat.locator("#operator-chat-input").fill(HOME_COMMAND)
            start = time.monotonic()
            chat.locator("#operator-chat-send").click()
            cards = chat.locator(".operator-chat-card [data-resource-proposal]")
            if mode == "h1":
                try:
                    expect(cards).to_have_count(1, timeout=3500)
                except AssertionError:
                    history = context.request.get(ORIGIN + "/api/v1/agent/chat").json()
                    assert history["turns"] == []
                    assert not any(p == "/api/v1/agent/chat/stream" for _, p, _, _ in response_protocols)
                else:
                    raise AssertionError("prior H1 condition did not reproduce")
                home.close()
                released = time.monotonic()
                expect(cards).to_have_count(1, timeout=7000)
                assert len(browser_json(chat, "/api/v1/agent/chat")["turns"]) == 1
                print("H1 original queued request recovered after closing B", round(time.monotonic() - released, 3))
                return

            expect(cards).to_have_count(1)
            print("H2 first independent request", round(time.monotonic() - start, 3))
            deadline = time.monotonic() + 5
            while not all(seen[(n, p, "h2")] for n in ("A", "B") for p in STREAMS):
                assert time.monotonic() < deadline, dict(seen)
                chat.wait_for_timeout(40)
            observe_stream(home, STREAMS[0], "control")
            observe_stream(home, STREAMS[2], "call")
            cards.last.get_by_role("button", name="确认执行修改", exact=True).click()
            expect(cards.last).to_contain_text("已执行")
            home.bring_to_front()
            expect(slot).to_have_value("bedside")
            home.wait_for_function("window.edgeProbe.control.some(x=>x.startsWith('event: control_updated'))")

            call = browser_json(chat, "/api/v1/agent/private-call/calls", "POST", {"topic": "isolated transport"})
            call_id = call["call_id"]
            assert call["state"] == "active"
            home.wait_for_function("id=>window.edgeProbe.call.some(x=>x.includes(id)&&x.startsWith('event: call_state'))", arg=call_id)
            ended = browser_json(chat, f"/api/v1/agent/private-call/calls/{call_id}/end", "POST", {})
            assert ended["state"] == "ended"
            home.wait_for_function("id=>window.edgeProbe.call.filter(x=>x.includes(id)&&x.startsWith('event: call_state')).length>=2", arg=call_id)

            assert websocket_echo(chat, "/v1/realtime") == "echo:probe"
            assert websocket_echo(chat, "/v1/avatar/sessions/isolated/events") == "echo:probe"
            media = chat.evaluate("""async path=>{const r=await fetch(path,{headers:{Range:'bytes=0-5'}});
                const bytes=new Uint8Array(await r.arrayBuffer());return [r.status,String.fromCharCode(...bytes.slice(0,6)),bytes.length];}""", PREFIX + "/assets/whale/idle.gif")
            assert media[0] == 206 and media[1] in {"GIF87a", "GIF89a"} and media[2] == 6, media

            # Both tabs stay open, switch B to Chat for two independent proposals.
            home.goto(ORIGIN + "/#chat")
            home.locator("#operator-chat-input").wait_for()
            chat.locator("#operator-chat-input").fill("撤销上次家园布置修改")
            home.locator("#operator-chat-input").fill("把角色卡的说话风格改为「传输探针」")
            chat.locator("#operator-chat-send").click()
            home.locator("#operator-chat-send").click()
            home_cards = home.locator(".operator-chat-card [data-resource-proposal]")
            expect(home_cards.filter(has_text="传输探针")).to_have_count(1)
            chat.wait_for_function("document.querySelectorAll('[data-resource-proposal]').length>=2")
            history = browser_json(chat, "/api/v1/agent/chat")["turns"]
            assert len(history) == 3 and len({row["request_id"] for row in history}) == 3
            undo = next(row["card"]["data"] for row in history if row["message"] == "撤销上次家园布置修改")
            assert undo["plugin_id"] == "home_layout" and undo["status"] == "pending" and undo["undo_revision"]
            undo_card = chat.locator(f'[data-resource-proposal="{undo["id"]}"]')
            expect(undo_card).to_be_visible()
            undo_card.get_by_role("button", name="确认执行修改", exact=True).click()
            expect(undo_card).to_contain_text("已执行")
            home.wait_for_function("window.edgeProbe.control.filter(x=>x.startsWith('event: control_updated')).length>=2")
            prior = {p: seen[("B", p, "h2")] for p in STREAMS}
            home.reload()
            expect(home_cards.filter(has_text="传输探针")).to_have_count(1)
            history_after = browser_json(home, "/api/v1/agent/chat")["turns"]
            assert {row["request_id"] for row in history_after} == {row["request_id"] for row in history}
            assert browser_json(home, "/api/v1/persona/home")["items"][0]["slot"] == "window"
            deadline = time.monotonic() + 5
            while not all(seen[("B", p, "h2")] > prior[p] for p in STREAMS):
                assert time.monotonic() < deadline, dict(seen)
                home.wait_for_timeout(40)
            print("H2 streams", sum(seen.values()), "call states active/ended, media", media, "turns", len(history_after), "WS=2")
        finally:
            browser.close()


async def main():
    assert os.environ.get("AQUA_EDGE_TRANSPORT_PROBE") == "isolated", "use a disposable --network none container"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "no non-loopback network in this probe"
    assert os.getuid() == 0 and not CERT.exists() and not KEY.exists() and WEB.is_dir()
    assert not Path("/data/business").exists(), "must not mount real business data"
    CERT.parent.mkdir(parents=True, exist_ok=True)
    (CERT.parent / "callbacks").mkdir(exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(KEY), "-out", str(CERT)], check=True, capture_output=True)
    os.environ["TUBER_WEB_PREFIX"] = PREFIX
    os.environ["TUBER_ADMIN_TOKEN"] = TOKEN
    gateway = FastAPI()
    gateway_receipts = []

    @gateway.websocket("/v1/realtime")
    @gateway.websocket("/v1/avatar/sessions/isolated/events")
    async def echo(ws: WebSocket):
        assert "cookie" not in ws.headers and "authorization" not in ws.headers
        await ws.accept()
        await ws.send_text("echo:" + await ws.receive_text())
        gateway_receipts.append(ws.url.path)
        await ws.close()

    gateway_server, gateway_task = await start_server(gateway, 9030)
    try:
        for mode in ("h1", "h2"):
            with tempfile.TemporaryDirectory(prefix="edge-transport-") as directory:
                settings = Settings(root=ROOT, runtime=Path(directory))
                settings.admin_token = TOKEN
                settings.data["features"]["live_enabled"] = False
                settings.data["omni"]["base_url"] = "http://127.0.0.1:9030/v1"
                adapter = ControlledPlatform()
                with patch.object(factory, "_default_web_dist", lambda: WEB), patch.object(runtime_module, "create_llm", lambda _: NoInference()), patch.object(runtime_module, "create_chat_llm", lambda _: NoInference()), patch.object(runtime_module, "create_operation_llm", lambda _: NoInference()):
                    application = create_app(settings, adapter=adapter)
                    core, core_task = await start_server(application, 9020)
                await application.state.runtime.heartbeat.close()
                config = render_config(PREFIX, "http://127.0.0.1:9030", "18443")
                if mode == "h1":
                    config = config.replace("listen 8443 ssl http2;", "listen 8443 ssl;")
                path = Path(directory) / "nginx.conf"
                path.write_text(config)
                subprocess.run(["/usr/sbin/nginx", "-t", "-c", str(path)], check=True)
                edge = subprocess.Popen(["/usr/sbin/nginx", "-c", str(path), "-g", "daemon off;"])
                try:
                    await asyncio.to_thread(wait_nginx, edge)
                    picked = alpn(["h2", "http/1.1"])
                    assert picked == ("h2" if mode == "h2" else "http/1.1"), picked
                    assert alpn(["http/1.1"]) == "http/1.1"
                    print(mode, "ALPN", picked, "H1 health", await asyncio.to_thread(h1_health))
                    await asyncio.to_thread(check_browser, mode)
                    assert not adapter.sent
                finally:
                    edge.terminate()
                    await asyncio.to_thread(edge.wait, 10)
                    core.should_exit = True
                    await core_task
        assert sorted(gateway_receipts) == ["/v1/avatar/sessions/isolated/events", "/v1/realtime"]
        print("PASS: TLS/H1 fallback, H2 multiplex, real control and private call events, reload, media, WebSocket credential boundary; platform sends=0")
    finally:
        gateway_server.should_exit = True
        await gateway_task


if __name__ == "__main__":
    asyncio.run(main())