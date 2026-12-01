"""Thả reaction (like) vào ĐÚNG một tin nhắn trong hội thoại Zalo Web đang mở.

Chỉ thao tác bên trong phần tử của tin có mã `msg_id` (ví dụ "bb_msg_id_1796006482120"), nên không thể
lỡ tay thả vào tin khác. Sau khi bấm luôn kiểm tra Zalo đã ghi nhận chưa, không thì báo lỗi rõ ràng.

Rê chuột / bấm đều làm bằng tọa độ thật (như người dùng), KHÔNG dùng hover()/click() của Playwright vì chúng
đòi phần tử "ổn định, nhận được sự kiện chuột" và hay treo trên giao diện Zalo. Đổi lại, trước khi BẤM luôn
kiểm tra phần tử trên cùng tại điểm bấm đúng là phần tử cần bấm (tránh bấm nhầm thứ khác phía sau).
"""
from __future__ import annotations

import asyncio
import time

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

# Dấu vết trạng thái vùng reaction: class của khối + HTML của khối, TRỪ danh sách icon và hiệu ứng động
# (hai phần đó đổi mỗi khi rê chuột nên không phản ánh việc đã thả).
SIGNATURE_JS = """(el, sel) => {
  const c = el.cloneNode(true);
  c.querySelectorAll(sel.skip).forEach((n) => n.remove());
  return el.className + '||' + c.innerHTML;
}"""

# HTML vùng reaction đã làm sạch (bỏ đường dẫn / style), KHÔNG chứa nội dung tin nhắn -> dùng để chẩn đoán khi lỗi
DUMP_JS = """(msg, sel) => {
  const c = msg.querySelector(sel);
  if (!c) return '';
  const k = c.cloneNode(true);
  for (const n of [k, ...k.querySelectorAll('*')]) for (const a of ['src', 'srcset', 'href', 'style']) n.removeAttribute(a);
  return k.outerHTML;
}"""

# Mô tả phần tử trên cùng tại một điểm (chỉ thẻ + id + class, không có chữ) để biết cái gì đang che
HIT_JS = """(_el, p) => {
  const e = document.elementFromPoint(p.x, p.y);
  if (!e) return '(không có phần tử nào)';
  const out = [];
  for (let n = e, i = 0; n && n !== document.body && i < 5; n = n.parentElement, i++)
    out.push(n.tagName.toLowerCase() + (n.id ? '#' + n.id.slice(0, 24) : '') + '.' + String(n.className || '').split(' ').filter(Boolean).slice(0, 2).join('.'));
  return out.join(' < ');
}"""

SKIP_SELECTOR = ".emoji-list-wrapper, .react-effect"


def _fail(error: str, dump: str = "") -> dict:
    return {"ok": False, "error": error, "dump": dump}


def _fmt_box(b) -> str:
    return "không có" if not b else f"{b['x']:.0f},{b['y']:.0f} {b['width']:.0f}x{b['height']:.0f}"


async def _center(loc, timeout_ms: int):
    """Tâm vùng hiển thị của phần tử (tọa độ trong khung nhìn) hoặc None nếu không có vùng hiển thị."""
    box = await loc.bounding_box(timeout=timeout_ms)
    if not box or box["width"] < 1 or box["height"] < 1:
        return None, box
    return (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2), box


async def _move_to(page, loc, timeout_ms: int, steps: int = 5):
    c, box = await _center(loc, timeout_ms)
    if c:
        await page.mouse.move(c[0], c[1], steps=steps)
        await page.wait_for_timeout(250)      # chờ giao diện Zalo phản ứng với rê chuột
    return c, box


async def _safe_click(page, loc, timeout_ms: int) -> str:
    """Bấm vào giữa phần tử bằng chuột thật. Trả "" nếu bấm được, ngược lại là lý do KHÔNG bấm."""
    c, box = await _center(loc, timeout_ms)
    if not c:
        return f"không có vùng hiển thị ({_fmt_box(box)})"
    point = {"x": c[0], "y": c[1]}
    on_top = await loc.evaluate("(el, p) => { const t = document.elementFromPoint(p.x, p.y); return !!t && el.contains(t); }", point)
    if not on_top:
        return "bị che bởi: " + await loc.evaluate(HIT_JS, point)
    await page.mouse.move(c[0], c[1], steps=5)
    await page.mouse.click(c[0], c[1])
    return ""


async def like_message(page, S: dict, msg_id: str, emoji_code: str, *, timeout_ms: int = 3000) -> dict:
    """Trả {"ok": True, "how": "list"|"quick", "verified": "class"|"markup"} hoặc {"ok": False, "error": ..., "dump": ...}."""
    step = "tìm tin"
    msg = None
    dump = ""

    def with_dump(error: str, extra: str = "") -> dict:
        head = f"<!-- bước: {step} | {error} {('| ' + extra) if extra else ''} -->\n"
        return _fail(error, head + dump)

    try:
        loc = page.locator(f'[id="{msg_id}"]')
        if await loc.count() == 0:
            return _fail("Không tìm thấy tin trong khung chat (có thể đã cuộn khỏi vùng đang hiển thị)")
        msg = loc.first

        step = "cuộn tin vào giữa khung chat"
        # Đặt tin ở GIỮA khung: danh sách icon bật lên phía trên tin, tin ở mép khung sẽ bị cắt mất
        await msg.evaluate("el => el.scrollIntoView({ block: 'center' })", timeout=timeout_ms)

        cont = msg.locator(S["react_container"]).first
        step = "tìm vùng reaction"
        if await cont.count() == 0:
            return _fail("Không thấy vùng reaction của tin này (Zalo có thể đã đổi giao diện)")
        dump = await msg.evaluate(DUMP_JS, S["react_container"])

        step = "rê chuột vào tin"
        bubble = msg.locator(S.get("msg_bubble") or "[id^='message-frame_']").first
        target = bubble if await bubble.count() else msg
        c, box = await _move_to(page, target, timeout_ms)
        if not c:
            return with_dump(f"Tin không có vùng hiển thị để rê chuột (tin: {_fmt_box(await msg.bounding_box())}, bong bóng: {_fmt_box(box)})")

        btn = cont.locator(S["react_btn"]).first
        trigger = btn.locator(S["react_trigger"]).first
        step = "chờ nút reaction hiện ra"
        try:
            await trigger.wait_for(state="visible", timeout=timeout_ms)
        except PlaywrightTimeout:
            return with_dump("Nút reaction không hiện ra khi rê chuột vào tin", "điểm rê: " + await msg.evaluate(HIT_JS, {"x": c[0], "y": c[1]}))

        step = "rê chuột vào nút reaction"
        tc, tbox = await _move_to(page, trigger, timeout_ms)
        if not tc:
            return with_dump(f"Nút reaction không có vùng hiển thị ({_fmt_box(tbox)})")

        item = btn.locator(S["react_item"]).filter(has_text=emoji_code).first
        how = "list"
        cls_before = await cont.get_attribute("class", timeout=timeout_ms) or ""
        step = "chọn icon trong danh sách"
        try:
            await item.wait_for(state="visible", timeout=timeout_ms)
            before = await cont.evaluate(SIGNATURE_JS, {"skip": SKIP_SELECTOR})
            why = await _safe_click(page, item, timeout_ms)
            if why:
                raise PlaywrightTimeout("icon " + why)
        except PlaywrightTimeout as e:
            # Không hiện / không bấm được icon trong danh sách: dùng nút like nhanh (bấm thẳng hình ngón tay cái)
            how = "quick"
            step = "bấm nút like nhanh"
            before = await cont.evaluate(SIGNATURE_JS, {"skip": SKIP_SELECTOR})
            why = await _safe_click(page, trigger, timeout_ms)
            if why:
                return with_dump("Không bấm được nút reaction: " + why, "trước đó: " + str(e).splitlines()[0][:120])

        # Xác nhận: Zalo ghi nhận reaction thì khối đổi class (thêm "always-display") hoặc đổi nội dung
        step = "xác nhận Zalo đã ghi nhận"
        deadline = time.monotonic() + timeout_ms / 1000
        verified = ""
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            cls_after = await cont.get_attribute("class", timeout=timeout_ms) or ""
            if "always-display" in cls_after and "always-display" not in cls_before:
                verified = "class"
                break
            if await cont.evaluate(SIGNATURE_JS, {"skip": SKIP_SELECTOR}) != before:
                verified = "markup"
                break
        await page.mouse.move(1, 1)        # đưa chuột ra ngoài để đóng danh sách icon
        if not verified:
            return with_dump("Đã bấm nhưng chưa xác nhận được Zalo ghi nhận reaction — hãy kiểm tra tin trên Zalo", f"cách bấm: {how}")
        return {"ok": True, "how": how, "verified": verified}
    except PlaywrightTimeout as e:
        return with_dump(f"Quá thời gian chờ ở bước “{step}”", str(e).splitlines()[0][:200])
    except PlaywrightError as e:
        return with_dump(f"Lỗi trình duyệt ở bước “{step}”: {str(e).splitlines()[0][:150]}")
