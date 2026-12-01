"""Điều khiển trình duyệt Zalo Web bằng Playwright, CHỈ đọc tin nhắn chưa đọc của các nhóm được chỉ định.

Nguyên tắc bảo mật:
- Người dùng tự đăng nhập (quét QR) trong cửa sổ trình duyệt.
- Trình duyệt dùng hồ sơ tạm (không persistent), đóng là mất phiên.
- Tool không đọc / không lưu cookie, token, localStorage hay thông tin xác thực nào.

Trạng thái đã đọc:
- Chế độ "preview": không bấm vào nhóm -> tin VẪN CHƯA ĐỌC trên Zalo.
- Chế độ "open": bấm vào nhóm để đọc đủ -> Zalo ĐÁNH DẤU ĐÃ ĐỌC (người gửi thấy "đã xem").
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import pathlib
import re
import threading
import time as _time
import unicodedata
import uuid
from typing import Callable
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .react_store import ReactHistory
from .request_parser import parse_request
from .zalo_react import like_message

JS_DIR = pathlib.Path(__file__).parent / "js"
EXTRACT_JS = (JS_DIR / "extract.js").read_text(encoding="utf-8")
DIAG_JS = (JS_DIR / "diagnose.js").read_text(encoding="utf-8")


def _now() -> str:
    return dt.datetime.now().strftime("%H:%M:%S %d/%m/%Y")


def name_key(s: str) -> str:
    """Khóa so khớp tên nhóm: chuẩn hóa Unicode, chữ thường, bỏ mọi khoảng trắng."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", s or "")).lower()


def unread_count(s: str) -> int:
    s = (s or "").strip()
    if not s:
        return 0
    m = re.match(r"\d+", s)
    return int(m.group()) if m else 1  # badge không có số (vd "N") -> coi như 1


def describe(c: dict) -> tuple[str, str, str]:
    """(loại, người gửi, nội dung) của dòng tin cuối trong danh sách hội thoại.

    Nhóm: có tên người gửi. Cá nhân: người gửi chính là tên hội thoại nên bỏ trống, tránh lặp tên.
    """
    if c.get("isGroup"):
        return "group", (c.get("sender") or ""), (c.get("text") if c.get("sender") else c.get("preview", ""))
    return "person", "", (c.get("text") or c.get("preview", ""))


class ZaloReader:
    def __init__(self, cfg: dict, emit: Callable[[dict], None], debug_dir: pathlib.Path):
        self.cfg = cfg
        self.emit = emit
        self.debug_dir = debug_dir
        self.mode: str = cfg["watch"].get("mode", "preview")
        self.groups = self._build_groups(cfg.get("groups", []))
        self.builtin: set[str] = set(cfg.get("builtin_keys", []))   # nhóm mặc định: không xóa / đổi tên được
        self._kinds: dict[str, str] = {}                            # key -> "group" | "person" (nhận diện từ Zalo)

        # --- thả reaction vào tin yêu cầu đúng cú pháp ---
        rc = cfg.get("react") or {}
        self.react_mode: str = rc.get("mode", "manual") if rc.get("mode") in ("off", "manual", "auto") else "manual"
        self._react_cfg = {
            "emoji_code": rc.get("emoji_code") or "/-strong",
            "min_interval": float(rc.get("min_interval_seconds", 4)),
            "max_per_hour": int(rc.get("max_per_hour", 60)),
        }
        self._react_hist = ReactHistory(cfg.get("react_history"))
        self._react_queue: list[dict] = []
        self._react_busy: dict[str, str] = {}     # id tin -> "queued" | "working"
        self._react_done_at: list[float] = []     # thời điểm các lần thả gần đây (giới hạn theo giờ)
        self._last_react = 0.0

        self.browser_state = "off"   # off | starting | on
        self.login = "unknown"       # unknown | no | yes
        self.watching = False

        self._pw = self._browser = self._context = self._page = None
        self._tick_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._last_error = ""
        self._reset_tracking()

        # Playwright chạy trong 1 thread riêng với event loop riêng
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="zalo-reader", daemon=True).start()

    # ------------------------------------------------------------------ tiện ích
    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    @staticmethod
    def _build_groups(items) -> list[dict]:
        return [
            {"name": g["name"], "key": name_key(g["name"]), "priority": bool(g.get("priority"))}
            for g in items
        ]

    def emit_groups_cfg(self):
        self.emit({"type": "groups_cfg",
                   "items": [{"name": g["name"], "priority": g["priority"], "builtin": g["key"] in self.builtin}
                             for g in self.groups]})

    async def set_groups(self, items: list[dict]):
        """Đổi danh sách nhóm theo dõi ngay khi tool đang chạy (items đã được groups_store.clean kiểm tra)."""
        old = {g["key"]: g for g in self.groups}
        self.groups = self._build_groups(items)
        keep = {g["key"] for g in self.groups}
        for k in [k for k in self._sig if k not in keep]:   # nhóm bị xóa -> bỏ trạng thái theo dõi
            self._sig.pop(k, None)
            self._seen.pop(k, None)
            self._known.discard(k)       # thêm lại sau này sẽ ghi mốc lại, không phát tin tồn
        if self._active_key not in keep:
            self._active_key = None
        self._groups_sig = None                              # ép vẽ lại bảng trạng thái nhóm
        self.emit_groups_cfg()
        added = [g["name"] for g in self.groups if g["key"] not in old]
        removed = [g["name"] for k, g in old.items() if k not in keep]
        self._log(f"Đã lưu danh sách nhóm: {len(self.groups)} nhóm"
                  + (f", thêm: {', '.join(added)}" if added else "")
                  + (f", bỏ: {', '.join(removed)}" if removed else "") + ".")

    def _reset_tracking(self):
        self._sig: dict[str, tuple] = {}
        self._seen: dict[str, dict[str, None]] = {}
        self._groups_sig = None
        self._visible_sig = None
        self._active_key: str | None = None  # nhóm tool đang mở (chế độ open)
        # Mốc "Bật đọc tin": lượt quét đầu tiên chỉ ghi mốc, KHÔNG phát tin tồn từ trước.
        self._known: set[str] = set()                 # nhóm đã ghi mốc
        self._started_at: dt.datetime | None = None   # giờ ghi mốc (làm tròn xuống phút)

    def _msg_before_start(self, t: str) -> bool:
        """True nếu giờ hiển thị của tin chắc chắn SỚM HƠN mốc bật đọc (không đọc được giờ -> False)."""
        if not self._started_at:
            return False
        t = (t or "").strip()
        mt = re.search(r"\b(\d{1,2}):(\d{2})\b", t)
        if not mt:
            return False
        hh, mm = int(mt.group(1)), int(mt.group(2))
        now = dt.datetime.now()
        md = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
        try:
            if md:
                y = int(md.group(3)) if md.group(3) else now.year
                y += 2000 if y < 100 else 0
                ts = dt.datetime(y, int(md.group(2)), int(md.group(1)), hh, mm)
                if not md.group(3) and ts > now + dt.timedelta(minutes=5):
                    ts = ts.replace(year=ts.year - 1)       # "dd/mm" lớn hơn hôm nay -> năm ngoái
            else:
                ts = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if ts > now + dt.timedelta(minutes=5):      # HH:MM ở tương lai -> của hôm qua
                    ts -= dt.timedelta(days=1)
        except ValueError:
            return False
        return ts < self._started_at

    def _status(self):
        self.emit({
            "type": "status",
            "browser": self.browser_state,
            "login": self.login,
            "watching": self.watching,
            "mode": self.mode,
            "react_mode": self.react_mode,
        })

    def _log(self, text: str, level: str = "info"):
        self.emit({"type": "log", "level": level, "text": text, "at": _now()})

    def _js_cfg(self) -> dict:
        return {
            "selectors": self.cfg["selectors"],
            "max_pane_messages": self.cfg["watch"].get("max_pane_messages", 30),
            "groups": [g["name"] for g in self.groups],
        }

    def _match_group(self, conv_name: str) -> dict | None:
        k = name_key(conv_name)
        if not k:
            return None
        for g in self.groups:
            if k == g["key"]:
                return g
        # tên bị cắt "…" trên giao diện
        stripped = k.rstrip(".…")
        if stripped != k and len(stripped) >= 8:
            for g in self.groups:
                if g["key"].startswith(stripped):
                    return g
        return None

    def _message(self, g: dict, *, sender, text, time, source, unread=0, missed=0, msg_id=""):
        ev = {
            "type": "message",
            "id": uuid.uuid4().hex[:12],
            "group": g["name"],
            "group_key": g["key"],
            "msg_id": msg_id,
            "kind": self._kinds.get(g["key"], "group"),
            "priority": g["priority"],
            "sender": sender,
            "text": text,
            "parsed": parse_request(text, self.cfg.get("request"), source=source,
                                    # chat cá nhân: người gửi chính là tên hội thoại
                                    sender=sender or (g["name"] if self._kinds.get(g["key"]) == "person" else "")),
            "time": time,
            "source": source,
            "unread": unread,
            "missed": missed,
            "at": _now(),
        }
        self.emit(ev)
        # Chế độ tự động: tin đúng cú pháp + biết mã tin (chỉ có khi đọc ở chế độ "open") -> xếp hàng thả like
        if self.react_mode == "auto" and ev["parsed"]["status"] == "request" and msg_id:
            self._enqueue_react(ev)

    # ------------------------------------------------------------------ trình duyệt
    async def open_browser(self):
        if self._browser and self._browser.is_connected():
            if self._page and not self._page.is_closed():
                await self._page.bring_to_front()
            return
        self.browser_state = "starting"
        self.login = "unknown"
        self._status()
        b = self.cfg["browser"]
        try:
            self._pw = await async_playwright().start()
            kw = {"headless": bool(b.get("headless", False)), "args": ["--start-maximized"]}
            if b.get("channel") and b["channel"] != "chromium":
                kw["channel"] = b["channel"]
            self._browser = await self._pw.chromium.launch(**kw)
            self._browser.on("disconnected", lambda _b: asyncio.ensure_future(self._on_disconnected()))
            # Context mới, không storage_state -> không mang theo / không lưu phiên đăng nhập
            self._context = await self._browser.new_context(no_viewport=True, locale="vi-VN")
            self._page = await self._context.new_page()
            await self._page.goto(b["zalo_url"], wait_until="domcontentloaded")
        except Exception as e:  # noqa: BLE001
            self._log(f"Không mở được trình duyệt: {e}", "error")
            await self._cleanup()
            return
        self.browser_state = "on"
        self._status()
        self._log("Đã mở Zalo Web. Hãy đăng nhập (quét QR) trong cửa sổ trình duyệt.")
        self._tick_task = asyncio.create_task(self._tick_loop())

    async def close_browser(self):
        if self.browser_state == "off":
            return
        await self._cleanup()
        self._log("Đã đóng trình duyệt. Phiên đăng nhập Zalo đã bị xóa cùng hồ sơ tạm.")

    async def _on_disconnected(self):
        if self.browser_state != "off":
            self._log("Cửa sổ trình duyệt đã bị đóng.", "warn")
            await self._cleanup()

    async def _cleanup(self):
        self.browser_state = "off"
        self.login = "unknown"
        self.watching = False
        if self._tick_task and self._tick_task is not asyncio.current_task():
            self._tick_task.cancel()
        self._tick_task = None
        for closer in (
            lambda: self._browser.close() if self._browser else None,
            lambda: self._pw.stop() if self._pw else None,
        ):
            try:
                c = closer()
                if c:
                    await c
            except Exception:  # noqa: BLE001
                pass
        self._pw = self._browser = self._context = self._page = None
        self._cancel_all_react("Đã đóng trình duyệt")
        self._reset_tracking()
        self.emit({"type": "visible", "items": []})
        self._status()

    def shutdown(self):
        try:
            self.submit(self.close_browser()).result(timeout=10)
        except Exception:  # noqa: BLE001
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)

    # ------------------------------------------------------------------ điều khiển đọc
    async def start_watch(self):
        if self.browser_state != "on":
            self._log("Chưa mở trình duyệt Zalo Web.", "warn")
            return
        self._reset_tracking()
        self.watching = True
        self._status()
        what = "KHÔNG đánh dấu đã đọc" if self.mode == "preview" else "SẼ đánh dấu đã đọc"
        if self.login != "yes":
            self._log("Đã bật đọc tin – sẽ bắt đầu ngay khi bạn đăng nhập xong Zalo.")
        self._log(f"Theo dõi {len(self.groups)} nhóm. Chỉ báo tin ĐẾN SAU lúc bật đọc, tin tồn từ trước bị bỏ qua. "
                  f"Chế độ {self.mode}: {what}.")

    async def stop_watch(self):
        self.watching = False
        self._status()
        self._log("Đã dừng đọc tin.")

    async def update_settings(self, mode: str | None):
        if mode in ("preview", "open"):
            self.mode = mode
        self._active_key = None    # giữ nguyên mốc bật đọc: đổi chế độ không làm phát lại tin cũ
        self._status()
        what = "KHÔNG đánh dấu đã đọc" if self.mode == "preview" else "SẼ đánh dấu đã đọc"
        self._log(f"Chế độ đọc: {self.mode} ({what}).", "info" if self.mode == "preview" else "warn")

    # ------------------------------------------------------------------ vòng lặp
    async def _tick_loop(self):
        while True:
            try:
                async with self._lock:
                    await self._tick()
                    await self._process_react()
                self._last_error = ""
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                msg = str(e).splitlines()[0][:200]
                if msg != self._last_error:  # tránh spam cùng một lỗi
                    self._last_error = msg
                    self._log(f"Lỗi khi đọc trang: {msg}", "warn")
            await asyncio.sleep(max(1.0, float(self.cfg["watch"].get("poll_seconds", 3))))

    def _current_page(self):
        if self._page and not self._page.is_closed():
            return self._page
        pages = self._context.pages if self._context else []
        self._page = pages[-1] if pages else None
        return self._page

    async def _tick(self):
        page = self._current_page()
        if not page:
            return
        data = await page.evaluate(EXTRACT_JS, {"cfg": self._js_cfg(), "what": "list"})
        host = urlparse(page.url).hostname or ""
        login = "yes" if (host == "chat.zalo.me" and data.get("loggedIn")) else "no"
        if login != self.login:
            self.login = login
            self._status()
            self._log("Đã đăng nhập Zalo." if login == "yes" else "Zalo chưa đăng nhập – hãy quét QR.")
        # Tên các hội thoại đang hiện trên Zalo -> để giao diện cho chọn nhanh khi thêm nhóm (chỉ tên, chỉ trong RAM)
        names = [c["name"] for c in data.get("conversations", []) if c.get("name")] if login == "yes" else []
        if names != self._visible_sig:
            self._visible_sig = names
            self.emit({"type": "visible", "items": names})
        if login == "yes" and self.watching:
            await self._scan(data)

    async def _scan(self, data: dict):
        found: dict[str, dict] = {}
        for c in data.get("conversations", []):
            g = self._match_group(c["name"])
            if g and g["key"] not in found:
                found[g["key"]] = c

        for k, c in found.items():
            self._kinds[k] = describe(c)[0]
        panel = []
        for g in self.groups:
            c = found.get(g["key"])
            panel.append({
                "name": g["name"], "priority": g["priority"], "found": bool(c),
                "kind": self._kinds.get(g["key"], "group"),
                "unread": unread_count(c["unread"]) if c else 0,
                "preview": c["preview"] if c else "", "time": c["time"] if c else "",
            })
        gsig = json.dumps(panel, ensure_ascii=False)
        if gsig != self._groups_sig:
            self._groups_sig = gsig
            self.emit({"type": "groups", "items": panel, "total_visible": len(data.get("conversations", []))})

        first = self._started_at is None
        if first:
            self._started_at = dt.datetime.now().replace(second=0, microsecond=0)
        skipped: list[str] = []
        for g in self.groups:
            c = found.get(g["key"])
            if not c:
                continue
            key = g["key"]
            n = unread_count(c["unread"])
            sig = (c["preview"], c["time"], n)

            # Lần đầu thấy nhóm kể từ lúc bật đọc: CHỈ ghi mốc, không phát tin (đó là tin tồn từ trước)
            if key not in self._known:
                self._known.add(key)
                self._sig[key] = sig
                if n:
                    skipped.append(f"{g['name']} ({n})")
                continue

            old = self._sig.get(key)
            self._sig[key] = sig
            if old == sig:
                continue

            # Chế độ open: nhóm tool đang mở sẵn thì Zalo không hiện số chưa đọc -> đọc thẳng khung chat
            if self.mode == "open" and key == self._active_key and n == 0 and old is not None:
                if await self._read_pane(g) is False:
                    self._sig[key] = old     # đọc lỗi -> lượt sau thử lại
                continue
            if n == 0:
                continue  # không có tin chưa đọc -> bỏ qua (tin cũ / đã đọc)

            old_n = old[2] if old else 0
            new_count = n - old_n if n > old_n else 1   # chỉ phần tin TĂNG THÊM so với mốc
            if self.mode == "open":
                if await self._open_and_read(data["convSelector"], g, c, new_count) is False:
                    self._sig[key] = old     # đọc lỗi -> lượt sau thử lại
            else:
                _kind, sender, text = describe(c)
                self._message(g, sender=sender, text=text, time=c["time"], source="preview",
                              unread=n, missed=max(0, new_count - 1))

        if first or skipped:
            self._log(f"Đã ghi mốc lúc {self._started_at:%H:%M %d/%m/%Y}. "
                      + (f"Bỏ qua tin tồn từ trước ở: {', '.join(skipped)}. " if skipped else "")
                      + "Từ giờ chỉ báo tin đến sau mốc này.")

    async def _open_and_read(self, conv_selector: str, g: dict, c: dict, n: int) -> bool:
        await self._page.locator(conv_selector).nth(c["index"]).click()
        await self._page.wait_for_timeout(int(self.cfg["watch"].get("open_wait_ms", 1200)))
        self._active_key = g["key"]
        return await self._read_pane(g, last_n=n)

    async def _read_pane(self, g: dict, last_n: int | None = None) -> bool:
        """Đọc khung chat. False = đọc hỏng (sai hội thoại) -> nơi gọi trả chữ ký về để lượt sau thử lại."""
        d = await self._page.evaluate(EXTRACT_JS, {"cfg": self._js_cfg(), "what": "messages"})
        title = d.get("activeTitle", "")
        if self.cfg["watch"].get("verify_title", True) and title and name_key(title) != g["key"]:
            self._log(f"Bỏ qua: hội thoại đang mở “{title}” không phải “{g['name']}”.", "warn")
            self._active_key = None
            return False
        msgs = d.get("messages") or []
        if not msgs:
            self._log(f"Không đọc được tin trong “{g['name']}” – kiểm tra selector msg_item (nút Chẩn đoán).", "warn")
            return True

        seen = self._seen.setdefault(g["key"], {})
        others = [m for m in msgs if not m.get("mine")]
        candidates = others[-last_n:] if last_n else others
        new = []
        old_cnt = 0
        for m in msgs:
            mk = m["id"] or f"{m['sender']}|{m['text']}|{m['time']}"
            is_new = mk not in seen and m in candidates
            seen[mk] = None
            if is_new and self._msg_before_start(m["time"]):   # giờ tin sớm hơn mốc bật đọc -> tin cũ
                old_cnt += 1
                continue
            if is_new:
                new.append(m)
        while len(seen) > 2000:
            seen.pop(next(iter(seen)))
        if old_cnt:
            self._log(f"“{g['name']}”: bỏ {old_cnt} tin có giờ sớm hơn lúc bật đọc.")
        for m in new:
            self._message(g, sender=m["sender"], text=m["text"], time=m["time"], source="open",
                          unread=last_n or 0, msg_id=m["id"])
        return True

    # ------------------------------------------------------------------ thả reaction
    def _set_react(self, ev_id: str, state: str, error: str = "", how: str = ""):
        if state in ("done", "failed", "cancelled"):
            self._react_busy.pop(ev_id, None)
        else:
            self._react_busy[ev_id] = state
        self.emit({"type": "reaction", "id": ev_id, "state": state, "error": error, "how": how, "at": _now()})

    def _cancel_all_react(self, why: str):
        for job in self._react_queue:
            self._set_react(job["id"], "cancelled", why)
        self._react_queue.clear()

    async def set_react_mode(self, mode: str):
        if mode not in ("off", "manual", "auto"):
            return
        self.react_mode = mode
        if mode == "off":
            self._cancel_all_react("Đã tắt thả reaction")
        self._status()
        label = {"off": "TẮT", "manual": "Duyệt tay (bấm nút trên từng tin)", "auto": "TỰ ĐỘNG"}[mode]
        self._log(f"Thả {self._react_cfg['emoji_code']} khi đúng cú pháp: {label}.", "warn" if mode == "auto" else "info")
        if mode != "off" and self.mode != "open":
            self._log("Lưu ý: thả reaction cần chế độ đọc “Mở hội thoại” (Xem trước không có mã từng tin).", "warn")

    def _enqueue_react(self, ev: dict) -> tuple[bool, str]:
        """Xếp hàng thả like cho một tin. Trả (ok, lý do nếu không được)."""
        if self.react_mode == "off":
            return False, "Đang tắt thả reaction"
        if (ev.get("parsed") or {}).get("status") != "request":
            return False, "Chỉ thả cho tin đúng cú pháp"
        if not ev.get("msg_id"):
            return False, "Tin này đọc ở chế độ Xem trước nên không có mã tin — chuyển sang “Mở hội thoại”"
        if ev["id"] in self._react_busy:
            return False, "Tin này đang được xử lý"
        key = ReactHistory.key(ev["group_key"], ev["msg_id"])
        if self._react_hist.has(key):
            self._set_react(ev["id"], "done", "Đã thả từ trước (đã ghi nhớ), không thả lại", "history")
            return True, ""
        self._react_queue.append({"id": ev["id"], "group": ev["group"], "group_key": ev["group_key"],
                                  "msg_id": ev["msg_id"], "key": key})
        self._set_react(ev["id"], "queued")
        return True, ""

    async def react_manual(self, ev: dict) -> dict:
        ok, why = self._enqueue_react(ev)
        return {"ok": ok, "error": why}

    async def _process_react(self):
        """Xử lý tối đa 1 tin mỗi chu kỳ, có giãn cách + giới hạn theo giờ. Chạy trong khóa của vòng lặp đọc tin."""
        if not self._react_queue or self.browser_state != "on" or self.login != "yes":
            return
        now = _time.monotonic()
        if now - self._last_react < self._react_cfg["min_interval"]:
            return
        self._react_done_at = [t for t in self._react_done_at if now - t < 3600]
        if len(self._react_done_at) >= self._react_cfg["max_per_hour"]:
            job = self._react_queue.pop(0)
            self._set_react(job["id"], "failed", f"Đã đủ giới hạn {self._react_cfg['max_per_hour']} lượt thả mỗi giờ")
            return
        job = self._react_queue.pop(0)
        self._set_react(job["id"], "working")
        try:
            res = await self._do_react(job)
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "error": f"Lỗi: {str(e).splitlines()[0][:160]}"}
        self._last_react = _time.monotonic()
        self._react_done_at.append(self._last_react)
        if res["ok"]:
            self._react_hist.add(job["key"])
            self._set_react(job["id"], "done", how=res.get("how", ""))
            self._log(f"Đã thả {self._react_cfg['emoji_code']} vào tin yêu cầu trong “{job['group']}”.")
        else:
            self._set_react(job["id"], "failed", res["error"])
            self._log(f"Không thả được reaction trong “{job['group']}”: {res['error']}", "warn")
            if res.get("dump"):
                self.debug_dir.mkdir(parents=True, exist_ok=True)
                path = self.debug_dir / f"react-{dt.datetime.now():%Y%m%d-%H%M%S}.html"
                path.write_text(res["dump"], encoding="utf-8")
                self._log(f"Đã lưu cấu trúc vùng reaction (không có nội dung tin) tại {path} để chỉnh selector.")

    async def _active_title(self) -> str:
        d = await self._page.evaluate(EXTRACT_JS, {"cfg": self._js_cfg(), "what": "messages"})
        return d.get("activeTitle", "")

    async def _do_react(self, job: dict) -> dict:
        page = self._current_page()
        if not page:
            return {"ok": False, "error": "Chưa mở trình duyệt"}
        # 1) Mở đúng hội thoại (nếu đang ở hội thoại khác)
        if name_key(await self._active_title()) != job["group_key"]:
            data = await page.evaluate(EXTRACT_JS, {"cfg": self._js_cfg(), "what": "list"})
            conv = next((c for c in data.get("conversations", [])
                         if (self._match_group(c["name"]) or {}).get("key") == job["group_key"]), None)
            if not conv:
                return {"ok": False, "error": "Không thấy hội thoại này trong danh sách bên trái của Zalo"}
            await page.locator(data["convSelector"]).nth(conv["index"]).click()
            await page.wait_for_timeout(int(self.cfg["watch"].get("open_wait_ms", 1200)))
            title = await self._active_title()
            if name_key(title) != job["group_key"]:
                return {"ok": False, "error": f"Mở nhầm hội thoại “{title}”, đã dừng để không thả nhầm"}
        self._active_key = job["group_key"]
        # 2) Thả vào đúng tin
        return await like_message(page, self.cfg["selectors"], job["msg_id"], self._react_cfg["emoji_code"])

    # ------------------------------------------------------------------ chẩn đoán
    async def diagnose(self):
        page = self._current_page()
        if not page:
            self._log("Chưa mở trình duyệt.", "warn")
            return
        async with self._lock:
            d = await page.evaluate(DIAG_JS, {"cfg": self._js_cfg()})
            parsed = await page.evaluate(EXTRACT_JS, {"cfg": self._js_cfg(), "what": "list"})
        snapshot = d.pop("snapshot", "")
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        path = self.debug_dir / f"dom-{dt.datetime.now():%Y%m%d-%H%M%S}.html"
        path.write_text(snapshot, encoding="utf-8")
        d["snapshot_file"] = str(path)
        d["parsed_sample"] = [
            {**c, "matched_group": (self._match_group(c["name"]) or {}).get("name")}
            for c in parsed.get("conversations", [])[:12]
        ]
        self.emit({"type": "diagnose", "result": d})
        self._log(f"Đã chẩn đoán. Ảnh chụp DOM (đã làm sạch) lưu tại {path}")
