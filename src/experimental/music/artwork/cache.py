"""Bounded artwork cache. Listening history is not stored."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from pathlib import Path


class ArtworkCache:
    def __init__(self, directory: Path, max_bytes: int = 50 * 1024 * 1024, ttl: float = 7 * 24 * 3600):
        self.directory = Path(directory)
        self.max_bytes = max(1024, int(max_bytes))
        self.ttl = float(ttl)
        self._negative: OrderedDict[str, float] = OrderedDict()

    def _path(self, key: str) -> Path:
        safe = "".join(char if char.isalnum() else "_" for char in key)[:40]
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
        return self.directory / f"{safe}_{digest}.img"

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        try:
            if not path.is_file():
                return None
            if time.time() - path.stat().st_mtime > self.ttl:
                path.unlink(missing_ok=True)
                return None
            data = path.read_bytes()
        except OSError:
            return None
        try:
            path.touch()
        except OSError:
            pass
        return data or None

    def put(self, key: str, data: bytes) -> None:
        if not data or len(data) > 512 * 1024:
            return
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            self._path(key).write_bytes(data)
            self._trim()
        except OSError:
            return

    def remember_miss(self, key: str, window: float = 180.0) -> None:
        self._negative[key] = (time.monotonic(), float(window))
        self._negative.move_to_end(key)
        while len(self._negative) > 64:
            self._negative.popitem(last=False)

    def missed_recently(self, key: str, window: float | None = None) -> bool:
        saved = self._negative.get(key)
        if saved is None:
            return False
        stamp, remembered = saved
        limit = remembered if window is None else float(window)
        if time.monotonic() - stamp > limit:
            self._negative.pop(key, None)
            return False
        return True

    def clear(self) -> None:
        self._negative.clear()
        if not self.directory.exists():
            return
        for path in self.directory.glob("*.img"):
            try:
                path.unlink()
            except OSError:
                pass

    def size(self) -> int:
        if not self.directory.exists():
            return 0
        total = 0
        for path in self.directory.glob("*.img"):
            try:
                total += path.stat().st_size
            except OSError:
                pass
        return total

    def _trim(self) -> None:
        files = []
        for path in self.directory.glob("*.img"):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((stat.st_mtime, stat.st_size, path))
        files.sort()
        total = sum(size for _mtime, size, _path in files)
        for _mtime, size, path in files:
            if total <= self.max_bytes:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass
