"""Lưu danh sách nhóm theo dõi vào groups.json (chỉ chứa tên nhóm + cờ ưu tiên, không có thông tin xác thực)."""
from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile
import unicodedata

MAX_GROUPS = 50
MAX_NAME_LEN = 120


def name_key(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", s or "")).lower()


def clean(items) -> list[dict]:
    """Chuẩn hóa + kiểm tra danh sách nhóm. Ném ValueError(thông báo tiếng Việt) nếu sai."""
    if not isinstance(items, list):
        raise ValueError("Danh sách nhóm không hợp lệ.")
    out, seen = [], set()
    for it in items:
        raw = it.get("name") if isinstance(it, dict) else it
        # chuẩn hóa Unicode, đổi mọi khoảng trắng (kể cả nbsp) về 1 dấu cách
        name = " ".join(unicodedata.normalize("NFC", str(raw or "")).split())
        if not name:
            continue
        if len(name) > MAX_NAME_LEN:
            raise ValueError(f"Tên nhóm quá dài (tối đa {MAX_NAME_LEN} ký tự).")
        k = name_key(name)
        if k in seen:
            raise ValueError(f"Nhóm “{name}” bị trùng.")
        seen.add(k)
        out.append({"name": name, "priority": bool(it.get("priority")) if isinstance(it, dict) else False})
    if len(out) > MAX_GROUPS:
        raise ValueError(f"Tối đa {MAX_GROUPS} nhóm.")
    return out


def merge_defaults(items: list[dict], defaults: list[dict]) -> list[dict]:
    """Luôn có đủ nhóm mặc định (đặt ở đầu, đúng thứ tự config). Giữ cờ ưu tiên người dùng đã chỉnh.

    Nhóm mặc định bị thiếu (xóa tay trong file / sửa API) sẽ được thêm lại; nhóm đổi tên coi như
    nhóm khác và nhóm mặc định gốc vẫn còn.
    """
    have = {name_key(i["name"]): i for i in items}
    out, dk = [], set()
    for g in defaults:
        k = name_key(g["name"])
        dk.add(k)
        out.append({"name": g["name"], "priority": have[k]["priority"] if k in have else g["priority"]})
    out += [i for i in items if name_key(i["name"]) not in dk]
    if len(out) > MAX_GROUPS:
        raise ValueError(f"Tối đa {MAX_GROUPS} mục theo dõi (đã gồm các nhóm mặc định).")
    return out


def load(path: pathlib.Path, defaults: list) -> list[dict]:
    """Đọc groups.json rồi gộp với nhóm mặc định trong config.yaml; file chưa có hoặc hỏng thì chỉ dùng mặc định."""
    d = clean(defaults)
    try:
        stored = clean(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        stored = []
    try:
        return merge_defaults(stored, d)
    except ValueError:
        return d


def save(path: pathlib.Path, items: list[dict]) -> None:
    """Ghi nguyên tử (ghi file tạm rồi đổi tên) để không hỏng file nếu bị ngắt giữa chừng."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".groups-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
