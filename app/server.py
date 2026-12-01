"""Giao diện web của Auto-ERP: điều khiển trình đọc Zalo và hiển thị tin nhắn realtime."""
from __future__ import annotations

import asyncio
import pathlib
import threading
import time
import webbrowser
from collections import deque
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
import yaml
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import groups_store
from .request_parser import parse_request
from .zalo_reader import ZaloReader

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = pathlib.Path(__file__).resolve().parent / "static"
CFG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
GROUPS_FILE = ROOT / "groups.json"
# Nhóm mặc định (config.yaml) luôn có sau mỗi lần chạy; groups.json chỉ chứa phần người dùng thêm / chỉnh ưu tiên
DEFAULTS = groups_store.clean(CFG.get("groups", []))
BUILTIN = {groups_store.name_key(g["name"]) for g in DEFAULTS}
CFG["builtin_keys"] = sorted(BUILTIN)
CFG["react_history"] = str(ROOT / "reacted.json")   # chỉ lưu mã tin đã thả reaction, không lưu nội dung
CFG["groups"] = groups_store.load(GROUPS_FILE, DEFAULTS)

# Mã nguồn đổi sau khi tool khởi động -> báo trên giao diện để người dùng chạy lại (tránh lỗi 404 do chạy bản cũ)
STARTED = time.time()
WATCHED = [ROOT / "config.yaml", *ROOT.joinpath("app").glob("*.py"), *ROOT.joinpath("app", "js").glob("*.js")]


def is_stale() -> bool:
    try:
        return any(p.stat().st_mtime > STARTED for p in WATCHED if p.exists())
    except OSError:
        return False


class Hub:
    """Giữ trạng thái hiện tại (chỉ trong RAM) và phát sự kiện tới các tab giao diện."""

    def __init__(self, max_messages: int):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[asyncio.Queue] = set()
        self.status: dict = {"type": "status", "browser": "off", "login": "unknown", "watching": False}
        self.groups: dict = {"type": "groups", "items": []}
        self.groups_cfg: dict = {"type": "groups_cfg", "items": []}
        self.visible: dict = {"type": "visible", "items": []}
        self.messages: deque = deque(maxlen=max_messages)
        self.logs: deque = deque(maxlen=300)
        self.diagnose: dict | None = None

    def emit(self, ev: dict):  # gọi được từ mọi thread
        if self.loop:
            self.loop.call_soon_threadsafe(self._handle, ev)

    def _handle(self, ev: dict):
        t = ev.get("type")
        if t == "status":
            self.status = ev
        elif t == "groups":
            self.groups = ev
        elif t == "groups_cfg":
            self.groups_cfg = ev
        elif t == "visible":
            self.visible = ev
        elif t == "reaction":
            for m in reversed(self.messages):        # cập nhật trạng thái thả like ngay trên thẻ tin
                if m["id"] == ev["id"]:
                    m["reaction"] = {k: ev.get(k, "") for k in ("state", "error", "how", "at")}
                    break
        elif t == "message":
            self.messages.append(ev)
        elif t == "log":
            self.logs.append(ev)
        elif t == "diagnose":
            self.diagnose = ev
        self._broadcast(ev)

    def _broadcast(self, ev: dict):
        for q in list(self.clients):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass

    def snapshot(self) -> dict:
        return {
            "type": "snapshot",
            "status": self.status,
            "groups": self.groups,
            "groups_cfg": self.groups_cfg,
            "visible": self.visible,
            "messages": list(self.messages),
            "logs": list(self.logs),
            "diagnose": self.diagnose,
        }

    def clear_messages(self):
        self.messages.clear()
        self._broadcast({"type": "cleared"})


hub = Hub(CFG["watch"].get("max_messages_in_ui", 500))
reader = ZaloReader(CFG, hub.emit, ROOT / "debug")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    reader._status()
    reader.emit_groups_cfg()
    yield
    await asyncio.to_thread(reader.shutdown)


app = FastAPI(title="Auto-ERP", lifespan=lifespan)
ALLOWED_HOSTS = {f"{CFG['server']['host']}:{CFG['server']['port']}", f"localhost:{CFG['server']['port']}"}


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    # Chặn trang web lạ gọi API cục bộ (CSRF)
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and origin.split("://", 1)[-1] not in ALLOWED_HOSTS:
        return JSONResponse({"ok": False, "error": "origin not allowed"}, status_code=403)
    return await call_next(request)


async def _run(coro):
    await asyncio.wrap_future(reader.submit(coro))
    return {"ok": True}


@app.get("/")
async def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if is_stale():
        html = html.replace("</head>", "<script>window.STALE = true;</script></head>", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.get("/api/state")
async def state():
    return hub.snapshot()


@app.post("/api/browser/open")
async def browser_open():
    return await _run(reader.open_browser())


@app.post("/api/browser/close")
async def browser_close():
    return await _run(reader.close_browser())


@app.post("/api/watch/start")
async def watch_start():
    return await _run(reader.start_watch())


@app.post("/api/watch/stop")
async def watch_stop():
    return await _run(reader.stop_watch())


@app.post("/api/diagnose")
async def diagnose():
    return await _run(reader.diagnose())


class Settings(BaseModel):
    mode: Literal["preview", "open"] | None = None
    react_mode: Literal["off", "manual", "auto"] | None = None


@app.post("/api/settings")
async def settings(s: Settings):
    if s.mode is not None:
        await _run(reader.update_settings(s.mode))
    if s.react_mode is not None:
        await _run(reader.set_react_mode(s.react_mode))
    return {"ok": True}


class ReactBody(BaseModel):
    id: str


@app.post("/api/react")
async def react(body: ReactBody):
    """Thả like vào tin yêu cầu đúng cú pháp (bấm nút trên thẻ tin)."""
    ev = next((m for m in reversed(hub.messages) if m["id"] == body.id), None)
    if ev is None:
        return JSONResponse({"ok": False, "error": "Không tìm thấy tin (có thể đã bị xóa khỏi màn hình)"}, status_code=404)
    res = await asyncio.wrap_future(reader.submit(reader.react_manual(dict(ev))))
    if not res["ok"]:
        return JSONResponse(res, status_code=400)
    return res


class GroupItem(BaseModel):
    name: str
    priority: bool = False


class GroupsBody(BaseModel):
    groups: list[GroupItem]


@app.get("/api/groups")
async def groups_get():
    return hub.groups_cfg


@app.put("/api/groups")
async def groups_put(body: GroupsBody):
    try:
        items = groups_store.merge_defaults(groups_store.clean([g.model_dump() for g in body.groups]), DEFAULTS)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    try:
        await asyncio.to_thread(groups_store.save, GROUPS_FILE, items)
    except OSError as e:
        return JSONResponse({"ok": False, "error": f"Không ghi được groups.json: {e}"}, status_code=500)
    await _run(reader.set_groups(items))
    return {"ok": True, "groups": [{**g, "builtin": groups_store.name_key(g["name"]) in BUILTIN} for g in items]}


class ParseBody(BaseModel):
    text: str = ""
    sender: str = ""


@app.post("/api/parse")
async def parse(body: ParseBody):
    """Kiểm tra thử một tin nhắn có đúng cú pháp yêu cầu mở chứng từ không (không đụng tới Zalo / ERP)."""
    return parse_request(body.text[:2000], CFG.get("request"), source="open", sender=body.sender[:100])


@app.post("/api/messages/clear")
async def messages_clear():
    hub.clear_messages()
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    origin = ws.headers.get("origin", "")
    if origin and origin.split("://", 1)[-1] not in ALLOWED_HOSTS:
        await ws.close(code=1008)
        return
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue(maxsize=2000)
    hub.clients.add(q)
    try:
        await ws.send_json(hub.snapshot())

        async def pump():
            while True:
                await ws.send_json(await q.get())

        async def drain():
            while True:
                await ws.receive_text()

        tasks = {asyncio.create_task(pump()), asyncio.create_task(drain())}
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            t.exception()  # tab giao diện đóng -> bỏ qua lỗi ngắt kết nối
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(q)


def main():
    host, port = CFG["server"]["host"], int(CFG["server"]["port"])
    url = f"http://{host}:{port}"
    print(f"Auto-ERP đang chạy tại {url}  (Ctrl+C để dừng)")
    if CFG["server"].get("open_ui_on_start", True):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
