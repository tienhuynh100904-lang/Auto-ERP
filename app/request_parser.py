"""Nhận diện tin nhắn "yêu cầu mở chứng từ" — chấp nhận cả cú pháp chuẩn lẫn tin viết tự do.

Hai cách nhận diện (thử theo thứ tự):

1. CÚ PHÁP CHUẨN:   CHỨNG_TỪ & CHỨNG_TỪ & ... - SITE - NỘI DUNG - USER
   Ví dụ:          PO12611.0222 & AP2611.0556 - TNS - chỉnh số tiền và ghi chú - thuannm
2. VIẾT TỰ DO: tin có đủ 3 thứ ở bất kỳ vị trí nào trong câu:
     - số chứng từ (chữ + số + ".số", ví dụ PO12611.0290, YCCT2611.0087)
     - site (TNS / TNZ / VTS ...)
     - chữ "mở" hoặc "chốt" (kể cả gõ nhầm "mơ", viết hoa, không dấu)
   Ví dụ:  "@Thuận mở chốt giùm c PO52611.0017 TNS lý do chỉnh ghi chú"

Kết quả (dict):
  status    "request" = yêu cầu rõ ràng (độ tin cậy cao: chuẩn hoặc tự do đủ 3 thứ, không có dấu hiệu lạ)
            "review"  = có chứng từ nhưng thiếu / mơ hồ -> cần người xác nhận (problems nói rõ vì sao)
            "other"   = tin thường (không có số chứng từ, hoặc người gửi là người phòng ERP)
  mode      "strict" | "loose" (chỉ khi status != other)
  tier      "high" | "medium" | "low"
  docs, site (đầu tiên), sites (tất cả), content, user (chỉ có ở cú pháp chuẩn)
  problems  lý do cần xác nhận; warnings: lưu ý không chặn; truncated: tin xem trước bị cắt
"""
from __future__ import annotations

import re
import unicodedata

DEFAULTS = {
    # Mẫu số chứng từ cho cú pháp chuẩn (dùng nhóm không bắt "(?:...)"). Ví dụ PO12611.0222
    "doc_pattern": r"[A-Za-z]{2,6}\d{3,}(?:\.\d+)*",
    # Mẫu cho tin viết tự do: BẮT BUỘC có phần ".số" cuối để không nhận nhầm mã vật tư (NA4909...) là chứng từ
    "loose_doc_pattern": r"[A-Za-z]{2,6}\d{3,}(?:\.\d+)+",
    "site_pattern": r"[A-Za-z0-9_]{2,12}",
    "sites": ["TNS", "TNZ", "VTS"],
    "users": [],    # nếu điền: user (cú pháp chuẩn) phải nằm trong danh sách
    "staff": [],    # tên người phòng ERP: tin của họ là tin trả lời, không phải yêu cầu
}

SEP = re.compile(r"\s+[-–—]\s+")                 # " - " (cả gạch ngang dài do điện thoại tự đổi)
TRUNC = re.compile(r"\s*(?:\.{3}|…)\s*$")         # "..." Zalo thêm cuối dòng xem trước khi tin nhiều dòng
SYNTAX = "Chứng từ & Chứng từ - Site - Nội dung - User"

# Ý định "mở / chốt". Khớp trên chữ gốc (có dấu) để "mô tả", "mỏ" không bị nhầm thành "mở".
INTENT = re.compile(r"(?<!\w)(mở|mơ|mo|chốt|chot)(?!\w)")
# Câu hỏi / hỏi tình trạng: "mở chưa chị?", "chưa mở được"
QUESTION = re.compile(r"\?|(?<!\w)(mở|mo|chốt|chot)\s+chưa(?!\w)|(?<!\w)chưa\s+(mở|mo|chốt|chot)(?!\w)")
# Tin trả lời: "đã mở", "mở rồi", "xong rồi/nhé"
REPLY = re.compile(r"(?<!\w)(đã|da)\s+(mở|mo|chốt|chot|xử lý|xu ly)(?!\w)|(?<!\w)(mở|mo|chốt|chot)\s+(rồi|roi|xong)(?!\w)|(?<!\w)xong\s+(rồi|roi|nhé|nhe)(?!\w)")
MENTION = re.compile(r"@[^\s@,.;:!?]+(?:\s[A-ZÀ-Ỹ][^\s@,.;:!?]*)?")
# Từ xã giao / đại từ bỏ khi rút "nội dung" từ tin tự do (chỉ để hiển thị, không ảnh hưởng nhận diện)
FILLER = {"nhờ", "mở", "mơ", "mo", "chốt", "chot", "giúp", "giùm", "dùm", "giup", "dum", "nha", "nhé", "nhe", "nhá",
          "ạ", "dạ", "tks", "thanks", "chị", "anh", "em", "mình", "c", "a", "e", "site", "với", "nhỉ"}


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "")
    t = re.sub(r"[ ​‌‍﻿]", " ", t)
    return " ".join(t.split())              # gộp mọi khoảng trắng + xuống dòng thành 1 dấu cách


def _key(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", s or "")).lower()


def _is_staff(sender: str, staff) -> bool:
    k = _key(sender)
    if not k:
        return False
    return any(k == _key(s) or k.endswith(_key(s)) for s in staff if _key(s))   # "Minh Thuận" khớp "Thuận"


def _empty(truncated: bool) -> dict:
    return {"status": "other", "mode": "", "tier": "", "docs": [], "site": "", "sites": [], "content": "", "user": "",
            "problems": [], "warnings": [], "truncated": truncated,
            "note": ""}   # lý do cho tin "other" (vì sao không coi là yêu cầu), hiển thị trên giao diện


# ------------------------------------------------------------------ cú pháp chuẩn
def _strict(t: str, c: dict, truncated: bool) -> dict | None:
    """None nếu tin không bắt đầu bằng số chứng từ (không phải ý định dùng cú pháp chuẩn)."""
    doc_pat = c["doc_pattern"]
    if not re.match(doc_pat, t, re.IGNORECASE):
        return None
    res = _empty(truncated)
    problems = res["problems"]
    parts = SEP.split(t)
    n = len(parts)
    if n == 1:
        problems.append(f"Thiếu dấu “ - ” ngăn cách các phần (gạch ngang có khoảng trắng hai bên). Cú pháp: {SYNTAX}")
    elif n < 4:
        miss = "Nội dung và User" if n == 2 else "Nội dung hoặc User"
        problems.append(f"Mới có {n}/4 phần, thiếu {miss}. Cú pháp: {SYNTAX}")

    docs: list[str] = []
    for tok in (x.strip() for x in parts[0].split("&")):
        if re.fullmatch(doc_pat, tok, re.IGNORECASE):
            docs.append(tok.upper())
        elif n == 1:
            continue
        elif not tok:
            problems.append("Có dấu & thừa (chứng từ trống)")
        elif len(re.findall(rf"(?<![A-Za-z0-9]){doc_pat}(?![A-Za-z0-9])", tok, re.IGNORECASE)) > 1:
            problems.append(f"Nhiều chứng từ phải nối bằng dấu & (đang dùng dấu phẩy / khoảng trắng): “{tok}”")
        else:
            problems.append(f"Chứng từ “{tok}” sai định dạng (ví dụ PO12611.0222)")
    uniq = list(dict.fromkeys(docs))
    if len(uniq) < len(docs):
        res["warnings"].append("Có chứng từ bị lặp lại — đã bỏ trùng")
    res["docs"] = uniq

    sites = [str(s).upper() for s in c["sites"]]
    if n >= 2:
        site = parts[1].strip()
        if not re.fullmatch(c["site_pattern"], site):
            problems.append(f"Site “{site}” không hợp lệ")
        else:
            res["site"] = site.upper()
            res["sites"] = [res["site"]]
            if sites and res["site"] not in sites:
                problems.append(f"Site “{res['site']}” không nằm trong danh sách ({', '.join(sites)})")

    if n >= 4:
        content = " - ".join(parts[2:-1]).strip()
        user = parts[-1].strip().rstrip(".,;:!").lstrip("@")
        res["content"], res["user"] = content, user
        if not content:
            problems.append("Thiếu nội dung / lý do chỉnh sửa")
        if not user:
            problems.append("Thiếu User")
        elif " " in user:
            problems.append(f"User phải là một từ (tên đăng nhập), đang là “{user}” — kiểm tra lại có dư chữ sau User không")
        elif c["users"] and user.lower() not in {str(u).lower() for u in c["users"]}:
            problems.append(f"User “{user}” không có trong danh sách")
    res["status"] = "request" if not problems else "invalid"   # "invalid" chỉ dùng nội bộ: sẽ thử tiếp cách viết tự do
    return res


# ------------------------------------------------------------------ viết tự do
def _loose_content(t: str, c: dict, sites: list[str]) -> str:
    rest = re.sub(rf"(?<![A-Za-z0-9]){c['loose_doc_pattern']}(?![A-Za-z0-9])", " ", t, flags=re.IGNORECASE)
    rest = MENTION.sub(" ", rest)
    for s in sites:
        rest = re.sub(rf"(?<![A-Za-z0-9]){re.escape(s)}(?![A-Za-z0-9])", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"cảm ơn|cám ơn", " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"\s[-–—]\s|&", " ", rest)
    words = [w.strip(",.;:!()-–—") for w in rest.split()]
    return " ".join(w for w in words if w and w.lower() not in FILLER)


def _loose(t: str, c: dict, truncated: bool) -> dict:
    res = _empty(truncated)
    docs = list(dict.fromkeys(
        m.group(0).upper() for m in re.finditer(rf"(?<![A-Za-z0-9]){c['loose_doc_pattern']}(?![A-Za-z0-9])", t, re.IGNORECASE)))
    if not docs:
        return res
    sites_cfg = [str(s).upper() for s in c["sites"]]
    sites = list(dict.fromkeys(
        m.group(0).upper() for m in re.finditer(
            rf"(?<![A-Za-z0-9])(?:{'|'.join(re.escape(s) for s in sites_cfg)})(?![A-Za-z0-9])", t, re.IGNORECASE)))
    low = t.lower()
    intent = bool(INTENT.search(low))
    res.update(docs=docs, sites=sites, site=sites[0] if sites else "", content=_loose_content(t, c, sites_cfg))

    if not sites and not intent:        # chỉ nhắc tới số chứng từ (bàn luận, trả lời...) -> không phải yêu cầu
        res["note"] = "Chỉ nhắc số chứng từ, không có site và không có chữ “mở” / “chốt”"
        return res
    problems = res["problems"]
    if not sites:
        problems.append(f"Thiếu site ({' / '.join(sites_cfg)})")
    elif len(sites) > 1:
        problems.append(f"Có nhiều site ({', '.join(sites)}) — cần xác nhận chứng từ nào thuộc site nào")
    if not intent:
        problems.append("Không thấy chữ “mở” / “chốt” nên chưa chắc là yêu cầu mở chứng từ")
    if QUESTION.search(low):
        problems.append("Có vẻ là câu hỏi / hỏi tình trạng, không phải yêu cầu mới")
    if REPLY.search(low):
        problems.append("Có vẻ là tin trả lời (“đã mở”, “xong”…), không phải yêu cầu mới")
    if truncated:
        problems.insert(0, "Tin nhiều dòng nên bị cắt (Xem trước chỉ thấy dòng đầu) — dùng chế độ Mở hội thoại để đọc đủ")
    if not problems:
        res["status"], res["tier"] = "request", "high"
    else:
        res["status"], res["tier"] = "review", ("medium" if intent else "low")
    res["mode"] = "loose"
    return res


# ------------------------------------------------------------------ điểm vào
def parse_request(text: str, cfg: dict | None = None, *, source: str = "open", sender: str = "") -> dict:
    c = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if v is not None}}
    c["sites"] = c["sites"] or DEFAULTS["sites"]
    c["loose_doc_pattern"] = c["loose_doc_pattern"] or DEFAULTS["loose_doc_pattern"]
    t = _norm(text)
    truncated = False
    if source == "preview" and TRUNC.search(t):
        t, truncated = TRUNC.sub("", t), True

    res = _empty(truncated)
    if _is_staff(sender, c["staff"]):   # tin của người phòng ERP là tin trả lời
        res["note"] = f"Bỏ qua: người gửi “{sender}” thuộc phòng ERP (mục staff trong config.yaml)"
        return res

    strict = _strict(t, c, truncated)
    if strict and strict["status"] == "request":
        strict.update(mode="strict", tier="high")
        if truncated:
            strict["warnings"].append("Tin có nhiều dòng, Xem trước chỉ thấy dòng đầu — nên xác nhận ở chế độ Mở hội thoại")
        return strict

    loose = _loose(t, c, truncated)
    # Tin theo kiểu cú pháp chuẩn (có từ 3 phần ngăn bằng " - ") nhưng sai / thiếu: vẫn báo lý do để nhắn lại người gửi
    if (strict and strict["status"] == "invalid" and len(SEP.split(t)) >= 3
            and (loose["status"] == "other" or loose["tier"] == "low")):
        strict.update(status="review", mode="strict", tier="low")
        if truncated:
            strict["problems"].insert(0, "Tin nhiều dòng nên bị cắt (Xem trước chỉ thấy dòng đầu) — dùng chế độ Mở hội thoại để đọc đủ")
        return strict
    return loose
