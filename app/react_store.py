"""Ghi nhớ các tin đã thả reaction (reacted.json) để không thả lặp, kể cả khi tool khởi động lại.

Chỉ lưu khóa "nhóm|mã tin" và thời điểm. KHÔNG lưu nội dung tin nhắn hay thông tin đăng nhập.
"""
from __future__ import annotations

import json
import os
import pathlib
import tempfile
import time


class ReactHistory:
    def __init__(self, path: str | os.PathLike | None = None, max_items: int = 2000):
        self.path = pathlib.Path(path) if path else None
        self.max_items = max_items
        self.items: dict[str, float] = {}
        if self.path:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.items = {str(k): float(v) for k, v in data.items()}
            except (OSError, ValueError, TypeError):
                self.items = {}   # file chưa có hoặc hỏng -> bắt đầu lại

    @staticmethod
    def key(group_key: str, msg_id: str) -> str:
        return f"{group_key}|{msg_id}"

    def has(self, key: str) -> bool:
        return key in self.items

    def add(self, key: str) -> None:
        self.items[key] = time.time()
        while len(self.items) > self.max_items:          # bỏ mục cũ nhất
            self.items.pop(next(iter(self.items)))
        self._save()

    def _save(self) -> None:
        if not self.path:
            return
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".reacted-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.items, f)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
